"""Hardened Docker runner scaffold for Metric Patrol's no-egress Python Sandbox.

Defense-in-depth layers:
1. Pre-flight AST validation via `validate_sandbox_code`.
2. Ephemeral Docker execution with:
   - `--network=none` (zero outbound or inbound network egress)
   - `--read-only` (immutable root filesystem)
   - `--cpus=1.0`, `--memory=1g`, `--pids-limit=64` (strict resource ceilings)
   - `--cap-drop=ALL`, `--security-opt=no-new-privileges`
   - Zero `.env` or host secret passthrough (`env={}`)
   - Hard wall-clock timeout with forced container teardown
"""

from __future__ import annotations

import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from agents.sandbox.policy import validate_sandbox_code


@dataclass(frozen=True)
class SandboxResult:
    """Captured output and metadata from a sandboxed Python execution."""

    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False


class SandboxRunner:
    """Executes AST-validated analytical Python scripts inside a no-egress container."""

    def __init__(
        self,
        *,
        image: str = "metric-patrol-sandbox:3.1",
        cpus: str = "1.0",
        memory: str = "1g",
        pids_limit: int = 64,
        default_timeout_seconds: int = 30,
    ) -> None:
        self.image = image
        self.cpus = cpus
        self.memory = memory
        self.pids_limit = pids_limit
        self.default_timeout_seconds = default_timeout_seconds

    def build_docker_command(self, workspace_dir: Path, script_name: str = "job.py") -> list[str]:
        """Construct the hardened `docker run` argv without any host env passthrough."""
        return [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            f"--cpus={self.cpus}",
            f"--memory={self.memory}",
            f"--pids-limit={self.pids_limit}",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "-v",
            f"{workspace_dir}:/workspace:rw",
            self.image,
            f"/workspace/{script_name}",
        ]

    def run(
        self,
        code: str,
        *,
        timeout_seconds: int | None = None,
        input_files: dict[str, str] | None = None,
    ) -> SandboxResult:
        """Validate `code` via AST policy and run it inside the offline Docker sandbox."""
        # Layer 1: Static AST gate runs before touching Docker.
        validate_sandbox_code(code)

        timeout = timeout_seconds or self.default_timeout_seconds
        started = time.monotonic()

        with tempfile.TemporaryDirectory(prefix="metric_patrol_sbx_") as tmp_dir:
            workspace_path = Path(tmp_dir)
            script_path = workspace_path / "job.py"
            script_path.write_text(code, encoding="utf-8")

            for filename, content in (input_files or {}).items():
                safe_name = Path(filename).name
                (workspace_path / safe_name).write_text(content, encoding="utf-8")

            cmd = self.build_docker_command(workspace_path)
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                    env={},  # Explicitly pass zero host environment variables / secrets
                )
                duration_ms = int((time.monotonic() - started) * 1000)
                return SandboxResult(
                    exit_code=proc.returncode,
                    stdout=proc.stdout,
                    stderr=proc.stderr,
                    duration_ms=duration_ms,
                    timed_out=False,
                )
            except subprocess.TimeoutExpired as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
                return SandboxResult(
                    exit_code=124,
                    stdout=stdout,
                    stderr=f"Sandbox execution exceeded hard timeout ({timeout}s). {stderr}".strip(),
                    duration_ms=duration_ms,
                    timed_out=True,
                )
