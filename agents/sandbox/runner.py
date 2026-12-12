"""Hardened Docker runner scaffold for Metric Patrol's no-egress Python Sandbox.

Defense-in-depth layers:
1. Pre-flight AST validation via `validate_sandbox_code`.
2. Ephemeral Docker execution with:
   - Unique container `--name` with forced `docker rm -f` teardown on timeout or output overflow
   - `--rm` for normal exits
   - `--network=none` (zero outbound or inbound network egress)
   - `--read-only` (immutable root filesystem)
   - `--cpus=1.0`, `--memory=1g`, `--pids-limit=64` (strict resource ceilings)
   - `--cap-drop=ALL`, `--security-opt=no-new-privileges`
   - Zero `.env` or host secret passthrough (`env={}`)
   - Streaming stdout/stderr capture with a single combined byte ceiling
   - Hard wall-clock timeout with forced container teardown
   - Least-privilege workspace ownership/permissions for UID 10001 (`USER sandbox`)
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO
from uuid import uuid4

import structlog

from agents.sandbox.policy import validate_sandbox_code

logger = structlog.get_logger(__name__)

SANDBOX_UID = 10001
SANDBOX_GID = 10001
DEFAULT_MAX_OUTPUT_BYTES = 1_048_576  # 1 MiB combined stdout + stderr cap
_STREAM_CHUNK_BYTES = 4096


@dataclass(frozen=True)
class SandboxResult:
    """Captured output and metadata from a sandboxed Python execution."""

    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    output_limit_exceeded: bool = False
    container_name: str = ""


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
        teardown_timeout_seconds: int = 10,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        sandbox_uid: int = SANDBOX_UID,
        sandbox_gid: int = SANDBOX_GID,
    ) -> None:
        self.image = image
        self.cpus = cpus
        self.memory = memory
        self.pids_limit = pids_limit
        self.default_timeout_seconds = default_timeout_seconds
        self.teardown_timeout_seconds = teardown_timeout_seconds
        self.max_output_bytes = max_output_bytes
        self.sandbox_uid = sandbox_uid
        self.sandbox_gid = sandbox_gid

    @staticmethod
    def generate_container_name() -> str:
        """Generate a unique Docker container name for reliable forced teardown."""
        return f"metric-patrol-sbx-{uuid4().hex[:12]}"

    def build_docker_command(
        self,
        workspace_dir: Path,
        script_name: str = "job.py",
        *,
        container_name: str | None = None,
    ) -> list[str]:
        """Construct the hardened `docker run` argv without any host env passthrough."""
        resolved_name = container_name or self.generate_container_name()
        return [
            "docker",
            "run",
            "--rm",
            "--name",
            resolved_name,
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

    def _prepare_workspace_permissions(
        self,
        workspace_path: Path,
        files: list[Path],
    ) -> None:
        """Grant UID 10001 (`USER sandbox`) workspace access without world-writable root.

        When the host runner has `CAP_CHOWN` (e.g. rootful Linux Docker host), transfers
        ownership of the temporary workspace and staged files to UID/GID 10001 with `0750`/`0640`.
        On unprivileged local hosts where `chown` is unavailable, falls back to non-world-writable
        read/traverse permissions (`0755` dir, `0644` files) so `job.py` remains readable.
        """
        try:
            os.chown(workspace_path, self.sandbox_uid, self.sandbox_gid)
            os.chmod(workspace_path, 0o750)
            for path in files:
                os.chown(path, self.sandbox_uid, self.sandbox_gid)
                os.chmod(path, 0o640)
        except (PermissionError, OSError):
            os.chmod(workspace_path, 0o755)
            for path in files:
                os.chmod(path, 0o644)
            logger.debug(
                "sandbox_workspace_chown_unavailable",
                workspace=str(workspace_path),
                sandbox_uid=self.sandbox_uid,
            )

    def _force_remove_container(self, container_name: str) -> None:
        """Force-stop and remove a sandbox container on timeout or output overflow."""
        try:
            subprocess.run(
                ["docker", "rm", "-f", container_name],
                capture_output=True,
                text=True,
                timeout=self.teardown_timeout_seconds,
                check=False,
                env={},
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.warning(
                "sandbox_container_teardown_failed",
                container_name=container_name,
                error=str(exc),
            )

    def run(
        self,
        code: str,
        *,
        timeout_seconds: int | None = None,
        input_files: dict[str, str] | None = None,
        max_output_bytes: int | None = None,
    ) -> SandboxResult:
        """Validate `code` via AST policy and run it inside the offline Docker sandbox."""
        # Layer 1: Static AST gate runs before touching Docker.
        validate_sandbox_code(code)

        timeout = timeout_seconds or self.default_timeout_seconds
        byte_limit = max_output_bytes if max_output_bytes is not None else self.max_output_bytes
        container_name = self.generate_container_name()
        started = time.monotonic()

        with tempfile.TemporaryDirectory(prefix="metric_patrol_sbx_") as tmp_dir:
            workspace_path = Path(tmp_dir)
            script_path = workspace_path / "job.py"
            script_path.write_text(code, encoding="utf-8")

            staged_files = [script_path]
            for filename, content in (input_files or {}).items():
                safe_name = Path(filename).name
                target_path = workspace_path / safe_name
                target_path.write_text(content, encoding="utf-8")
                staged_files.append(target_path)

            self._prepare_workspace_permissions(workspace_path, staged_files)

            cmd = self.build_docker_command(
                workspace_path,
                container_name=container_name,
            )
            return self._execute_bounded(
                cmd=cmd,
                container_name=container_name,
                timeout=timeout,
                byte_limit=byte_limit,
                started=started,
            )

    def _execute_bounded(
        self,
        *,
        cmd: list[str],
        container_name: str,
        timeout: int,
        byte_limit: int,
        started: float,
    ) -> SandboxResult:
        """Stream stdout/stderr under one combined byte cap and enforce forced teardown."""
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={},  # Explicitly pass zero host environment variables / secrets
        )

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        total_bytes = 0
        lock = threading.Lock()
        limit_exceeded = threading.Event()

        def _drain_stream(stream: IO[bytes] | None, target: list[bytes]) -> None:
            nonlocal total_bytes
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(_STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    overflow = False
                    with lock:
                        remaining = byte_limit - total_bytes
                        if remaining > 0:
                            kept = chunk[:remaining]
                            target.append(kept)
                            total_bytes += len(kept)
                        if len(chunk) > remaining:
                            overflow = True
                    if overflow:
                        limit_exceeded.set()
                        with contextlib.suppress(OSError):
                            proc.kill()
                        break
            finally:
                with contextlib.suppress(OSError):
                    stream.close()

        stdout_thread = threading.Thread(
            target=_drain_stream,
            args=(proc.stdout, stdout_chunks),
            daemon=True,
        )
        stderr_thread = threading.Thread(
            target=_drain_stream,
            args=(proc.stderr, stderr_chunks),
            daemon=True,
        )
        stdout_thread.start()
        stderr_thread.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            with contextlib.suppress(OSError):
                proc.kill()
        finally:
            if timed_out or limit_exceeded.is_set():
                self._force_remove_container(container_name)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=self.teardown_timeout_seconds)
            stdout_thread.join(timeout=2.0)
            stderr_thread.join(timeout=2.0)

        duration_ms = int((time.monotonic() - started) * 1000)
        stdout_text = b"".join(stdout_chunks).decode("utf-8", errors="replace")
        stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace")

        if limit_exceeded.is_set():
            msg = (
                f"Sandbox output exceeded combined byte limit ({byte_limit} bytes). "
                f"{stderr_text}"
            ).strip()
            return SandboxResult(
                exit_code=137,
                stdout=stdout_text,
                stderr=msg,
                duration_ms=duration_ms,
                timed_out=False,
                output_limit_exceeded=True,
                container_name=container_name,
            )

        if timed_out:
            msg = f"Sandbox execution exceeded hard timeout ({timeout}s). {stderr_text}".strip()
            return SandboxResult(
                exit_code=124,
                stdout=stdout_text,
                stderr=msg,
                duration_ms=duration_ms,
                timed_out=True,
                output_limit_exceeded=False,
                container_name=container_name,
            )

        return SandboxResult(
            exit_code=proc.returncode if proc.returncode is not None else 1,
            stdout=stdout_text,
            stderr=stderr_text,
            duration_ms=duration_ms,
            timed_out=False,
            output_limit_exceeded=False,
            container_name=container_name,
        )
