"""
SSRF-Safe GitHub Repository Archive Fetcher for PerfientOS.
Allows importing public apps, SKILL.md packages, or MCP repos from https://github.com/<owner>/<repo>
without invoking arbitrary git hooks or permitting arbitrary internal URL fetches.
"""
from __future__ import annotations

import logging
import os
import re
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9_./-]{1,128}$")


def parse_github_repo_url(url: str) -> tuple[str, str, str | None]:
    """Validate and parse a public GitHub URL into (owner, repo, optional_branch)."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("GitHub repository URL is required.")

    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ValueError("Only https://github.com/<owner>/<repo> URLs are permitted.")
    if (parsed.hostname or "").lower() != "github.com":
        raise ValueError("Only github.com repository URLs are permitted.")
    if parsed.username or parsed.password or parsed.port:
        raise ValueError("Invalid GitHub URL authority.")

    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        raise ValueError("GitHub URL must include owner and repository name (e.g. https://github.com/owner/repo).")

    owner = parts[0]
    repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    if not _SEGMENT_RE.fullmatch(owner) or not _SEGMENT_RE.fullmatch(repo) or owner in {".", ".."} or repo in {".", ".."}:
        raise ValueError("Invalid GitHub owner or repository name.")

    branch: str | None = None
    if len(parts) >= 4 and parts[2] == "tree":
        candidate_branch = "/".join(parts[3:])
        if ".." in candidate_branch or not _BRANCH_RE.fullmatch(candidate_branch):
            raise ValueError("Invalid GitHub branch name.")
        branch = candidate_branch

    return owner, repo, branch


def download_github_repo_zip(
    url: str,
    dest_zip: Path,
    *,
    max_bytes: int = 100 * 1024 * 1024,
    timeout: float = 45.0,
) -> tuple[Path, str]:
    """Download a public GitHub repo archive (.zip) safely with size cap."""
    owner, repo, branch = parse_github_repo_url(url)
    candidate_branches = [branch] if branch else ["main", "master"]
    last_status = None

    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for br in candidate_branches:
            archive_url = f"https://codeload.github.com/{owner}/{repo}/zip/refs/heads/{br}"
            with client.stream("GET", archive_url, headers={"User-Agent": "PerfientOS/2.0"}) as resp:
                last_status = resp.status_code
                if resp.status_code == 404 and not branch:
                    continue
                if resp.status_code >= 400:
                    raise ValueError(f"GitHub download failed with HTTP {resp.status_code} for branch '{br}'.")

                dest_zip.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with open(dest_zip, "wb") as out_f:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        if not chunk:
                            continue
                        written += len(chunk)
                        if written > max_bytes:
                            raise ValueError("GitHub repository archive exceeds 100 MB safety limit.")
                        out_f.write(chunk)
                return dest_zip, repo

    raise ValueError(
        f"Could not download GitHub repository '{owner}/{repo}' (tried branches {candidate_branches}; HTTP {last_status})."
    )


def safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    *,
    max_uncompressed: int = 500 * 1024 * 1024,
    preserve_exec_bits: bool = False,
) -> list[str]:
    """
    Safely extract a zip archive into dest_dir with Zip-Slip, size-bomb, and symlink validation.

    Internal relative symlinks whose targets resolve strictly within the archive's root
    boundary are validated and skipped (never materialized as OS symlinks or bogus files);
    absolute, empty, or escaping symlinks raise PermissionError.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    skipped_symlinks: list[str] = []
    entries_to_extract: list[zipfile.ZipInfo] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()

        top_segments: set[str] = set()
        has_nested_entries = False
        for info in infos:
            norm_name = (info.filename or "").replace("\\", "/").lstrip("/")
            if not norm_name:
                continue
            head = norm_name.split("/", 1)[0]
            if head and head != "__MACOSX":
                top_segments.add(head)
                if "/" in norm_name or info.is_dir():
                    has_nested_entries = True

        if len(top_segments) == 1 and has_nested_entries:
            symlink_boundary = (dest_resolved / next(iter(top_segments))).resolve()
        else:
            symlink_boundary = dest_resolved

        total_uncompressed = 0
        for info in infos:
            fname = info.filename or ""
            if not fname or "\x00" in fname:
                raise PermissionError(f"Malicious zip archive: entry '{fname}' attempts path traversal!")

            target = (dest_dir / fname).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise PermissionError(
                    f"Malicious zip archive: entry '{fname}' attempts path traversal!"
                ) from exc

            total_uncompressed += int(info.file_size or 0)
            if total_uncompressed > max_uncompressed:
                raise PermissionError("Zip archive exceeds 500 MB uncompressed extraction limit.")

            is_symlink = ((info.external_attr >> 16) & 0o170000) == 0o120000
            if is_symlink:
                link_target = zf.read(info).decode("utf-8", errors="replace").strip()
                if (
                    not link_target
                    or "\x00" in link_target
                    or link_target.startswith(("/", "\\"))
                    or Path(link_target).is_absolute()
                    or bool(re.match(r"^[A-Za-z]:", link_target))
                ):
                    raise PermissionError(
                        f"Malicious zip archive: symlink entry '{fname}' targets outside archive boundary."
                    )
                resolved_link = (target.parent / link_target).resolve()
                try:
                    resolved_link.relative_to(symlink_boundary)
                except ValueError as exc:
                    raise PermissionError(
                        f"Malicious zip archive: symlink entry '{fname}' targets outside archive boundary."
                    ) from exc

                skipped_symlinks.append(fname)
                logger.debug("Skipping safe internal symlink '%s' -> '%s'", fname, link_target)
                continue

            entries_to_extract.append(info)

        for info in entries_to_extract:
            zf.extract(info, dest_dir)

        if preserve_exec_bits:
            for info in entries_to_extract:
                if info.is_dir():
                    continue
                unix_mode = (info.external_attr >> 16) & 0o777
                if unix_mode & 0o111:
                    target = (dest_dir / info.filename).resolve()
                    if target.is_file():
                        try:
                            os.chmod(target, unix_mode | 0o644)
                        except Exception:
                            pass

    return skipped_symlinks
