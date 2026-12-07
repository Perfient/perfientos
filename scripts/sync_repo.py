#!/usr/bin/env python3
"""Sync a local PerfientOS working source directory with the Git repository and merge updates to GitHub.

Default workflow:
  1. Mirrors tracked project files from --source into --git-repo (respecting .gitignore & safety exclusions).
  2. Optionally repacks App Hub .zip archives (--repack) and runs doc/test checks (--test).
  3. Fetches and merges remote GitHub updates, runs a secret scan, commits, and pushes (--push).
  4. Back-syncs any merged/repacked updates into --source so both directories remain identical.

Examples:
  # Preview what would change (using --source or PERFIENT_SOURCE_DIR)
  python scripts/sync_repo.py --source /path/to/sourcecode/perfientos --dry-run

  # Sync source -> git, repack apps, run tests, commit, and push to GitHub
  python scripts/sync_repo.py --source /path/to/sourcecode/perfientos --repack --test --push -m "Sync latest updates"

  # Pull latest GitHub changes and sync git -> source (using PERFIENT_SOURCE_DIR env var)
  python scripts/sync_repo.py --direction git-to-source --pull
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


DEFAULT_SOURCE_DIR = (
    Path(os.environ["PERFIENT_SOURCE_DIR"]) if os.environ.get("PERFIENT_SOURCE_DIR") else None
)
DEFAULT_GIT_DIR = (
    Path(os.environ["PERFIENT_GIT_DIR"])
    if os.environ.get("PERFIENT_GIT_DIR")
    else Path(__file__).resolve().parents[1]
)

IGNORED_DIR_NAMES = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
    "node_modules",
    ".mypy_cache",
    ".ruff_cache",
    "htmlcov",
    ".vscode",
    ".idea",
}

IGNORED_REL_PREFIXES = (
    "data/.secrets/",
    "data/.sandboxes/",
    "data/apps/apps/",
    "openwrt_config/",
    "storage/",
    "models/",
)

IGNORED_REL_EXACT = {
    "cookies.txt",
    "data/interconnections.json",
    ".coverage",
}

IGNORED_FILE_GLOBS = (
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "*$py.class",
    "*.sqlite3",
    "*.sqlite3-*",
    "*.log",
    "*.tar.gz",
    "*.pem",
    "*.key",
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
)

# Secret scanner regexes for pre-push safety (excludes tests/ fixtures and obvious placeholders)
SECRET_PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("polar_token", re.compile(r"\bpolar_(?:oat|whs)_[A-Za-z0-9_\-]{12,}\b")),
]

PLACEHOLDER_SNIPPETS = (
    "xxxxxxxx",
    "1234567890",
    "example",
    "placeholder",
    "your-api-key",
    "replace-with",
)


def is_ignored_rel(rel_posix: str) -> bool:
    """Return True if a repo-relative POSIX path must be excluded from syncing."""
    parts = rel_posix.split("/")
    if any(part in IGNORED_DIR_NAMES for part in parts[:-1]):
        return True

    name = parts[-1]
    if name in IGNORED_DIR_NAMES:
        return True

    # Stray redirected-command filenames (e.g., accidental shell typos)
    if name.startswith("-files ") or "\uf07c" in name:
        return True

    # Environment secrets: ignore .env and .env.*, keep .env.example
    if (name == ".env" or name.startswith(".env.")) and name != ".env.example":
        return True

    if rel_posix in IGNORED_REL_EXACT:
        return True

    for prefix in IGNORED_REL_PREFIXES:
        if rel_posix.startswith(prefix) or rel_posix == prefix.rstrip("/"):
            return True

    # Ignore stray ad-hoc zip files directly under data/apps/ (official archives live in data/apps/packages/)
    if len(parts) == 3 and parts[0] == "data" and parts[1] == "apps" and name.endswith(".zip"):
        return True

    for pat in IGNORED_FILE_GLOBS:
        if fnmatch.fnmatch(name, pat):
            return True

    return False


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_files(root: Path) -> dict[str, Path]:
    """Walk root and return {rel_posix: abs_path} for all non-ignored files."""
    files: dict[str, Path] = {}
    for cur_root, dirs, filenames in os.walk(root):
        cur_path = Path(cur_root)
        rel_dir = cur_path.relative_to(root).as_posix()
        rel_dir_prefix = "" if rel_dir == "." else rel_dir + "/"

        # Prune ignored directories early
        kept_dirs = []
        for d in sorted(dirs):
            if d in IGNORED_DIR_NAMES:
                continue
            d_rel = rel_dir_prefix + d + "/"
            if any(d_rel.startswith(p) for p in IGNORED_REL_PREFIXES):
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in sorted(filenames):
            rel = rel_dir_prefix + fname
            if is_ignored_rel(rel):
                continue
            files[rel] = cur_path / fname
    return files


def prune_empty_dirs(root: Path, dry_run: bool = False) -> None:
    """Remove empty directories left behind after deletions (excluding .git and ignored dirs)."""
    for cur_root, dirs, filenames in os.walk(root, topdown=False):
        cur_path = Path(cur_root)
        if cur_path == root:
            continue
        rel = cur_path.relative_to(root).as_posix()
        if rel == ".git" or rel.startswith(".git/"):
            continue
        if any(part in IGNORED_DIR_NAMES for part in rel.split("/")):
            continue
        try:
            if not any(cur_path.iterdir()):
                if not dry_run:
                    cur_path.rmdir()
        except OSError:
            pass


def sync_one_way(
    src_root: Path,
    dst_root: Path,
    *,
    delete: bool = True,
    dry_run: bool = False,
) -> tuple[list[str], list[str], list[str]]:
    """Mirror non-ignored files from src_root -> dst_root. Returns (added, updated, deleted)."""
    src_files = collect_files(src_root)
    dst_files = collect_files(dst_root)

    added: list[str] = []
    updated: list[str] = []
    deleted: list[str] = []

    for rel, src_path in src_files.items():
        dst_path = dst_root / rel
        if rel not in dst_files:
            added.append(rel)
            if not dry_run:
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dst_path)
        else:
            if src_path.stat().st_size != dst_path.stat().st_size or sha256_file(src_path) != sha256_file(dst_path):
                updated.append(rel)
                if not dry_run:
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, dst_path)

    if delete:
        for rel, dst_path in dst_files.items():
            if rel not in src_files:
                deleted.append(rel)
                if not dry_run:
                    dst_path.unlink(missing_ok=True)
        if deleted:
            prune_empty_dirs(dst_root, dry_run=dry_run)

    return added, updated, deleted


def sync_bidirectional(
    dir_a: Path,
    dir_b: Path,
    *,
    dry_run: bool = False,
) -> tuple[list[str], list[str]]:
    """Newest-wins bidirectional sync (never deletes). Returns (copied_a_to_b, copied_b_to_a)."""
    files_a = collect_files(dir_a)
    files_b = collect_files(dir_b)
    all_keys = sorted(set(files_a) | set(files_b))

    a_to_b: list[str] = []
    b_to_a: list[str] = []

    for rel in all_keys:
        in_a = rel in files_a
        in_b = rel in files_b
        if in_a and not in_b:
            a_to_b.append(rel)
            if not dry_run:
                dst = dir_b / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(files_a[rel], dst)
        elif in_b and not in_a:
            b_to_a.append(rel)
            if not dry_run:
                dst = dir_a / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(files_b[rel], dst)
        else:
            pa, pb = files_a[rel], files_b[rel]
            if pa.stat().st_size == pb.stat().st_size and sha256_file(pa) == sha256_file(pb):
                continue
            if pa.stat().st_mtime >= pb.stat().st_mtime:
                a_to_b.append(rel)
                if not dry_run:
                    shutil.copy2(pa, pb)
            else:
                b_to_a.append(rel)
                if not dry_run:
                    shutil.copy2(pb, pa)

    return a_to_b, b_to_a


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path,
    check: bool = True,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    print(f"$ {' '.join(cmd)}")
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        check=check,
        text=True,
        capture_output=capture,
    )


def scan_staged_secrets(git_repo: Path) -> list[tuple[str, int, str]]:
    """Scan staged added/modified text files for accidental real secrets."""
    proc = run_cmd(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=AM"],
        cwd=git_repo,
        capture=True,
    )
    findings: list[tuple[str, int, str]] = []
    for rel in proc.stdout.splitlines():
        rel = rel.strip()
        if not rel or rel.startswith("tests/") or rel.endswith((".zip", ".png", ".jpg", ".jpeg", ".ico")):
            continue
        fp = git_repo / rel
        if not fp.is_file():
            continue
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            lower = line.lower()
            if any(ph in lower for ph in PLACEHOLDER_SNIPPETS):
                continue
            for label, rx in SECRET_PATTERNS:
                if rx.search(line):
                    findings.append((rel, lineno, label))
    return findings


def print_sync_summary(
    label: str,
    added: list[str],
    updated: list[str],
    deleted: list[str],
    dry_run: bool,
) -> None:
    prefix = "[DRY-RUN] " if dry_run else ""
    print(f"\n=== {prefix}{label} ===")
    print(f"  Added:   {len(added)}")
    print(f"  Updated: {len(updated)}")
    print(f"  Deleted: {len(deleted)}")
    for rel in added[:30]:
        print(f"    + {rel}")
    if len(added) > 30:
        print(f"    ... (+{len(added) - 30} more added)")
    for rel in updated[:30]:
        print(f"    ~ {rel}")
    if len(updated) > 30:
        print(f"    ... (+{len(updated) - 30} more updated)")
    for rel in deleted[:30]:
        print(f"    - {rel}")
    if len(deleted) > 30:
        print(f"    ... (+{len(deleted) - 30} more deleted)")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sync PerfientOS sourcecode directory with the GitHub Git repository and merge updates.",
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE_DIR,
        help="Source workspace directory (or set PERFIENT_SOURCE_DIR env var)",
    )
    parser.add_argument(
        "--git-repo",
        type=Path,
        default=DEFAULT_GIT_DIR,
        help="Git repository root directory (defaults to PERFIENT_GIT_DIR or this repo root)",
    )
    parser.add_argument(
        "--direction",
        choices=("source-to-git", "git-to-source", "bidirectional"),
        default="source-to-git",
        help="Sync direction (default: source-to-git)",
    )
    parser.add_argument("--remote", default="origin", help="Git remote name (default: origin)")
    parser.add_argument("--branch", default="main", help="Git branch name (default: main)")
    parser.add_argument("--pull", action="store_true", help="Fetch and merge remote updates from GitHub before syncing/pushing")
    parser.add_argument("--push", action="store_true", help="Fetch/merge remote updates, commit synced changes, and push to GitHub")
    parser.add_argument("-m", "--message", default="", help="Git commit message (auto-generated if omitted)")
    parser.add_argument("--repack", action="store_true", help="Run scripts/repack_all_apps.py if any file under data/apps/ changed")
    parser.add_argument("--test", action="store_true", help="Run doc check and pytest suite before committing/pushing")
    parser.add_argument("--no-delete", action="store_true", help="Do not delete files from destination that are absent in source")
    parser.add_argument("--no-backsync", action="store_true", help="Do not copy repacked/merged updates back to --source")
    parser.add_argument("--skip-secret-scan", action="store_true", help="Skip pre-commit secret scanning")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files or Git")
    args = parser.parse_args()

    if args.source is None:
        print(
            "Error: --source is required (or set the PERFIENT_SOURCE_DIR environment variable).",
            file=sys.stderr,
        )
        return 1

    src_dir = args.source.resolve()
    git_dir = args.git_repo.resolve()

    if not src_dir.is_dir():
        print(f"Error: source directory does not exist: {src_dir}", file=sys.stderr)
        return 1
    if not (git_dir / ".git").exists():
        print(f"Error: git repository does not exist or is not initialized: {git_dir}", file=sys.stderr)
        return 1

    # 1. Optional pull from GitHub before git-to-source or bidirectional sync
    if args.pull and args.direction in ("git-to-source", "bidirectional"):
        print(f"\n=== Fetching & merging {args.remote}/{args.branch} ===")
        if args.dry_run:
            run_cmd(["git", "fetch", "--dry-run", args.remote, args.branch], cwd=git_dir)
        else:
            run_cmd(["git", "fetch", args.remote, args.branch], cwd=git_dir)
            run_cmd(["git", "merge", "--no-edit", f"{args.remote}/{args.branch}"], cwd=git_dir)

    # 2. Perform file sync
    changed_files: list[str] = []
    added: list[str] = []
    updated: list[str] = []
    deleted: list[str] = []

    if args.direction == "source-to-git":
        added, updated, deleted = sync_one_way(
            src_dir,
            git_dir,
            delete=not args.no_delete,
            dry_run=args.dry_run,
        )
        print_sync_summary(f"Sync {src_dir} -> {git_dir}", added, updated, deleted, args.dry_run)
        changed_files = added + updated + deleted
    elif args.direction == "git-to-source":
        added, updated, deleted = sync_one_way(
            git_dir,
            src_dir,
            delete=not args.no_delete,
            dry_run=args.dry_run,
        )
        print_sync_summary(f"Sync {git_dir} -> {src_dir}", added, updated, deleted, args.dry_run)
        changed_files = added + updated + deleted
    else:
        a_to_b, b_to_a = sync_bidirectional(src_dir, git_dir, dry_run=args.dry_run)
        print(f"\n=== {'[DRY-RUN] ' if args.dry_run else ''}Bidirectional Sync ===")
        print(f"  source -> git: {len(a_to_b)} files")
        for rel in a_to_b[:30]:
            print(f"    -> {rel}")
        print(f"  git -> source: {len(b_to_a)} files")
        for rel in b_to_a[:30]:
            print(f"    <- {rel}")
        changed_files = a_to_b + b_to_a

    # 3. Optional repack of App Hub archives when data/apps/ changed
    apps_changed = any(
        p.startswith("data/apps/") and not p.startswith("data/apps/packages/")
        for p in changed_files
    )
    if args.repack and apps_changed:
        repack_script = git_dir / "scripts" / "repack_all_apps.py"
        if repack_script.is_file():
            print("\n=== Repacking App Hub Archives ===")
            if args.dry_run:
                print(f"[DRY-RUN] Would run: {sys.executable} {repack_script}")
            else:
                run_cmd([sys.executable, str(repack_script)], cwd=git_dir)

    # 4. Optional verification checks
    if args.test:
        print("\n=== Running Verification Checks ===")
        if args.dry_run:
            print("[DRY-RUN] Would run update_app_knowledge_base.py --check and pytest tests/ -q")
        else:
            kb_script = git_dir / "scripts" / "update_app_knowledge_base.py"
            if kb_script.is_file():
                run_cmd([sys.executable, str(kb_script), "--check"], cwd=git_dir)
            run_cmd([sys.executable, "-m", "pytest", "tests/", "-q"], cwd=git_dir)

    # 5. Merge remote GitHub updates, commit, and push
    if args.push:
        print(f"\n=== Merging & Pushing to {args.remote}/{args.branch} ===")
        if args.dry_run:
            run_cmd(["git", "status", "--short"], cwd=git_dir)
            print(f"[DRY-RUN] Would fetch {args.remote}/{args.branch}, commit changes, merge remote, and push.")
            return 0

        # Ensure we are on the target branch
        cur_branch = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=git_dir, capture=True).stdout.strip()
        if cur_branch != args.branch:
            run_cmd(["git", "checkout", args.branch], cwd=git_dir)

        # Stage all tracked/untracked changes (respecting .gitignore)
        run_cmd(["git", "add", "-A"], cwd=git_dir)

        # Pre-commit secret scan
        if not args.skip_secret_scan:
            leaks = scan_staged_secrets(git_dir)
            if leaks:
                print("\nERROR: Potential secret detected in staged files:", file=sys.stderr)
                for rel, lineno, label in leaks:
                    print(f"  - {rel}:{lineno} ({label})", file=sys.stderr)
                print("Aborting commit/push. Review these lines or pass --skip-secret-scan if intentional.", file=sys.stderr)
                return 2

        # Commit if there are staged changes
        diff_check = run_cmd(["git", "diff", "--cached", "--quiet"], cwd=git_dir, check=False)
        if diff_check.returncode != 0:
            timestamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
            commit_msg = args.message.strip() or (
                f"Sync updates from sourcecode ({timestamp}: "
                f"+{len(added)} ~{len(updated)} -{len(deleted)})"
            )
            run_cmd(["git", "commit", "-m", commit_msg], cwd=git_dir)
        else:
            print("No local changes to commit.")

        # Fetch and merge any upstream commits on GitHub before pushing
        run_cmd(["git", "fetch", args.remote, args.branch], cwd=git_dir)
        behind = run_cmd(
            ["git", "rev-list", "--count", f"HEAD..{args.remote}/{args.branch}"],
            cwd=git_dir,
            capture=True,
        ).stdout.strip()
        if behind and int(behind) > 0:
            print(f"Merging {behind} remote commit(s) from {args.remote}/{args.branch}...")
            merge_proc = run_cmd(
                ["git", "merge", "--no-edit", f"{args.remote}/{args.branch}"],
                cwd=git_dir,
                check=False,
            )
            if merge_proc.returncode != 0:
                print(
                    "ERROR: Merge conflict with GitHub remote. Resolve conflicts in "
                    f"{git_dir}, commit, and re-run push.",
                    file=sys.stderr,
                )
                return 3

        # Push merged branch to GitHub
        run_cmd(["git", "push", args.remote, args.branch], cwd=git_dir)

        # Back-sync git -> sourcecode so both directories stay 100% aligned
        if not args.no_backsync and args.direction == "source-to-git":
            b_add, b_upd, b_del = sync_one_way(git_dir, src_dir, delete=True, dry_run=False)
            if b_add or b_upd or b_del:
                print_sync_summary(f"Back-sync {git_dir} -> {src_dir}", b_add, b_upd, b_del, False)

    print("\nSync completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
