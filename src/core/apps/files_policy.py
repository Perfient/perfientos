"""
Policy-driven directory resolution and access enforcement for the native File Manager (`files`) app.

Reads Storage Read-Only and Read-Write grants from `files`' Security & Access Policy
(`permissions.storage.read` / `permissions.storage.write`) and translates File Manager
virtual paths into confined host OS / DATA_DIR paths with per-path write checks.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
from typing import Iterable

from fastapi import HTTPException

from core.apps.storage_api import (
    ALL_SHARED_GRANT,
    _resolve_os_confined_path,
    normalize_shared_folder_grant,
    parse_os_folder_grant,
    resolve_os_root,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FileManagerRoot:
    """Represents one configured root directory in File Manager Security & Access Policy."""

    key: str
    label: str
    fs_path: Path
    writable: bool
    is_os: bool
    is_data_dir: bool
    os_root: Path | None = None


@dataclass(frozen=True)
class ResolvedFileManagerPath:
    """Resolved filesystem location and policy metadata for a File Manager request."""

    fs_path: Path | None
    virtual_path: str
    parent: str | None
    writable: bool
    is_virtual_root: bool
    is_root_entry: bool
    root_label: str
    root: FileManagerRoot | None
    breadcrumbs: list[dict[str, str]]
    roots: list[FileManagerRoot]


def _get_data_dir_resolved() -> Path:
    import server

    return Path(getattr(server, "DATA_DIR", "/data")).resolve()


def _collapse_nested_os_roots(roots: list[FileManagerRoot]) -> list[FileManagerRoot]:
    """Keep ancestor OS roots (e.g. '/') instead of duplicating child OS mounts in the root list."""
    os_keys = {r.key for r in roots if r.is_os}
    collapsed: list[FileManagerRoot] = []
    for root in roots:
        if root.is_os and root.key != "/":
            if "/" in os_keys or any(
                anc != root.key and root.key.startswith(f"{anc}/") for anc in os_keys
            ):
                continue
        collapsed.append(root)
    return collapsed


def get_file_manager_roots() -> tuple[list[FileManagerRoot], set[str], bool]:
    """Return `(visible_roots, writable_grant_keys, write_all_data)` from `files` policy.

    Falls back to `[DATA_DIR writable]` only when the `files` package itself is not
    registered in `app_manager`. If registered with empty read/write grants, returns
    `([], set(), False)` so File Manager shows zero folders until permissions are added.
    """
    import core.apps.manager as mgr_mod

    data_root = _get_data_dir_resolved()
    app_mgr = getattr(mgr_mod, "app_manager", None)
    app_pkg = app_mgr.get_app("files") if app_mgr is not None else None

    if app_pkg is None:
        default_root = FileManagerRoot(
            key="/data",
            label="Storage",
            fs_path=data_root,
            writable=True,
            is_os=False,
            is_data_dir=True,
        )
        return ([default_root], {"/data"}, True)

    perms = app_pkg.permissions
    os_root_base = resolve_os_root()
    ordered: dict[str, FileManagerRoot] = {}
    write_keys: set[str] = set()
    write_all_data = False

    for writable, raw_entries in (
        (False, getattr(perms.storage, "read", None) or []),
        (True, getattr(perms.storage, "write", None) or []),
    ):
        for raw_entry in raw_entries:
            cleaned = str(raw_entry or "").strip().replace("\\", "/")
            if not cleaned or cleaned == "/app-data" or cleaned.startswith("/app-data/") or cleaned == "app-data" or cleaned.startswith("app-data/"):
                continue

            # Explicit `/data`, bare `data`, or shared-root entries (`shared`, `/shared`, `*`, `/*`) map to DATA_DIR
            lhs_data = (
                cleaned.split(":", 1)[0].strip()
                if ":" in cleaned and not re.match(r"^[A-Za-z]:(?:/|$)", cleaned)
                else cleaned
            )
            norm_data = lhs_data.rstrip("/") or "/"
            if norm_data in {"/data", "data", "/shared", "shared", "*", "/*", "/shared/*", "shared/*"}:
                key = "/data"
                if writable:
                    write_keys.add(key)
                    write_all_data = True
                prev = ordered.get(key)
                ordered[key] = FileManagerRoot(
                    key=key,
                    label="Storage",
                    fs_path=data_root,
                    writable=writable or (prev.writable if prev else False),
                    is_os=False,
                    is_data_dir=True,
                )
                continue

            if lhs_data.startswith("/data/") or lhs_data.startswith("data/"):
                prefix_len = len("/data/") if lhs_data.startswith("/data/") else len("data/")
                sub = lhs_data[prefix_len:].strip("/")
                if not sub or ".." in PurePosixPath(sub).parts:
                    continue
                target_fs = (data_root / sub).resolve()
                try:
                    target_fs.relative_to(data_root)
                except ValueError:
                    continue
                key = f"/shared/{sub}"
                if writable:
                    write_keys.add(key)
                prev = ordered.get(key)
                ordered[key] = FileManagerRoot(
                    key=key,
                    label=sub,
                    fs_path=target_fs,
                    writable=writable or (prev.writable if prev else False),
                    is_os=False,
                    is_data_dir=True,
                )
                continue

            # Absolute OS folder grant (including '/')
            if cleaned.startswith("/"):
                if not (cleaned.startswith("/shared/")):
                    os_src, _target = parse_os_folder_grant(cleaned)
                    if os_src:
                        if writable:
                            write_keys.add(os_src)
                        try:
                            fs_target = (
                                os_root_base
                                if os_src == "/"
                                else _resolve_os_confined_path(
                                    os_root_base, os_src, confine_root=os_root_base
                                )
                            )
                        except HTTPException:
                            continue
                        prev = ordered.get(os_src)
                        ordered[os_src] = FileManagerRoot(
                            key=os_src,
                            label=os_src,
                            fs_path=fs_target,
                            writable=writable or (prev.writable if prev else False),
                            is_os=True,
                            is_data_dir=False,
                            os_root=os_root_base,
                        )
                    continue

            # Relative / `/shared/<subpath>` shared folder grant inside DATA_DIR
            shared_grant = normalize_shared_folder_grant(cleaned)
            if not shared_grant:
                continue
            if shared_grant == ALL_SHARED_GRANT:
                key = "/data"
                if writable:
                    write_keys.add(key)
                    write_all_data = True
                prev = ordered.get(key)
                ordered[key] = FileManagerRoot(
                    key=key,
                    label="Storage",
                    fs_path=data_root,
                    writable=writable or (prev.writable if prev else False),
                    is_os=False,
                    is_data_dir=True,
                )
                continue

            target_fs = (data_root / shared_grant).resolve()
            try:
                target_fs.relative_to(data_root)
            except ValueError:
                continue
            key = f"/shared/{shared_grant}"
            if writable:
                write_keys.add(key)
            prev = ordered.get(key)
            ordered[key] = FileManagerRoot(
                key=key,
                label=shared_grant,
                fs_path=target_fs,
                writable=writable or (prev.writable if prev else False),
                is_os=False,
                is_data_dir=True,
            )

    visible_roots = _collapse_nested_os_roots(list(ordered.values()))
    return (visible_roots, write_keys, write_all_data)


def _norm_pos(raw: str) -> str:
    cleaned = str(raw or "").strip().replace("\\", "/")
    if "\x00" in cleaned:
        raise HTTPException(status_code=403, detail="Malformed path is forbidden.")
    parts = [p for p in PurePosixPath(cleaned).parts if p not in {"", ".", "/"}]
    if any(p == ".." for p in parts):
        raise HTTPException(status_code=403, detail="Path traversal ('..') is forbidden.")
    return "/".join(parts)


def is_virtual_path_writable(
    root: FileManagerRoot,
    rel_parts: Iterable[str],
    write_keys: set[str],
    write_all_data: bool,
) -> bool:
    """Evaluate whether a target within `root` is covered by a writable policy grant."""
    if root.writable:
        return True
    if not root.is_os:
        return write_all_data or root.key in write_keys

    rel_list = [p for p in rel_parts if p]
    if root.key == "/":
        full_os = "/" + "/".join(rel_list)
    else:
        full_os = root.key if not rel_list else f"{root.key}/{'/'.join(rel_list)}"
    return (
        "/" in write_keys
        or any(full_os == gk or full_os.startswith(f"{gk}/") for gk in write_keys if gk.startswith("/") and gk != "/data" and not gk.startswith("/shared/"))
    )


def _resolve_within_root(root: FileManagerRoot, rel_parts: list[str]) -> Path:
    if root.is_os and root.os_root is not None:
        if root.key == "/":
            full_os = "/" + "/".join(rel_parts)
        else:
            full_os = root.key if not rel_parts else f"{root.key}/{'/'.join(rel_parts)}"
        return _resolve_os_confined_path(root.os_root, full_os, confine_root=root.fs_path)

    root_res = root.fs_path.resolve()
    candidate = root_res.joinpath(*rel_parts) if rel_parts else root_res
    probe = root_res
    for part in rel_parts:
        probe = probe / part
        if probe.is_symlink():
            try:
                probe.resolve().relative_to(root_res)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail="Path is outside the allowed File Manager directory.") from exc
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root_res)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Path is outside the allowed File Manager directory.") from exc
    return resolved


def resolve_file_manager_path(
    raw_path: str = ".",
    *,
    require_write: bool = False,
) -> ResolvedFileManagerPath:
    """Resolve a File Manager path against `files` Security & Access Policy roots."""
    roots, write_keys, write_all_data = get_file_manager_roots()
    raw_str = str(raw_path or ".").strip().replace("\\", "/")
    is_abs = raw_str.startswith("/")
    stripped = _norm_pos(raw_str)

    if not roots:
        if not raw_str or raw_str in {".", "/"} and not require_write:
            return ResolvedFileManagerPath(
                fs_path=None,
                virtual_path=".",
                parent=None,
                writable=False,
                is_virtual_root=True,
                is_root_entry=True,
                root_label="No Folders Granted",
                root=None,
                breadcrumbs=[{"label": "No Folders Granted", "path": "."}],
                roots=[],
            )
        raise HTTPException(
            status_code=403,
            detail="No directories granted in File Manager Security & Access Policy.",
        )

    # Multi-root mode: `.` / `/` lists all configured roots
    if len(roots) > 1:
        if raw_str in {"", ".", "/"}:
            if require_write:
                raise HTTPException(
                    status_code=403,
                    detail="Select one of the granted folders before creating or uploading files.",
                )
            return ResolvedFileManagerPath(
                fs_path=None,
                virtual_path=".",
                parent=None,
                writable=False,
                is_virtual_root=True,
                is_root_entry=True,
                root_label="Allowed Folders",
                root=None,
                breadcrumbs=[{"label": "Allowed Folders", "path": "."}],
                roots=roots,
            )

        abs_candidate = f"/{stripped}"
        matched_root: FileManagerRoot | None = None
        rel_parts: list[str] = []

        # Match longest root key (handles `/home/alice/...`, `/shared/docs/...`, `/data/...`, and stripped `home/alice/...`)
        for r in sorted(roots, key=lambda item: len(item.key), reverse=True):
            rk = r.key.rstrip("/") or "/"
            rk_no_slash = rk.lstrip("/")
            if rk == "/" and is_abs:
                matched_root = r
                rel_parts = [p for p in stripped.split("/") if p]
                break
            if abs_candidate == rk or abs_candidate.startswith(f"{rk}/"):
                matched_root = r
                rem = abs_candidate[len(rk):].strip("/")
                rel_parts = [p for p in rem.split("/") if p]
                break
            if not is_abs and rk_no_slash and (stripped == rk_no_slash or stripped.startswith(f"{rk_no_slash}/")):
                matched_root = r
                rem = stripped[len(rk_no_slash):].strip("/")
                rel_parts = [p for p in rem.split("/") if p]
                break

        if matched_root is None:
            raise HTTPException(
                status_code=403,
                detail=f"Path '{raw_str}' is outside the directories allowed in File Manager Security & Access Policy.",
            )

        fs_target = _resolve_within_root(matched_root, rel_parts)
        writable = is_virtual_path_writable(matched_root, rel_parts, write_keys, write_all_data)
        if require_write and not writable:
            raise HTTPException(
                status_code=403,
                detail=f"Directory '{matched_root.label}' is read-only under File Manager Security & Access Policy.",
            )

        rk = matched_root.key.rstrip("/") or "/"
        if not rel_parts:
            v_path = rk
            parent = "."
        elif rk == "/":
            v_path = "/" + "/".join(rel_parts)
            parent = "." if len(rel_parts) == 1 else "/" + "/".join(rel_parts[:-1])
        else:
            v_path = f"{rk}/{'/'.join(rel_parts)}"
            parent = rk if len(rel_parts) == 1 else f"{rk}/{'/'.join(rel_parts[:-1])}"

        crumbs = [
            {"label": "Allowed Folders", "path": "."},
            {"label": matched_root.label, "path": rk},
        ]
        acc = rk if rk != "/" else ""
        for part in rel_parts:
            acc = f"{acc}/{part}"
            crumbs.append({"label": part, "path": acc})

        return ResolvedFileManagerPath(
            fs_path=fs_target,
            virtual_path=v_path,
            parent=parent,
            writable=writable,
            is_virtual_root=False,
            is_root_entry=len(rel_parts) == 0,
            root_label=matched_root.label,
            root=matched_root,
            breadcrumbs=crumbs,
            roots=roots,
        )

    # Single-root mode
    root = roots[0]
    rk = root.key.rstrip("/") or "/"
    rel_parts = []
    if raw_str not in {"", ".", "/"}:
        if is_abs:
            abs_candidate = f"/{stripped}"
            if rk == "/":
                rel_parts = [p for p in stripped.split("/") if p]
            elif abs_candidate == rk or abs_candidate.startswith(f"{rk}/"):
                rem = abs_candidate[len(rk):].strip("/")
                rel_parts = [p for p in rem.split("/") if p]
            else:
                raise HTTPException(
                    status_code=403,
                    detail=f"Path '{raw_str}' is outside the directories allowed in File Manager Security & Access Policy.",
                )
        else:
            rk_no_slash = rk.lstrip("/")
            if rk != "/" and rk_no_slash and (stripped == rk_no_slash or stripped.startswith(f"{rk_no_slash}/")):
                rem = stripped[len(rk_no_slash):].strip("/")
                rel_parts = [p for p in rem.split("/") if p]
            else:
                rel_parts = [p for p in stripped.split("/") if p]

    fs_target = _resolve_within_root(root, rel_parts)
    writable = is_virtual_path_writable(root, rel_parts, write_keys, write_all_data)
    if require_write and not writable:
        raise HTTPException(
            status_code=403,
            detail=f"Directory '{root.label}' is read-only under File Manager Security & Access Policy.",
        )

    if not rel_parts:
        v_path = "."
        parent = None
    elif root.is_os and rk == "/":
        v_path = "/" + "/".join(rel_parts)
        parent = "." if len(rel_parts) == 1 else "/" + "/".join(rel_parts[:-1])
    else:
        v_path = "/".join(rel_parts)
        parent = "." if len(rel_parts) == 1 else "/".join(rel_parts[:-1])

    crumbs = [{"label": root.label, "path": "."}]
    acc = "" if (root.is_os and rk == "/") else None
    for part in rel_parts:
        if acc is not None:
            acc = f"{acc}/{part}"
            crumb_path = acc
        else:
            crumb_path = part if not crumbs[1:] else f"{crumbs[-1]['path']}/{part}"
        crumbs.append({"label": part, "path": crumb_path})

    return ResolvedFileManagerPath(
        fs_path=fs_target,
        virtual_path=v_path,
        parent=parent,
        writable=writable,
        is_virtual_root=False,
        is_root_entry=len(rel_parts) == 0,
        root_label=root.label,
        root=root,
        breadcrumbs=crumbs,
        roots=roots,
    )


def _ensure_default_data_dir(root: FileManagerRoot | None, fs_path: Path | None) -> None:
    """Create the default `/data` storage root directory on demand when absent."""
    if root is not None and root.is_data_dir and root.key == "/data" and fs_path is not None and not fs_path.is_dir():
        try:
            fs_path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


def resolve_browse_path(raw_path: str = ".") -> tuple[str, int]:
    """Validate an initial `/browse` path against `files` policy and return `(initial_path, http_status)`."""
    raw_clean = str(raw_path or ".").strip().replace("\\", "/")
    is_root_request = raw_clean in {"", ".", "/"}
    try:
        resolved = resolve_file_manager_path(raw_path, require_write=False)
    except HTTPException as exc:
        return (".", exc.status_code)
    if not resolved.is_virtual_root and resolved.fs_path is not None:
        _ensure_default_data_dir(resolved.root, resolved.fs_path)
        if not resolved.fs_path.is_dir():
            logger.warning(
                "File Manager browse path %r resolved to missing directory %s (roots=%s)",
                raw_clean,
                resolved.fs_path,
                [r.key for r in resolved.roots],
            )
            if is_root_request:
                return (resolved.virtual_path, 200)
            return (".", 404)
    return (resolved.virtual_path, 200)


def resolve_os_child_target(child: Path, root: FileManagerRoot) -> Path:
    """Resolve a child entry inside an OS root, remapping absolute symlinks under `/host-root`."""
    if not (root.is_os and root.os_root is not None):
        return child
    try:
        if not child.is_symlink():
            return child
        os_root_res = root.os_root.resolve()
        if os_root_res == Path(os_root_res.anchor):
            return child
        raw_link = os.readlink(child).replace("\\", "/")
        if not raw_link.startswith("/"):
            return child
        return _resolve_os_confined_path(
            os_root_res,
            posixpath.normpath(raw_link),
            confine_root=root.fs_path,
        )
    except Exception:
        return child


def is_path_in_data_dir(fs_path: Path) -> bool:
    """Return True iff `fs_path` resides under the configured DATA_DIR."""
    try:
        fs_path.resolve().relative_to(_get_data_dir_resolved())
        return True
    except ValueError:
        return False
