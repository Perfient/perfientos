"""
GitHub-backed system update detection and background git pull + rebuild runner.

Supports both:
- Box appliance containers (inspecting the host Git repository via /host-root and
  running git pull + docker compose rebuild in a detached sibling container so
  restarting core_os_backend never interrupts the update).
- Direct host / local development environments (running git fetch / git pull in
  a background thread with live progress persisted to update_state).
"""
from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

HOST_UPDATE_STATE_REL = "tmp/perfient-git-update-state.json"
HOST_UPDATE_LOG_REL = "tmp/perfient-git-update.log"
HOST_UPDATE_SCRIPT_REL = "tmp/perfient-git-update.sh"


def _host_root() -> Path | None:
    cand = Path(os.environ.get("HOST_ROOT", "/host-root"))
    return cand if cand.is_dir() else None


def _is_in_progress_fresh(state: dict[str, Any], max_age_seconds: int = 1800) -> bool:
    if not isinstance(state, dict) or state.get("status") != "in_progress":
        return False
    started_ts = state.get("started_ts")
    if isinstance(started_ts, (int, float)):
        return (time.time() - float(started_ts)) < max_age_seconds
    started_at = str(state.get("started_at") or "").strip()
    if started_at:
        try:
            dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            return (datetime.now(timezone.utc) - dt).total_seconds() < max_age_seconds
        except Exception:
            pass
    return True


def read_git_update_state(state_file_fallback: str | Path | None = None) -> dict[str, Any]:
    """Read the newest update state between host-shared /tmp state and local state file."""
    candidates: list[Path] = []
    hr = _host_root()
    if hr is not None:
        candidates.append(hr / HOST_UPDATE_STATE_REL)
    if state_file_fallback:
        candidates.append(Path(state_file_fallback))

    best: dict[str, Any] = {}
    best_mtime = -1.0
    for cand in candidates:
        try:
            if cand.is_file():
                mtime = cand.stat().st_mtime
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict) and mtime >= best_mtime:
                    best = data
                    best_mtime = mtime
        except Exception:
            continue
    return best


def write_git_update_state(
    state: dict[str, Any],
    *,
    via_host_ns: bool = False,
    state_file_fallback: str | Path | None = None,
) -> None:
    """Persist update state to host-shared /tmp (when containerized) and local fallback file."""
    serialized = json.dumps(state, indent=2)
    targets: list[Path] = []
    if via_host_ns:
        hr = _host_root()
        if hr is not None:
            targets.append(hr / HOST_UPDATE_STATE_REL)
    if state_file_fallback:
        targets.append(Path(state_file_fallback))

    for target in targets:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(serialized, encoding="utf-8")
        except Exception as exc:
            logger.debug("Could not write git update state to %s: %s", target, exc)


def read_update_log_tail(max_chars: int = 2000) -> str:
    hr = _host_root()
    if hr is None:
        return ""
    log_path = hr / HOST_UPDATE_LOG_REL
    try:
        if log_path.is_file():
            content = log_path.read_text(encoding="utf-8", errors="ignore")
            return content[-max_chars:]
    except Exception:
        pass
    return ""


def _inspect_core_container_repo_mount() -> str | None:
    if not os.path.exists("/var/run/docker.sock"):
        return None
    try:
        import docker

        client = docker.from_env(timeout=5)
        try:
            container = client.containers.get("core_os_backend")
            mounts = container.attrs.get("Mounts") or []
            for m in mounts:
                if m.get("Destination") == "/app" and m.get("Source"):
                    src = Path(str(m["Source"]))
                    # Container mounts ./src -> /app, so parent is repo root
                    if src.name == "src":
                        return str(src.parent)
                    return str(src)
        finally:
            client.close()
    except Exception:
        return None
    return None


def detect_git_repo() -> tuple[str | None, bool]:
    """
    Locate the active PerfientOS Git repository.
    Returns `(repo_path, via_host_ns)` or `(None, False)` if unavailable.
    """
    hr = _host_root()
    env_repo = (os.environ.get("PERFIENT_GIT_REPO_DIR") or "").strip()
    if env_repo:
        if hr is not None and env_repo.startswith("/") and (hr / env_repo.lstrip("/") / ".git").exists():
            return env_repo, True
        p_env = Path(env_repo)
        if (p_env / ".git").exists():
            return str(p_env), False

    if hr is not None:
        host_candidates: list[str] = []
        mounted_root = _inspect_core_container_repo_mount()
        if mounted_root:
            host_candidates.append(mounted_root)
        host_candidates.extend(
            [
                "/home/perfientadmin/perfientos",
                "/opt/perfientos",
                "/opt/perfient",
                "/root/perfientos",
            ]
        )
        home_dir = hr / "home"
        if home_dir.is_dir():
            try:
                for child in sorted(home_dir.iterdir()):
                    cand = child / "perfientos"
                    if cand.is_dir():
                        host_candidates.append(f"/home/{child.name}/perfientos")
            except Exception:
                pass

        seen: set[str] = set()
        for host_repo in host_candidates:
            if not host_repo or host_repo in seen:
                continue
            seen.add(host_repo)
            mapped = hr / host_repo.lstrip("/")
            if (mapped / ".git").exists():
                return host_repo, True

    local_root = Path(__file__).resolve().parents[2]
    if (local_root / ".git").exists():
        return str(local_root), False

    return None, False


def _detect_host_repo_owner(repo_path: str) -> str | None:
    hr = _host_root()
    if hr is None or not repo_path.startswith("/"):
        return None
    try:
        from routers.device import _run_host_cmd

        rc, out, _ = _run_host_cmd(["stat", "-c", "%U", repo_path], timeout=5)
        owner = (out or "").strip()
        if rc == 0 and owner and owner != "UNKNOWN":
            return owner
    except Exception:
        pass
    return None


def run_git(
    repo_path: str,
    args: list[str],
    *,
    via_host_ns: bool,
    timeout: int = 30,
    owner: str | None = None,
) -> tuple[int, str, str]:
    """Run a git command safely against `repo_path` with `safe.directory` set."""
    full_args = ["git", "-c", f"safe.directory={repo_path}", "-C", repo_path, *args]
    if via_host_ns:
        from routers.device import _run_host_cmd

        cmd_str = " ".join(shlex.quote(a) for a in full_args)
        if owner and owner != "root":
            wrapped = f"su -s /bin/sh {shlex.quote(owner)} -c {shlex.quote(cmd_str)}"
            rc, out, err = _run_host_cmd(wrapped, timeout=timeout)
            if rc == 0:
                return rc, out, err
        return _run_host_cmd(full_args, timeout=timeout)

    try:
        proc = subprocess.run(
            full_args,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "Git command timed out"
    except Exception as exc:
        return 1, "", str(exc)


def _select_branch_and_remote(
    repo_path: str,
    *,
    via_host_ns: bool,
    owner: str | None,
) -> tuple[str, str, str]:
    rc_b, out_b, _ = run_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"], via_host_ns=via_host_ns, timeout=10, owner=owner)
    branch = (out_b or "").strip() if rc_b == 0 else ""
    if not branch or branch == "HEAD":
        branch = (os.environ.get("PERFIENT_UPDATE_BRANCH") or "main").strip()

    env_remote = (os.environ.get("PERFIENT_UPDATE_REMOTE") or "").strip()
    if env_remote:
        remote = env_remote
    else:
        rc_r, out_r, _ = run_git(
            repo_path,
            ["config", "--get", f"branch.{branch}.remote"],
            via_host_ns=via_host_ns,
            timeout=10,
            owner=owner,
        )
        remote = (out_r or "").strip() if rc_r == 0 and (out_r or "").strip() else "origin"

    rc_url, out_url, _ = run_git(
        repo_path,
        ["remote", "get-url", remote],
        via_host_ns=via_host_ns,
        timeout=10,
        owner=owner,
    )
    remote_url = (out_url or "").strip() if rc_url == 0 else ""
    return branch, remote, remote_url


def check_github_updates(
    *,
    force_refresh: bool = False,
    current_version: str = "1.0.0",
    state_reader: Callable[[], dict[str, Any]] | None = None,
    state_file_fallback: str | Path | None = None,
    repo_override: tuple[str | None, bool] | None = None,
) -> dict[str, Any] | None:
    """
    Check the connected Git repository against its GitHub remote.
    Returns `None` if no Git repository is detected so callers can fall back to feed-based checks.
    """
    repo_path, via_host_ns = repo_override if repo_override is not None else detect_git_repo()
    if not repo_path:
        return None

    owner = _detect_host_repo_owner(repo_path) if via_host_ns else None
    branch, remote, remote_url = _select_branch_and_remote(repo_path, via_host_ns=via_host_ns, owner=owner)

    fetch_error = ""
    if force_refresh:
        rc_f, _, err_f = run_git(
            repo_path,
            ["fetch", "--quiet", remote, branch],
            via_host_ns=via_host_ns,
            timeout=25,
            owner=owner,
        )
        if rc_f != 0:
            fetch_error = (err_f or "Could not reach GitHub remote").strip()[:400]

    _, out_head, _ = run_git(repo_path, ["rev-parse", "HEAD"], via_host_ns=via_host_ns, timeout=10, owner=owner)
    current_commit = (out_head or "").strip()
    current_short = current_commit[:7] if current_commit else ""

    _, out_subj, _ = run_git(repo_path, ["log", "-1", "--format=%s", "HEAD"], via_host_ns=via_host_ns, timeout=10, owner=owner)
    current_subject = (out_subj or "").strip()

    remote_ref = f"{remote}/{branch}"
    rc_rem, out_rem, _ = run_git(repo_path, ["rev-parse", remote_ref], via_host_ns=via_host_ns, timeout=10, owner=owner)
    if rc_rem != 0:
        # Fallback if remote tracking ref isn't fetched yet
        if not force_refresh and not fetch_error:
            rc_f2, _, err_f2 = run_git(
                repo_path,
                ["fetch", "--quiet", remote, branch],
                via_host_ns=via_host_ns,
                timeout=25,
                owner=owner,
            )
            if rc_f2 == 0:
                rc_rem, out_rem, _ = run_git(repo_path, ["rev-parse", remote_ref], via_host_ns=via_host_ns, timeout=10, owner=owner)
            else:
                fetch_error = (err_f2 or "").strip()[:400]

    latest_commit = (out_rem or "").strip() if rc_rem == 0 else current_commit
    latest_short = latest_commit[:7] if latest_commit else current_short

    commits_behind = 0
    commit_messages: list[str] = []
    if current_commit and latest_commit and current_commit != latest_commit:
        rc_cnt, out_cnt, _ = run_git(
            repo_path,
            ["rev-list", "--count", f"{current_commit}..{latest_commit}"],
            via_host_ns=via_host_ns,
            timeout=10,
            owner=owner,
        )
        if rc_cnt == 0 and (out_cnt or "").strip().isdigit():
            commits_behind = int(out_cnt.strip())

        if commits_behind > 0:
            rc_log, out_log, _ = run_git(
                repo_path,
                ["log", "--format=%h %s", "-n", "10", f"{current_commit}..{latest_commit}"],
                via_host_ns=via_host_ns,
                timeout=10,
                owner=owner,
            )
            if rc_log == 0 and out_log:
                commit_messages = [line.strip() for line in out_log.splitlines() if line.strip()]

    is_up_to_date = commits_behind == 0

    host_state = read_git_update_state(state_file_fallback)
    ext_state = state_reader() if state_reader else {}
    saved_state = host_state or ext_state
    if (
        isinstance(host_state, dict)
        and isinstance(ext_state, dict)
        and ext_state.get("started_ts", 0) > host_state.get("started_ts", 0)
    ):
        saved_state = ext_state

    update_error = None
    last_attempted_version = None
    update_step = None
    log_tail = read_update_log_tail()

    if _is_in_progress_fresh(saved_state):
        status = "in_progress"
        update_step = saved_state.get("step") or "updating"
        target_v = saved_state.get("target_version") or latest_short or current_short
        msg = f"Updating PerfientOS from GitHub ({branch} -> {target_v}: {update_step}) in background..."
    elif isinstance(saved_state, dict) and saved_state.get("status") == "failed":
        status = "update_failed"
        update_error = saved_state.get("error", "Git update interrupted or failed.")
        last_attempted_version = saved_state.get("target_version")
        msg = (
            f"GitHub update to {last_attempted_version or latest_short} failed ({update_error}). "
            f"Continuing safely on {branch} @ {current_short}."
        )
    elif not is_up_to_date:
        status = "update_available"
        msg = f"{commits_behind} new change(s) available on GitHub ({branch}: {latest_short})."
    elif fetch_error:
        status = "up_to_date"
        msg = f"Current build {branch} @ {current_short}. Could not reach GitHub ({fetch_error})."
    else:
        status = "up_to_date"
        msg = f"PerfientOS is up to date ({branch} @ {current_short})."

    return {
        "status": status,
        "source": "github",
        "can_auto_update": True,
        "repo_path": repo_path,
        "via_host_ns": via_host_ns,
        "branch": branch,
        "remote": remote,
        "remote_url": remote_url,
        "current_version": current_version,
        "latest_version": latest_short or current_version,
        "current_commit": current_commit,
        "current_commit_short": current_short,
        "current_commit_subject": current_subject,
        "latest_commit": latest_commit,
        "latest_commit_short": latest_short,
        "commits_behind": commits_behind,
        "commit_messages": commit_messages,
        "is_up_to_date": is_up_to_date,
        "fetch_error": fetch_error or None,
        "update_step": update_step,
        "update_error": update_error,
        "last_attempted_version": last_attempted_version,
        "rolled_back": bool((saved_state or {}).get("rolled_back", False)),
        "release_notes": "\n".join(commit_messages),
        "download_url": "",
        "target_platform": "box",
        "channel": branch,
        "message": msg,
        "log_tail": log_tail,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
    }


def _build_host_update_script(
    *,
    repo_path: str,
    branch: str,
    remote: str,
    target_commit: str,
    target_short: str,
    prev_commit: str,
    owner: str | None,
) -> str:
    git_prefix = f"git -c safe.directory={shlex.quote(repo_path)} -C {shlex.quote(repo_path)}"
    if owner and owner != "root":
        def run_as_owner(cmd: str) -> str:
            return f"su -s /bin/sh {shlex.quote(owner)} -c {shlex.quote(cmd)}"
    else:
        def run_as_owner(cmd: str) -> str:
            return cmd

    state_file = f"/{HOST_UPDATE_STATE_REL}"
    log_file = f"/{HOST_UPDATE_LOG_REL}"
    now_iso_cmd = "date -u +%Y-%m-%dT%H:%M:%SZ"
    post_cmd = (os.environ.get("PERFIENT_GIT_POST_UPDATE_CMD") or "").strip()

    compose_block = f"""
if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  COMPOSE_ARGS="-f docker-compose.yml"
  if [ -f docker-compose.appliance.yml ]; then
    if [ -d /mnt/storage ] || grep -q '^ENABLE_APPLIANCE_WATCHDOGS=1' .env 2>/dev/null; then
      COMPOSE_ARGS="$COMPOSE_ARGS -f docker-compose.appliance.yml"
    fi
  fi
  docker compose $COMPOSE_ARGS up -d --build
fi
"""
    if post_cmd:
        compose_block = f"{post_cmd}\n"

    return f"""#!/bin/sh
set -eu
STATE_FILE={shlex.quote(state_file)}
LOG_FILE={shlex.quote(log_file)}
REPO_DIR={shlex.quote(repo_path)}
exec >"$LOG_FILE" 2>&1

write_state() {{
  st="$1"
  step="$2"
  err="$3"
  cur="$4"
  now_ts="$({now_iso_cmd})"
  esc_err=$(printf '%s' "$err" | tr '\\n' ' ' | sed 's/"/\\"/g' | cut -c1-400)
  cat >"$STATE_FILE" <<EOF
{{
  "status": "$st",
  "step": "$step",
  "previous_commit": "{prev_commit}",
  "target_commit": "{target_commit}",
  "target_version": "{target_short}",
  "current_commit": "$cur",
  "branch": "{branch}",
  "error": "$esc_err",
  "updated_at": "$now_ts"
}}
EOF
}}

on_fail() {{
  last_err=$(tail -n 5 "$LOG_FILE" 2>/dev/null || echo "Git update failed")
  write_state "failed" "failed" "$last_err" "{prev_commit}"
}}
trap on_fail EXIT

echo "[PerfientOS Git Updater] Starting update in $REPO_DIR ({branch}: {prev_commit} -> {target_commit})"
write_state "in_progress" "pulling" "" "{prev_commit}"
cd "$REPO_DIR"

{run_as_owner(f"{git_prefix} fetch --prune {shlex.quote(remote)} {shlex.quote(branch)}")}
if ! {run_as_owner(f"{git_prefix} pull --ff-only {shlex.quote(remote)} {shlex.quote(branch)}")}; then
  echo "[PerfientOS Git Updater] Fast-forward pull blocked by local changes; stashing local changes..."
  STASH_MSG="perfient-auto-update-$(date -u +%Y%m%d%H%M%S)"
  {run_as_owner(f"{git_prefix} stash push -m {shlex.quote('$STASH_MSG')}")} || true
  {run_as_owner(f"{git_prefix} pull --ff-only {shlex.quote(remote)} {shlex.quote(branch)}")}
fi

NEW_HEAD=$({run_as_owner(f"{git_prefix} rev-parse HEAD")})
echo "[PerfientOS Git Updater] Pulled commit $NEW_HEAD"
write_state "in_progress" "rebuilding" "" "$NEW_HEAD"

{compose_block.strip()}

trap - EXIT
write_state "completed" "done" "" "$NEW_HEAD"
echo "[PerfientOS Git Updater] Update complete at $NEW_HEAD"
"""


def start_background_git_update(
    update_info: dict[str, Any],
    *,
    state_writer: Callable[[dict[str, Any]], None] | None = None,
    state_file_fallback: str | Path | None = None,
    on_complete: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """
    Launch `git pull` and service rebuild/restart in the background.
    Returns immediately with `status="in_progress"`.
    """
    repo_path = str(update_info.get("repo_path") or "").strip()
    if not repo_path:
        raise ValueError("No Git repository path available for GitHub update.")

    via_host_ns = bool(update_info.get("via_host_ns", False))
    branch = str(update_info.get("branch") or "main").strip()
    remote = str(update_info.get("remote") or "origin").strip()
    prev_commit = str(update_info.get("current_commit") or "").strip()
    target_commit = str(update_info.get("latest_commit") or "").strip()
    target_short = str(update_info.get("latest_commit_short") or target_commit[:7] or "latest").strip()

    existing = read_git_update_state(state_file_fallback)
    if _is_in_progress_fresh(existing, max_age_seconds=900):
        return {
            "ok": True,
            "desktop": False,
            "source": "github",
            "status": "in_progress",
            "already_running": True,
            "target_commit": existing.get("target_commit") or target_commit,
            "target_version": existing.get("target_version") or target_short,
            "message": "A GitHub update is already running in the background.",
        }

    initial_state = {
        "status": "in_progress",
        "step": "pulling",
        "source": "github",
        "previous_commit": prev_commit,
        "target_commit": target_commit,
        "target_version": target_short,
        "branch": branch,
        "started_ts": time.time(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    write_git_update_state(initial_state, via_host_ns=via_host_ns, state_file_fallback=state_file_fallback)
    if state_writer:
        state_writer(initial_state)

    owner = _detect_host_repo_owner(repo_path) if via_host_ns else None

    if via_host_ns and os.path.exists("/var/run/docker.sock"):
        hr = _host_root()
        if hr is None:
            raise RuntimeError("HOST_ROOT is not mounted; cannot dispatch detached host updater.")
        script_path = hr / HOST_UPDATE_SCRIPT_REL
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_body = _build_host_update_script(
            repo_path=repo_path,
            branch=branch,
            remote=remote,
            target_commit=target_commit,
            target_short=target_short,
            prev_commit=prev_commit,
            owner=owner,
        )
        script_path.write_text(script_body, encoding="utf-8", newline="\n")
        try:
            os.chmod(script_path, 0o755)
        except Exception:
            pass

        import docker

        client = docker.from_env(timeout=20)
        try:
            try:
                old = client.containers.get("perfient_git_updater")
                old.remove(force=True)
            except Exception:
                pass

            target_img = None
            try:
                c = client.containers.get("core_os_backend")
                if c and c.image:
                    target_img = c.image.id
            except Exception:
                pass
            if not target_img:
                for img in client.images.list():
                    if img.id:
                        target_img = img.id
                        break
            if not target_img:
                raise RuntimeError("Could not resolve a container image to launch host updater.")

            client.containers.run(
                target_img,
                ["nsenter", "-t", "1", "-m", "-u", "-i", "-n", "-p", "--", "sh", f"/{HOST_UPDATE_SCRIPT_REL}"],
                name="perfient_git_updater",
                privileged=True,
                pid_mode="host",
                network_mode="host",
                detach=True,
                remove=True,
            )
        finally:
            client.close()

        return {
            "ok": True,
            "desktop": False,
            "source": "github",
            "status": "in_progress",
            "target_commit": target_commit,
            "target_version": target_short,
            "branch": branch,
            "message": f"Pulling latest GitHub changes ({branch} -> {target_short}) and rebuilding services in the background.",
        }

    # Direct host / local thread fallback (no container self-restart)
    def _run_local_thread() -> None:
        try:
            rc_f, _, err_f = run_git(repo_path, ["fetch", "--prune", remote, branch], via_host_ns=via_host_ns, timeout=45, owner=owner)
            if rc_f != 0:
                raise RuntimeError((err_f or "git fetch failed").strip())

            rc_p, out_p, err_p = run_git(repo_path, ["pull", "--ff-only", remote, branch], via_host_ns=via_host_ns, timeout=60, owner=owner)
            if rc_p != 0:
                # Try stash + ff-only pull if working tree edits blocked fast-forward
                run_git(repo_path, ["stash", "push", "-m", "perfient-auto-update-backup"], via_host_ns=via_host_ns, timeout=20, owner=owner)
                rc_p2, out_p2, err_p2 = run_git(repo_path, ["pull", "--ff-only", remote, branch], via_host_ns=via_host_ns, timeout=60, owner=owner)
                if rc_p2 != 0:
                    raise RuntimeError((err_p2 or out_p2 or err_p or out_p or "git pull failed").strip())

            _, out_head, _ = run_git(repo_path, ["rev-parse", "HEAD"], via_host_ns=via_host_ns, timeout=10, owner=owner)
            new_head = (out_head or "").strip()

            done_state = {
                "status": "completed",
                "step": "done",
                "source": "github",
                "previous_commit": prev_commit,
                "target_commit": target_commit,
                "target_version": target_short,
                "current_commit": new_head,
                "branch": branch,
                "started_ts": initial_state["started_ts"],
                "started_at": initial_state["started_at"],
                "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            write_git_update_state(done_state, via_host_ns=via_host_ns, state_file_fallback=state_file_fallback)
            if state_writer:
                state_writer(done_state)
            if on_complete:
                on_complete()
        except Exception as exc:
            logger.error("Background GitHub update failed: %s", exc)
            fail_state = {
                "status": "failed",
                "step": "failed",
                "source": "github",
                "previous_commit": prev_commit,
                "target_commit": target_commit,
                "target_version": target_short,
                "branch": branch,
                "error": str(exc)[:500],
                "rolled_back": False,
                "started_ts": initial_state["started_ts"],
                "started_at": initial_state["started_at"],
                "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            write_git_update_state(fail_state, via_host_ns=via_host_ns, state_file_fallback=state_file_fallback)
            if state_writer:
                state_writer(fail_state)
            if on_complete:
                on_complete()

    threading.Thread(target=_run_local_thread, name="perfient-git-updater", daemon=True).start()
    return {
        "ok": True,
        "desktop": False,
        "source": "github",
        "status": "in_progress",
        "target_commit": target_commit,
        "target_version": target_short,
        "branch": branch,
        "message": f"Pulling GitHub update ({branch} -> {target_short}) in the background.",
    }
