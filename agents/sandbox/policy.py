"""Pre-flight AST security validator for Metric Patrol's Docker Python Sandbox.

Permits pure quantitative analysis (pandas, numpy, scipy, statsmodels, matplotlib,
math, statistics, datetime, json, sandbox_lib) while rejecting system, network,
dynamic-execution primitives, and file access outside `/workspace`.
"""

from __future__ import annotations

import ast
from pathlib import PurePosixPath


class SandboxPolicyError(ValueError):
    """Raised when generated Python code violates the sandbox AST security policy."""


ALLOWED_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "pandas",
        "numpy",
        "scipy",
        "statsmodels",
        "matplotlib",
        "math",
        "statistics",
        "datetime",
        "decimal",
        "collections",
        "itertools",
        "functools",
        "json",
        "csv",
        "re",
        "typing",
        "dataclasses",
        "sandbox_lib",
    }
)

BLOCKED_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "os",
        "sys",
        "socket",
        "subprocess",
        "urllib",
        "requests",
        "http",
        "httpx",
        "aiohttp",
        "shutil",
        "pathlib",
        "importlib",
        "ctypes",
        "multiprocessing",
        "threading",
        "signal",
        "pty",
        "fcntl",
        "resource",
        "builtins",
        "inspect",
        "pickle",
    }
)

BLOCKED_CALL_NAMES: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "breakpoint",
        "input",
    }
)

BLOCKED_DUNDER_ATTRS: frozenset[str] = frozenset(
    {
        "__subclasses__",
        "__bases__",
        "__mro__",
        "__globals__",
        "__builtins__",
        "__code__",
        "__class__",
        "__import__",
    }
)

ALLOWED_WORKSPACE_PREFIX = PurePosixPath("/workspace")


def _is_safe_workspace_path(raw_path: str) -> bool:
    """Return True only when `raw_path` resolves strictly inside `/workspace`."""
    normalized = PurePosixPath(raw_path)
    if not normalized.is_absolute():
        return False
    # Reject path traversal segments like `/workspace/../etc/passwd`
    if ".." in normalized.parts:
        return False
    return normalized == ALLOWED_WORKSPACE_PREFIX or ALLOWED_WORKSPACE_PREFIX in normalized.parents


class _SandboxASTVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.violations: list[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split(".")[0]
            self._check_import_root(root, node.lineno)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level and node.level > 0:
            self.violations.append(f"Line {node.lineno}: relative imports are disallowed")
        elif node.module:
            root = node.module.split(".")[0]
            self._check_import_root(root, node.lineno)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func_name = self._extract_call_name(node.func)
        if func_name in BLOCKED_CALL_NAMES:
            self.violations.append(
                f"Line {node.lineno}: blocked builtin/function call `{func_name}()`"
            )
        elif func_name == "open":
            self._validate_open_call(node)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in BLOCKED_DUNDER_ATTRS:
            self.violations.append(
                f"Line {node.lineno}: blocked dunder attribute access `{node.attr}`"
            )
        self.generic_visit(node)

    def _check_import_root(self, root: str, lineno: int) -> None:
        if root in BLOCKED_IMPORT_ROOTS:
            self.violations.append(f"Line {lineno}: blocked module import `{root}`")
        elif root not in ALLOWED_IMPORT_ROOTS:
            self.violations.append(
                f"Line {lineno}: module `{root}` is not in the sandbox allowlist"
            )

    def _validate_open_call(self, node: ast.Call) -> None:
        target_arg: ast.expr | None = None
        if node.args:
            target_arg = node.args[0]
        else:
            for kw in node.keywords:
                if kw.arg == "file":
                    target_arg = kw.value
                    break

        if not isinstance(target_arg, ast.Constant) or not isinstance(target_arg.value, str):
            self.violations.append(
                f"Line {node.lineno}: `open()` requires a constant string path under /workspace"
            )
            return

        if not _is_safe_workspace_path(target_arg.value):
            self.violations.append(
                f"Line {node.lineno}: `open()` path `{target_arg.value}` is outside /workspace"
            )

    @staticmethod
    def _extract_call_name(func: ast.expr) -> str | None:
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
        return None


def validate_sandbox_code(code: str) -> None:
    """Parse and validate Python source code against the sandbox AST policy.

    Raises:
        SandboxPolicyError: If the code has syntax errors or violates any policy rule.
    """
    if not code or not code.strip():
        raise SandboxPolicyError("Sandbox code must not be empty")

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise SandboxPolicyError(f"Syntax error in sandbox code: {exc}") from exc

    visitor = _SandboxASTVisitor()
    visitor.visit(tree)

    if visitor.violations:
        joined = "; ".join(visitor.violations)
        raise SandboxPolicyError(f"Sandbox policy violation(s): {joined}")
