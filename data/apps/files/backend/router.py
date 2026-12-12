"""
File Manager, trash, upload/download, and document understanding router for Perfient Core.
Respects directories and read/write permissions configured in File Manager's Security & Access Policy.
"""
import asyncio
import json
import os
import shutil
import stat as stat_mod
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

import server
from core.apps.files_policy import (
    _ensure_default_data_dir,
    get_file_manager_roots,
    is_path_in_data_dir,
    is_virtual_path_writable,
    resolve_file_manager_path,
    resolve_os_child_target,
)
from core.config import HOST_ROOT, MAX_UPLOAD_BYTES

router = APIRouter(tags=["files"])


@router.get('/api/apps/files/status')
def get_files_status():
    return {"app": "files", "status": "online", "agent": "document-curator"}


IMAGE_OCR_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
_SKIP_RECENTS_DIRS = {".trash", ".perfient", "proc", "sys", "dev", "run", "snap"}


class FolderRequest(BaseModel):
    path: str = "."
    name: str = Field(min_length=1, max_length=255)


class FilePathRequest(BaseModel):
    path: str = Field(min_length=1)


class RenameRequest(BaseModel):
    path: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=255)


class BatchPathsRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=1000)


class BatchTransferRequest(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=1000)
    destination: str = "."


class UnderstandRequest(BaseModel):
    path: str = Field(min_length=1)


def _available_upload_destination(destination: Path) -> Path:
    if not destination.exists():
        return destination
    stem, suffix = destination.stem, destination.suffix
    counter = 1
    while True:
        candidate = destination.with_name(f"{stem} ({counter}){suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def _build_item_metadata(
    target: Path,
    virtual_path: str,
    *,
    writable: bool,
    display_name: str | None = None,
    include_folder_size: bool = False,
    folder_size_bytes: int | None = None,
    folder_size_computed: bool = False,
    is_data_dir: bool = False,
) -> dict:
    """Build File Manager metadata without assuming `target` lives inside DATA_DIR."""
    stat = target.stat()
    is_directory = target.is_dir()
    size_bytes = None
    item_count = None
    if is_directory:
        try:
            item_count = sum(1 for child in target.iterdir() if child.name not in {".trash", ".perfient"})
        except OSError:
            item_count = None
        if include_folder_size:
            if folder_size_computed:
                size_bytes = folder_size_bytes
            elif is_data_dir:
                size_bytes = server._get_directory_usage(server._du_path_for_data_directory(target))["size_bytes"]
    else:
        size_bytes = stat.st_size

    mime_type = None
    if not is_directory:
        import mimetypes

        mime_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"

    return {
        "name": display_name or target.name or virtual_path,
        "path": virtual_path,
        "kind": "folder" if is_directory else "file",
        "size_bytes": size_bytes,
        "item_count": item_count,
        "modified_at": stat.st_mtime,
        "mime_type": mime_type,
        "writable": writable,
    }


def _safe_schedule_index(target: Path) -> None:
    if is_path_in_data_dir(target):
        server._schedule_document_index(target)


def _safe_schedule_index_tree(target: Path) -> None:
    if is_path_in_data_dir(target):
        server._schedule_document_index_tree(target)


def _safe_remove_index_tree(rel_or_virtual: str) -> None:
    try:
        server._remove_document_index_tree(rel_or_virtual)
    except Exception:
        pass


@router.get('/api/files')
def list_storage(path: str = "."):
    resolved = resolve_file_manager_path(path, require_write=False)

    if resolved.is_virtual_root:
        items = []
        for root_entry in resolved.roots:
            if root_entry.fs_path.exists():
                try:
                    items.append(
                        _build_item_metadata(
                            root_entry.fs_path,
                            root_entry.key,
                            writable=root_entry.writable,
                            display_name=root_entry.label,
                            include_folder_size=root_entry.is_data_dir,
                            is_data_dir=root_entry.is_data_dir,
                        )
                    )
                    continue
                except OSError:
                    pass
            items.append(
                {
                    "name": root_entry.label,
                    "path": root_entry.key,
                    "kind": "folder",
                    "size_bytes": None,
                    "item_count": 0,
                    "modified_at": None,
                    "mime_type": None,
                    "writable": root_entry.writable,
                }
            )
        return {
            "path": resolved.virtual_path,
            "parent": resolved.parent,
            "writable": resolved.writable,
            "root_label": resolved.root_label,
            "breadcrumbs": resolved.breadcrumbs,
            "items": items,
        }

    directory = resolved.fs_path
    _ensure_default_data_dir(resolved.root, directory)
    if directory is None or not directory.is_dir():
        if resolved.is_root_entry and resolved.root is not None:
            if resolved.root.is_os and os.path.exists("/.dockerenv") and not os.path.exists("/host-root"):
                raise HTTPException(
                    status_code=404,
                    detail=(
                        f"Configured OS folder '{resolved.root.label}' was not found because the host filesystem "
                        "(/host-root) is not mounted in perfient-core-os. Start the stack with "
                        "'-f docker-compose.yml -f docker-compose.appliance.yml' to access host OS folders."
                    ),
                )
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Configured folder '{resolved.root.label}' ({directory}) was not found on disk. "
                    "Update File Manager's Security & Access Policy in App Hub."
                ),
            )
        raise HTTPException(status_code=404, detail="Folder not found.")

    _, write_keys, write_all_data = get_file_manager_roots()
    root_entry = resolved.root
    assert root_entry is not None

    def _safe_is_dir(entry: Path) -> bool:
        try:
            return entry.is_dir()
        except OSError:
            return False

    try:
        resolved_children = sorted(
            ((child, resolve_os_child_target(child, root_entry)) for child in directory.iterdir()),
            key=lambda pair: (not _safe_is_dir(pair[1]), pair[0].name.lower()),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=f"Permission denied opening '{resolved.virtual_path}'.") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Unable to list '{resolved.virtual_path}': {exc}") from exc

    folder_sizes: dict[str, int] = {}
    if root_entry.is_data_dir:
        visible_directories = [
            child
            for child, target in resolved_children
            if _safe_is_dir(target) and not child.is_symlink() and not child.name.startswith('.')
        ]
        folder_sizes = server._get_directory_usages(visible_directories)

    is_multi = len(resolved.roots) > 1
    rk = root_entry.key.rstrip("/") or "/"
    items = []
    for child, target_for_stat in resolved_children:
        if child.name in {".trash", ".perfient"} or (root_entry.is_data_dir and child.name.startswith('.')):
            continue
        if child.is_symlink():
            if not root_entry.is_os:
                try:
                    child.resolve().relative_to(root_entry.fs_path.resolve())
                except ValueError:
                    continue

        if resolved.virtual_path == ".":
            child_vpath = f"/{child.name}" if (root_entry.is_os and rk == "/") else child.name
        else:
            child_vpath = f"{resolved.virtual_path.rstrip('/')}/{child.name}"

        if is_multi and not resolved.virtual_path.startswith(rk):
            child_vpath = f"{rk.rstrip('/')}/{child.name}"

        # Compute child's relative path segments within root_entry for write check
        if child_vpath == "." or child_vpath == rk:
            child_rel_parts: list[str] = []
        elif root_entry.is_os and rk == "/":
            child_rel_parts = [p for p in child_vpath.lstrip("/").split("/") if p]
        elif child_vpath.startswith(f"{rk}/"):
            child_rel_parts = [p for p in child_vpath[len(rk):].strip("/").split("/") if p]
        else:
            child_rel_parts = [p for p in child_vpath.strip("/").split("/") if p]

        child_writable = is_virtual_path_writable(root_entry, child_rel_parts, write_keys, write_all_data)
        target_is_dir = _safe_is_dir(target_for_stat)

        try:
            resolved_str = str(target_for_stat.resolve()) if not root_entry.is_os else str(target_for_stat)
            items.append(
                _build_item_metadata(
                    target_for_stat,
                    child_vpath,
                    writable=child_writable,
                    display_name=child.name,
                    include_folder_size=root_entry.is_data_dir and target_is_dir,
                    folder_size_bytes=folder_sizes.get(resolved_str) if root_entry.is_data_dir else None,
                    folder_size_computed=root_entry.is_data_dir and target_is_dir,
                    is_data_dir=root_entry.is_data_dir,
                )
            )
        except PermissionError:
            try:
                lst = child.lstat()
                is_dir_entry = stat_mod.S_ISDIR(lst.st_mode)
                items.append(
                    {
                        "name": child.name,
                        "path": child_vpath,
                        "kind": "folder" if is_dir_entry else "file",
                        "size_bytes": None if is_dir_entry else lst.st_size,
                        "item_count": None,
                        "modified_at": lst.st_mtime,
                        "mime_type": None,
                        "writable": child_writable,
                    }
                )
            except OSError:
                continue
        except OSError:
            continue

    return {
        "path": resolved.virtual_path,
        "parent": resolved.parent,
        "writable": resolved.writable,
        "root_label": resolved.root_label,
        "breadcrumbs": resolved.breadcrumbs,
        "items": items,
    }


@router.get('/api/files/metadata')
def file_metadata(path: str):
    resolved = resolve_file_manager_path(path, require_write=False)
    if resolved.is_virtual_root or resolved.fs_path is None:
        return {
            "name": resolved.root_label,
            "path": ".",
            "kind": "folder",
            "writable": False,
        }
    target = resolved.fs_path
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")
    return _build_item_metadata(
        target,
        resolved.virtual_path,
        writable=resolved.writable,
        include_folder_size=bool(resolved.root and resolved.root.is_data_dir),
        is_data_dir=bool(resolved.root and resolved.root.is_data_dir),
    )


@router.post('/api/files/folder', status_code=201)
def create_folder(req: FolderRequest):
    name = req.name.strip()
    if name in {".", ".."} or "/" in name or "\\" in name or name.startswith('.'):
        raise HTTPException(status_code=400, detail="Enter a folder name, not a path.")
    parent_res = resolve_file_manager_path(req.path, require_write=True)
    parent = parent_res.fs_path
    if parent is None or not parent.is_dir():
        raise HTTPException(status_code=404, detail="Parent folder not found.")

    child_virtual = f"/{name}" if (parent_res.virtual_path == "." and parent_res.root and parent_res.root.key == "/") else (
        name if parent_res.virtual_path == "." else f"{parent_res.virtual_path.rstrip('/')}/{name}"
    )
    child_res = resolve_file_manager_path(child_virtual, require_write=True)
    folder = child_res.fs_path
    assert folder is not None
    try:
        folder.mkdir()
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="A file or folder with that name already exists.") from exc
    return _build_item_metadata(
        folder,
        child_res.virtual_path,
        writable=True,
        is_data_dir=bool(child_res.root and child_res.root.is_data_dir),
    )


@router.post('/api/files/rename')
def rename_file_or_folder(req: RenameRequest):
    name = req.name.strip()
    if name in {".", ".."} or name.startswith('.') or any(char in name for char in ("/", "\\", ":")):
        raise HTTPException(status_code=400, detail="Enter a file or folder name, not a path.")
    target_res = resolve_file_manager_path(req.path, require_write=True)
    if target_res.is_virtual_root or target_res.is_root_entry or target_res.fs_path is None:
        raise HTTPException(status_code=400, detail="A configured root directory cannot be renamed.")
    target = target_res.fs_path
    if server._is_trash_path(target):
        raise HTTPException(status_code=400, detail="Items in Trash cannot be renamed.")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")

    parent_v = target_res.parent or "."
    if parent_v == "." and target_res.root and target_res.root.key == "/":
        dest_v = f"/{name}"
    elif parent_v == ".":
        dest_v = name
    else:
        dest_v = f"{parent_v.rstrip('/')}/{name}"

    dest_res = resolve_file_manager_path(dest_v, require_write=True)
    destination = dest_res.fs_path
    assert destination is not None
    if destination == target:
        return _build_item_metadata(
            target,
            target_res.virtual_path,
            writable=True,
            is_data_dir=bool(target_res.root and target_res.root.is_data_dir),
        )
    if destination.exists():
        raise HTTPException(status_code=409, detail="A file or folder with that name already exists.")

    try:
        target.rename(destination)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not rename {target.name}: {exc}") from exc
    _safe_remove_index_tree(target_res.virtual_path)
    _safe_schedule_index_tree(destination)
    return _build_item_metadata(
        destination,
        dest_res.virtual_path,
        writable=True,
        is_data_dir=bool(dest_res.root and dest_res.root.is_data_dir),
    )


@router.post('/api/files/upload', status_code=201)
async def upload_files(
    path: str = Form("."),
    files: list[UploadFile] = File(...),
    auto_name_images: bool = Form(False),
):
    base_res = resolve_file_manager_path(path, require_write=True)
    base = base_res.fs_path
    if base is None or not base.is_dir():
        raise HTTPException(status_code=404, detail="Upload folder not found.")

    uploaded = []
    for upload in files:
        filename = (upload.filename or "").replace("\\", "/")
        relative = PurePosixPath(filename)
        if not filename or relative.is_absolute() or any(part in {".", ".."} for part in relative.parts) or ":" in relative.parts[0]:
            raise HTTPException(status_code=400, detail="Invalid upload path.")

        rel_str = "/".join(relative.parts)
        if base_res.virtual_path == "." and base_res.root and base_res.root.key == "/":
            dest_v = f"/{rel_str}"
        elif base_res.virtual_path == ".":
            dest_v = rel_str
        else:
            dest_v = f"{base_res.virtual_path.rstrip('/')}/{rel_str}"

        dest_res = resolve_file_manager_path(dest_v, require_write=True)
        destination = dest_res.fs_path
        assert destination is not None
        destination.parent.mkdir(parents=True, exist_ok=True)
        original_name = destination.name
        destination = _available_upload_destination(destination)
        # Keep virtual path aligned with final deduplicated filename
        if destination.name != dest_res.fs_path.name:
            dest_v_parent = dest_v.rsplit("/", 1)[0] if "/" in dest_v else ""
            final_v = f"{dest_v_parent}/{destination.name}" if dest_v_parent else destination.name
            if dest_v.startswith("/") and not final_v.startswith("/"):
                final_v = f"/{final_v}"
        else:
            final_v = dest_res.virtual_path

        written = 0
        try:
            with destination.open("xb") as output:
                while chunk := await upload.read(1024 * 1024):
                    written += len(chunk)
                    if written > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail=f"{destination.name} exceeds the 1 GB upload limit.")
                    output.write(chunk)
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        finally:
            await upload.close()
        image_description = None
        if auto_name_images and destination.suffix.lower() in IMAGE_OCR_EXTENSIONS:
            try:
                image_description = await asyncio.to_thread(server._describe_image, destination)
                if image_description:
                    suggested = destination.with_name(server._photo_filename_from_description(image_description, original_name))
                    if suggested != destination:
                        suggested = _available_upload_destination(suggested)
                        destination.rename(suggested)
                        destination = suggested
            except Exception:
                image_description = None
        item = _build_item_metadata(
            destination,
            final_v,
            writable=True,
            is_data_dir=bool(dest_res.root and dest_res.root.is_data_dir),
        )
        item["original_name"] = original_name
        _safe_schedule_index(destination)
        item.update({"indexed": False, "index_status": "indexing", "stored_at": item["path"]})
        uploaded.append(item)
    return {"uploaded": uploaded}


@router.get('/api/files/index-status')
def file_index_status(path: str):
    resolved = resolve_file_manager_path(path, require_write=False)
    target = resolved.fs_path
    if target is None or not is_path_in_data_dir(target):
        return {"path": resolved.virtual_path, "status": "not_indexed", "extractor": None, "error": None}
    rel = server._rel(target)
    with server._connect_doc_db() as connection:
        row = connection.execute(
            "SELECT status, extractor, error, updated_at FROM document_index_status WHERE path = ?", (rel,)
        ).fetchone()
    if row:
        return {"path": rel, **dict(row)}
    return {"path": rel, "status": "not_indexed", "extractor": None, "error": None}


@router.post('/api/documents/understand')
def understand_route(req: UnderstandRequest):
    """Index a file and return the content available to the agent."""
    resolved = resolve_file_manager_path(req.path, require_write=False)
    target = resolved.fs_path
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    try:
        result = server._index_uploaded_file(target)
        text = result.get("text", "")
        if result.get("extractor") == "qwen-vl-image":
            summary = text.partition("Image description:\n")[2].strip()
        elif result.get("extractor") == "metadata":
            summary = "Only file metadata was available; the document content was not extracted."
        else:
            try:
                summary = server.llm_complete(
                    "Summarize the useful facts in this indexed file in 2-4 short lines. Be accurate and avoid guessing.",
                    [{"role": "user", "content": text[:8000]}], max_tokens=300, temperature=0.2,
                ).strip()
            except Exception:
                summary = text[:1000]
        return {
            "path": resolved.virtual_path,
            "indexed": True,
            "extractor": result["extractor"],
            "chars": result["chars"],
            "summary": summary,
            "warning": result.get("warning"),
            "stored_at": resolved.virtual_path,
        }
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/api/files/download')
def download_file_or_folder(path: str):
    resolved = resolve_file_manager_path(path, require_write=False)
    target = resolved.fs_path
    if target is None or not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")
    if target.is_file():
        return FileResponse(target, filename=target.name)

    temporary = tempfile.NamedTemporaryFile(prefix="perfient-download-", suffix=".zip", delete=False)
    temporary_path = temporary.name
    temporary.close()
    try:
        with zipfile.ZipFile(temporary_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for root, directories, files in os.walk(target):
                directories[:] = [name for name in directories if name not in {".trash", ".perfient"}]
                relative_root = Path(root).relative_to(target.parent)
                if not files and not directories:
                    archive.writestr(f"{relative_root.as_posix()}/", "")
                for name in files:
                    source = Path(root) / name
                    if source.is_symlink() or name in {".trash", ".perfient"}:
                        continue
                    archive.write(source, (relative_root / name).as_posix())
        return FileResponse(
            temporary_path,
            media_type="application/zip",
            filename=f"{target.name or 'Storage'}.zip",
            background=BackgroundTask(os.unlink, temporary_path),
        )
    except Exception:
        os.unlink(temporary_path)
        raise


@router.get('/api/files/stream')
def stream_file_query(path: str):
    """Stream any granted file safely via query parameter (avoids `%2F` issues for OS paths)."""
    resolved = resolve_file_manager_path(path, require_write=False)
    safe_path = resolved.fs_path
    if safe_path is None or not safe_path.exists() or not safe_path.is_file():
        raise HTTPException(status_code=404, detail='File not found.')
    return FileResponse(safe_path)


def _move_to_trash(target: Path, virtual_path: str) -> dict:
    """Soft-delete a file or folder into the trash area. Returns the trash entry."""
    trash_id = server._trash_id_for(virtual_path)
    payload = server._trash_payload_path(trash_id)
    meta_path = server._trash_meta_path(trash_id)
    if payload.exists():
        if payload.is_dir():
            shutil.rmtree(payload, ignore_errors=True)
        else:
            payload.unlink(missing_ok=True)
    size = None
    if target.is_file():
        size = target.stat().st_size
    shutil.move(str(target), str(payload))
    _safe_remove_index_tree(virtual_path)
    server._invalidate_photos_index()
    entry = {
        "id": trash_id,
        "name": target.name,
        "original_path": virtual_path,
        "kind": "folder" if payload.is_dir() else "file",
        "deleted_at": time.time(),
        "size_bytes": size,
    }
    meta_path.write_text(json.dumps(entry), encoding="utf-8")
    return entry


@router.delete('/api/files')
def delete_file_or_folder(req: FilePathRequest):
    resolved = resolve_file_manager_path(req.path, require_write=True)
    if resolved.is_virtual_root or resolved.is_root_entry or resolved.fs_path is None:
        raise HTTPException(status_code=400, detail="A configured root directory cannot be deleted.")
    target = resolved.fs_path
    if server._is_trash_path(target):
        raise HTTPException(status_code=400, detail="Item is already in the trash. Empty the trash to remove it permanently.")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")
    entry = _move_to_trash(target, resolved.virtual_path)
    return {"deleted": req.path, "trash": entry}


@router.get('/api/files/space')
def storage_space():
    """Filesystem capacity, root-reserved blocks, and archive data size."""
    root_disk = server._get_disk_usage(HOST_ROOT)
    archive_path = server._host_archive_path()
    archive_disk = server._get_disk_usage(archive_path)
    user_data = server._get_directory_usage(archive_path)
    return {
        "os": root_disk,
        "archive": archive_disk,
        "user_data": user_data,
        "breakdown": server._storage_breakdown(root_disk, archive_disk, user_data, HOST_ROOT, archive_path),
    }


@router.get('/api/recents')
def list_recents(limit: int = 40):
    """Most recently modified files across configured File Manager directories (folders excluded)."""
    roots, write_keys, write_all_data = get_file_manager_roots()
    trash_root = server._trash_root().resolve()
    collected = []
    scanned = 0
    max_scan = 5000
    is_multi = len(roots) > 1

    for root_entry in roots:
        base = root_entry.fs_path
        if not base.is_dir():
            continue
        rk = root_entry.key.rstrip("/") or "/"
        for walk_root, directories, files in os.walk(base):
            root_path = Path(walk_root)
            directories[:] = [
                d for d in directories
                if d not in _SKIP_RECENTS_DIRS and not (root_entry.is_data_dir and d.startswith('.'))
            ]
            try:
                if root_path.resolve().is_relative_to(trash_root):
                    directories[:] = []
                    continue
            except OSError:
                continue

            for name in files:
                if root_entry.is_data_dir and name.startswith('.'):
                    continue
                scanned += 1
                if scanned > max_scan:
                    break
                source = root_path / name
                try:
                    rel = source.relative_to(base).as_posix()
                except ValueError:
                    continue
                if root_entry.is_os and rk == "/":
                    vpath = f"/{rel}"
                    rel_parts = [p for p in rel.split("/") if p]
                elif is_multi:
                    vpath = f"{rk}/{rel}"
                    rel_parts = [p for p in rel.split("/") if p]
                else:
                    vpath = rel
                    rel_parts = [p for p in rel.split("/") if p]
                writable = is_virtual_path_writable(root_entry, rel_parts, write_keys, write_all_data)
                try:
                    collected.append(
                        _build_item_metadata(
                            source,
                            vpath,
                            writable=writable,
                            is_data_dir=root_entry.is_data_dir,
                        )
                    )
                except OSError:
                    continue
            if scanned > max_scan:
                break
        if scanned > max_scan:
            break

    collected.sort(key=lambda item: item.get("modified_at") or 0, reverse=True)
    return {"items": collected[:max(1, min(limit, 200))]}


@router.get('/api/trash')
def list_trash():
    return {"items": server._list_trash_entries()}


@router.post('/api/trash/restore')
def restore_trash(req: BatchPathsRequest):
    restored, errors = [], []
    for trash_id in req.paths:
        meta_path = server._trash_meta_path(trash_id)
        payload = server._trash_payload_path(trash_id)
        if not meta_path.exists() or not payload.exists():
            errors.append({"id": trash_id, "error": "Not found in trash."})
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            original = meta.get("original_path", meta.get("name", ""))
            dest_res = resolve_file_manager_path(original, require_write=True)
            destination = dest_res.fs_path
            if destination is None or server._is_trash_path(destination):
                raise ValueError("Invalid restore target.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                raise ValueError(f"A file already exists at {original}.")
            shutil.move(str(payload), str(destination))
            server._invalidate_photos_index()
            _safe_schedule_index_tree(destination)
            meta_path.unlink(missing_ok=True)
            restored.append({"id": trash_id, "restored": original})
        except HTTPException as exc:
            errors.append({"id": trash_id, "error": str(exc.detail)})
        except (ValueError, OSError) as exc:
            errors.append({"id": trash_id, "error": str(exc)})
    return {"restored": restored, "errors": errors}


@router.post('/api/trash/empty')
def empty_trash(req: BatchPathsRequest):
    """Permanently delete the given trash ids, or everything when paths is empty."""
    targets = req.paths or [entry["id"] for entry in server._list_trash_entries()]
    deleted, errors = [], []
    for trash_id in targets:
        meta_path = server._trash_meta_path(trash_id)
        payload = server._trash_payload_path(trash_id)
        try:
            if payload.exists():
                if payload.is_dir():
                    shutil.rmtree(payload, ignore_errors=True)
                else:
                    payload.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            deleted.append(trash_id)
        except OSError as exc:
            errors.append({"id": trash_id, "error": str(exc)})
    return {"deleted": deleted, "errors": errors}


@router.post('/api/files/batch-download')
def batch_download(req: BatchPathsRequest):
    """Zip several files/folders into a single download."""
    targets: list[Path] = []
    for rel in req.paths:
        try:
            resolved = resolve_file_manager_path(rel, require_write=False)
        except HTTPException:
            continue
        if resolved.fs_path is not None and resolved.fs_path.exists():
            targets.append(resolved.fs_path)
    if not targets:
        raise HTTPException(status_code=404, detail="No valid paths to download.")
    temporary = tempfile.NamedTemporaryFile(prefix="perfient-batch-", suffix=".zip", delete=False)
    temporary_path = temporary.name
    temporary.close()
    try:
        with zipfile.ZipFile(temporary_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for target in targets:
                if target.is_file():
                    archive.write(target, target.name)
                    continue
                for root, directories, files in os.walk(target):
                    directories[:] = [d for d in directories if d not in {".trash", ".perfient"}]
                    relative_root = Path(root).relative_to(target.parent)
                    if not files and not directories:
                        archive.writestr(f"{relative_root.as_posix()}/", "")
                    for name in files:
                        source = Path(root) / name
                        if source.is_symlink() or name in {".trash", ".perfient"}:
                            continue
                        archive.write(source, (relative_root / name).as_posix())
        return FileResponse(
            temporary_path,
            media_type="application/zip",
            filename="perfient-download.zip",
            background=BackgroundTask(os.unlink, temporary_path),
        )
    except Exception:
        os.unlink(temporary_path)
        raise


def _batch_transfer(req: BatchTransferRequest, move: bool) -> dict:
    dest_res = resolve_file_manager_path(req.destination, require_write=True)
    destination_root = dest_res.fs_path
    if destination_root is None or not destination_root.is_dir():
        raise HTTPException(status_code=404, detail="Destination folder not found.")
    if server._is_trash_path(destination_root):
        raise HTTPException(status_code=400, detail="The trash cannot be a destination.")

    done, errors = [], []
    for rel in req.paths:
        try:
            src_res = resolve_file_manager_path(rel, require_write=move)
            if src_res.is_virtual_root or src_res.fs_path is None:
                raise ValueError("Cannot transfer the root folder list.")
            if move and src_res.is_root_entry:
                raise ValueError("Cannot move a configured root directory.")
            source = src_res.fs_path
            if not source.exists():
                raise ValueError("Path not found.")
            if server._is_trash_path(source):
                raise ValueError("Item is in the trash; restore it first.")
            destination = destination_root / source.name
            if dest_res.virtual_path == "." and dest_res.root and dest_res.root.key == "/":
                dest_v = f"/{source.name}"
            elif dest_res.virtual_path == ".":
                dest_v = source.name
            else:
                dest_v = f"{dest_res.virtual_path.rstrip('/')}/{source.name}"

            if move:
                if source.is_dir() and (destination_root == source or source in destination_root.parents):
                    raise ValueError("Cannot move a folder into itself.")
                shutil.move(str(source), str(destination))
                _safe_remove_index_tree(src_res.virtual_path)
                _safe_schedule_index_tree(destination)
                done.append({"from": rel, "to": dest_v})
            else:
                if destination.exists():
                    raise ValueError(f"A file already exists at {dest_v}.")
                if source.is_dir():
                    if source in destination_root.parents or destination_root == source:
                        raise ValueError("Cannot copy a folder into itself.")
                    shutil.copytree(str(source), str(destination))
                else:
                    shutil.copy2(str(source), str(destination))
                _safe_schedule_index_tree(destination)
                done.append({"from": rel, "to": dest_v})
        except HTTPException as exc:
            errors.append({"path": rel, "error": str(exc.detail)})
        except (ValueError, OSError) as exc:
            errors.append({"path": rel, "error": str(exc)})
    return {"done": done, "errors": errors}


@router.post('/api/files/batch-copy')
def batch_copy(req: BatchTransferRequest):
    return _batch_transfer(req, move=False)


@router.post('/api/files/batch-move')
def batch_move(req: BatchTransferRequest):
    return _batch_transfer(req, move=True)


@router.get('/api/stream/{filename:path}')
def stream_file(filename: str):
    resolved = resolve_file_manager_path(filename, require_write=False)
    safe_path = resolved.fs_path
    if safe_path is None or not safe_path.exists() or not safe_path.is_file():
        raise HTTPException(status_code=404, detail='File not found.')
    return FileResponse(safe_path)
