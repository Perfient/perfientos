"""
Tests for GitHub-backed Check for Updates, notification status, and background git pull + update.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

REPO_ROOT = Path(__file__).resolve().parent.parent

import server  # noqa: E402
from core import git_updater  # noqa: E402
from routers import device  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
        errors="replace",
    )
    return (proc.stdout or "").strip()


def test_github_check_detects_new_commits_and_pulls_in_background():
    """Every new GitHub commit triggers update_available, and apply-update pulls in the background."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="perfient_git_update_test_"))
    prev_override = server.app.dependency_overrides.get(device.get_current_session_user)
    try:
        bare_remote = tmp_dir / "remote.git"
        local_repo = tmp_dir / "local_box_repo"
        dev_clone = tmp_dir / "dev_clone"
        state_file = tmp_dir / "update_state.json"

        subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare_remote)], check=True, capture_output=True)
        subprocess.run(["git", "clone", str(bare_remote), str(local_repo)], check=True, capture_output=True)
        _git(local_repo, "checkout", "-B", "main")
        _git(local_repo, "config", "user.name", "Perfient CI")
        _git(local_repo, "config", "user.email", "ci@perfient.com")
        (local_repo / "app.txt").write_text("v1\n", encoding="utf-8")
        _git(local_repo, "add", "app.txt")
        _git(local_repo, "commit", "-m", "feat: initial release")
        _git(local_repo, "push", "-u", "origin", "main")

        subprocess.run(["git", "clone", "-b", "main", str(bare_remote), str(dev_clone)], check=True, capture_output=True)
        _git(dev_clone, "config", "user.name", "Developer")
        _git(dev_clone, "config", "user.email", "dev@perfient.com")
        (dev_clone / "app.txt").write_text("v2\n", encoding="utf-8")
        _git(dev_clone, "add", "app.txt")
        _git(dev_clone, "commit", "-m", "feat: add github commit two")
        _git(dev_clone, "push", "origin", "main")
        commit_two = _git(dev_clone, "rev-parse", "HEAD")

        server.app.dependency_overrides[device.get_current_session_user] = lambda: "perfientadmin"
        client = TestClient(server.app)

        with (
            patch.dict(os.environ, {"PERFIENT_GIT_REPO_DIR": str(local_repo)}),
            patch.object(device, "UPDATE_STATE_FILE", str(state_file)),
            patch.object(git_updater, "_host_root", return_value=None),
        ):
            device._UPDATE_CACHE["checked_at"] = 0.0
            device._UPDATE_CACHE["result"] = None

            # 1. Check for updates detects commit #2 from GitHub remote
            chk_res = client.post("/api/device/check-updates")
            assert chk_res.status_code == 200
            chk = chk_res.json()
            assert chk["source"] == "github"
            assert chk["status"] == "update_available"
            assert chk["is_up_to_date"] is False
            assert chk["can_auto_update"] is True
            assert chk["commits_behind"] == 1
            assert chk["latest_commit"] == commit_two
            assert any("feat: add github commit two" in m for m in chk["commit_messages"])

            # 2. Polling GET /api/device/update-status surfaces same status
            st_res = client.get("/api/device/update-status")
            assert st_res.status_code == 200
            assert st_res.json()["status"] == "update_available"
            assert st_res.json()["latest_commit"] == commit_two

            # 3. Apply update triggers background pull and completes
            apply_res = client.post("/api/device/apply-update")
            assert apply_res.status_code == 200
            apply_payload = apply_res.json()
            assert apply_payload["ok"] is True
            assert apply_payload["status"] == "in_progress"
            assert apply_payload["target_commit"] == commit_two

            deadline = time.time() + 15.0
            final_status = None
            while time.time() < deadline:
                poll_res = client.post("/api/device/check-updates")
                assert poll_res.status_code == 200
                cand = poll_res.json()
                if cand["is_up_to_date"] and cand["status"] == "up_to_date":
                    final_status = cand
                    break
                time.sleep(0.1)

            assert final_status is not None, "Background git pull did not complete in time"
            assert final_status["commits_behind"] == 0
            assert final_status["current_commit"] == commit_two
            assert "v2" in (local_repo / "app.txt").read_text(encoding="utf-8")

            # 4. Subsequent GitHub commit #3 notifies again cleanly
            (dev_clone / "app.txt").write_text("v3\n", encoding="utf-8")
            _git(dev_clone, "add", "app.txt")
            _git(dev_clone, "commit", "-m", "fix: commit three notification")
            _git(dev_clone, "push", "origin", "main")
            commit_three = _git(dev_clone, "rev-parse", "HEAD")

            chk2 = client.post("/api/device/check-updates").json()
            assert chk2["status"] == "update_available"
            assert chk2["is_up_to_date"] is False
            assert chk2["commits_behind"] == 1
            assert chk2["latest_commit"] == commit_three
            assert any("fix: commit three notification" in m for m in chk2["commit_messages"])
    finally:
        if prev_override is None:
            server.app.dependency_overrides.pop(device.get_current_session_user, None)
        else:
            server.app.dependency_overrides[device.get_current_session_user] = prev_override
        device._UPDATE_CACHE["checked_at"] = 0.0
        device._UPDATE_CACHE["result"] = None
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_host_update_script_and_frontend_github_update_ui():
    """Verify host detached script generation and Settings/global banner notification hooks."""
    script = git_updater._build_host_update_script(
        repo_path="/home/perfientadmin/perfientos",
        branch="main",
        remote="origin",
        target_commit="abcdef1234567",
        target_short="abcdef1",
        prev_commit="0000000111111",
        owner="perfientadmin",
    )
    assert "git -c safe.directory=" in script
    assert "fetch --prune" in script
    assert "pull --ff-only" in script
    assert "docker compose" in script
    assert "su -s /bin/sh perfientadmin" in script

    settings_js = (REPO_ROOT / "frontend" / "js" / "settings.js").read_text(encoding="utf-8")
    index_html = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "/api/device/update-status" in settings_js
    assert "/api/device/apply-update" in settings_js
    assert "promptAndStartSystemUpdate" in settings_js
    assert "dismiss_update_commit" in settings_js
    assert "pollBackgroundUpdateProgress" in settings_js
    assert "pollGithubUpdateNotification" in settings_js
    assert "settings.js?v=2.10.0-github-updates" in index_html
