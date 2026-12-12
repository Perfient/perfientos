"""
Sandboxed Ephemeral App Builder for PerfientOS.
Builds external frontend SPAs (Vite, React, Google AI Studio, Bolt, Lovable) inside
a hardened throwaway Docker container (or a sanitized local npm temp directory when
Docker is unavailable), extracting only the static bundle with relative base paths.
"""
from __future__ import annotations

import io
import logging
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

from pydantic import BaseModel

from core.apps.models import DetectedAppProfile

logger = logging.getLogger(__name__)

_EXCLUDE_BUILD_DIRS = {"node_modules", ".git", ".pytest_cache", "__pycache__", "dist", "build"}


class BuildResult(BaseModel):
    ok: bool
    output_dir: str
    builder_used: str
    logs: str = ""
    duration_seconds: float = 0.0


def _create_source_tar_bytes(source_dir: Path) -> bytes:
    """Create an in-memory tar archive of project source excluding build/cache directories."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for root, dirs, files in os.walk(source_dir):
            dirs[:] = [d for d in dirs if d not in _EXCLUDE_BUILD_DIRS]
            for fname in files:
                fpath = Path(root) / fname
                if fpath.is_symlink():
                    continue
                rel = fpath.relative_to(source_dir).as_posix()
                tf.add(fpath, arcname=rel)
    return buf.getvalue()


def _safe_extract_tar_stream(chunks, dest_dir: Path, strip_prefix: str) -> None:
    """Safely extract docker get_archive tar chunks into dest_dir with Tar-Slip protection."""
    buf = io.BytesIO()
    for chunk in chunks:
        if chunk:
            buf.write(chunk)
    buf.seek(0)

    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()

    with tarfile.open(fileobj=buf, mode="r:*") as tf:
        for member in tf.getmembers():
            if member.issym() or member.islnk():
                continue
            rel_name = member.name.lstrip("./")
            prefix = f"{strip_prefix.strip('/')}/"
            if rel_name == strip_prefix.strip("/"):
                continue
            if rel_name.startswith(prefix):
                rel_name = rel_name[len(prefix):]
            if not rel_name:
                continue
            target = (dest_resolved / rel_name).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise PermissionError(f"Unsafe tar member path during build extraction: {member.name}") from exc
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src_f = tf.extractfile(member)
                if src_f is not None:
                    with open(target, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f)


def _sanitized_local_build_env() -> dict[str, str]:
    """Build a stripped subprocess environment without host API keys or Perfient secrets."""
    allowed_keys = {
        "PATH",
        "SYSTEMROOT",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "WINDIR",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed_keys and v}
    env["CI"] = "true"
    env["NODE_ENV"] = "development"
    env["DISABLE_HMR"] = "true"
    env.update(_spa_sentinel_ai_env())
    return env


def _spa_sentinel_ai_env() -> dict[str, str]:
    """Provide non-secret placeholder keys so Vite/React SPA AI SDKs boot without real host credentials."""
    return {
        "GEMINI_API_KEY": "perfient-managed",
        "VITE_GEMINI_API_KEY": "perfient-managed",
        "OPENAI_API_KEY": "perfient-managed",
        "VITE_OPENAI_API_KEY": "perfient-managed",
        "ANTHROPIC_API_KEY": "perfient-managed",
        "VITE_ANTHROPIC_API_KEY": "perfient-managed",
    }


def _build_via_docker(
    app_dir: Path,
    profile: DetectedAppProfile,
    out_dir_name: str,
    timeout: int,
) -> BuildResult | None:
    """Attempt hardened ephemeral container build using Docker SDK; return None if Docker unavailable."""
    try:
        import docker  # type: ignore
    except Exception:
        return None

    client = None
    container = None
    start = time.monotonic()
    try:
        client = docker.from_env(timeout=max(timeout, 60))
        client.ping()
    except Exception:
        if client:
            try:
                client.close()
            except Exception:
                pass
        return None

    image = os.environ.get("PERFIENT_NODE_BUILDER_IMAGE", "node:22-alpine").strip() or "node:22-alpine"
    try:
        try:
            client.images.get(image)
        except Exception:
            logger.info("Pulling builder image %s...", image)
            client.images.pull(image)

        build_cmd = (
            "npx vite build --base=./"
            if profile.build_tool == "vite"
            else "npm run build"
        )
        shell_cmd = (
            "mkdir -p /workspace && cd /workspace && "
            "(npm install --no-audit --no-fund || npm install --no-audit --no-fund --legacy-peer-deps) && "
            f"{build_cmd}"
        )

        docker_env = {"CI": "true", "NODE_ENV": "development", "DISABLE_HMR": "true"}
        docker_env.update(_spa_sentinel_ai_env())

        container = client.containers.create(
            image=image,
            command=["sh", "-c", shell_cmd],
            working_dir="/workspace",
            environment=docker_env,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit="2g",
            nano_cpus=2_000_000_000,
            pids_limit=256,
        )
        container.put_archive("/workspace", _create_source_tar_bytes(app_dir))
        container.start()
        wait_res = container.wait(timeout=timeout)
        logs = container.logs(stdout=True, stderr=True).decode("utf-8", errors="replace")
        exit_code = int((wait_res or {}).get("StatusCode", 1))
        if exit_code != 0:
            raise RuntimeError(f"Containerized SPA build failed (exit {exit_code}):\n{logs[-2000:]}")

        stream, _stat = container.get_archive(f"/workspace/{out_dir_name}")
        _safe_extract_tar_stream(stream, app_dir / out_dir_name, out_dir_name)
        if not (app_dir / out_dir_name / "index.html").is_file():
            raise RuntimeError(f"Build completed without producing '{out_dir_name}/index.html'.")

        return BuildResult(
            ok=True,
            output_dir=out_dir_name,
            builder_used=f"docker:{image}",
            logs=logs[-4000:],
            duration_seconds=round(time.monotonic() - start, 2),
        )
    finally:
        if container is not None:
            try:
                container.remove(force=True)
            except Exception:
                pass
        try:
            client.close()
        except Exception:
            pass


def _build_via_local_npm(
    app_dir: Path,
    profile: DetectedAppProfile,
    out_dir_name: str,
    timeout: int,
) -> BuildResult:
    """Fallback build in an isolated temporary directory using local Node/npm with stripped env."""
    npm_bin = shutil.which("npm.cmd") or shutil.which("npm")
    npx_bin = shutil.which("npx.cmd") or shutil.which("npx")
    if not npm_bin:
        raise RuntimeError(
            "Cannot build frontend SPA: Docker daemon is unreachable and 'npm' is not installed on PATH."
        )

    start = time.monotonic()
    clean_env = _sanitized_local_build_env()
    logs: list[str] = []

    with tempfile.TemporaryDirectory(prefix="perfient_spa_build_") as tmp_build:
        work_dir = Path(tmp_build) / "src"
        shutil.copytree(
            app_dir,
            work_dir,
            ignore=shutil.ignore_patterns("node_modules", ".git", "__pycache__", ".pytest_cache", "dist", "build"),
            symlinks=False,
        )

        install_proc = subprocess.run(
            [npm_bin, "install", "--no-audit", "--no-fund"],
            cwd=str(work_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        logs.append(install_proc.stdout or "")
        logs.append(install_proc.stderr or "")
        if install_proc.returncode != 0 and "ERESOLVE" in (install_proc.stderr or ""):
            install_proc = subprocess.run(
                [npm_bin, "install", "--no-audit", "--no-fund", "--legacy-peer-deps"],
                cwd=str(work_dir),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            logs.append(install_proc.stdout or "")
            logs.append(install_proc.stderr or "")
        if install_proc.returncode != 0:
            raise RuntimeError(
                f"npm install failed (exit {install_proc.returncode}):\n{''.join(logs)[-2000:]}"
            )

        if profile.build_tool == "vite" and npx_bin:
            build_args = [npx_bin, "vite", "build", "--base=./"]
        else:
            build_args = [npm_bin, "run", "build"]

        build_proc = subprocess.run(
            build_args,
            cwd=str(work_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        logs.append(build_proc.stdout or "")
        logs.append(build_proc.stderr or "")
        if build_proc.returncode != 0:
            raise RuntimeError(
                f"Frontend build failed (exit {build_proc.returncode}):\n{''.join(logs)[-2000:]}"
            )

        built_dir = work_dir / out_dir_name
        if not (built_dir / "index.html").is_file():
            fallback_alt = "build" if out_dir_name == "dist" else "dist"
            if (work_dir / fallback_alt / "index.html").is_file():
                built_dir = work_dir / fallback_alt
                out_dir_name = fallback_alt
            else:
                raise RuntimeError(f"Build succeeded but '{out_dir_name}/index.html' was not generated.")

        dest_dir = app_dir / out_dir_name
        if dest_dir.exists():
            shutil.rmtree(dest_dir, ignore_errors=True)
        shutil.copytree(built_dir, dest_dir)

    return BuildResult(
        ok=True,
        output_dir=out_dir_name,
        builder_used="local:npm",
        logs="\n".join(part for part in logs if part)[-4000:],
        duration_seconds=round(time.monotonic() - start, 2),
    )


def build_static_spa(app_dir: Path, profile: DetectedAppProfile, timeout: int = 300) -> BuildResult:
    """Build a static SPA bundle (e.g. Vite/React) using Docker isolation or local npm fallback."""
    for prebuilt in ("dist", "build"):
        if (app_dir / prebuilt / "index.html").is_file() and not profile.needs_build:
            return BuildResult(ok=True, output_dir=prebuilt, builder_used="prebuilt")

    out_dir_name = profile.frontend_output_dir if profile.frontend_output_dir in {"dist", "build"} else "dist"
    docker_result = _build_via_docker(app_dir, profile, out_dir_name=out_dir_name, timeout=timeout)
    if docker_result is not None:
        return docker_result
    return _build_via_local_npm(app_dir, profile, out_dir_name=out_dir_name, timeout=timeout)
