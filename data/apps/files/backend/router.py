"""
File Manager, trash, upload/download, and document understanding router for Perfient Core.
"""
import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

import server
from core.config import DATA_DIR, HOST_ROOT, MAX_UPLOAD_BYTES

router = APIRouter(tags=["files"])


@router.get('/api/apps/files/status')
def get_files_status():
    return {"app": "files", "status": "online", "agent": "document-curator"}

IMAGE_OCR_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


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


@router.get('/api/files')
def list_storage(path: str = "."):
    try:
        directory = server._safe_data_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="Folder not found.")
    items = []
    children = sorted(directory.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
    visible_directories = [child for child in children if child.is_dir() and not child.is_symlink() and not child.name.startswith('.')]
    folder_sizes = server._get_directory_usages(visible_directories)
    for child in children:
        if child.name.startswith('.'):
            continue
        try:
            resolved = str(child.resolve())
            items.append(server._file_metadata(
                child,
                include_folder_size=child.is_dir(),
                folder_size_bytes=folder_sizes.get(resolved),
                folder_size_computed=child.is_dir(),
            ))
        except OSError:
            continue
    return {"path": server._rel(directory), "items": items}


@router.get('/api/files/metadata')
def file_metadata(path: str):
    try:
        target = server._safe_data_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")
    return server._file_metadata(target, include_folder_size=True)


@router.post('/api/files/folder', status_code=201)
def create_folder(req: FolderRequest):
    name = req.name.strip()
    if name in {".", ".."} or "/" in name or "\\" in name or name.startswith('.'):
        raise HTTPException(status_code=400, detail="Enter a folder name, not a path.")
    try:
        parent = server._safe_data_path(req.path)
        folder = server._safe_data_path(str(parent / name))
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not parent.is_dir():
        raise HTTPException(status_code=404, detail="Parent folder not found.")
    try:
        folder.mkdir()
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="A file or folder with that name already exists.") from exc
    return server._file_metadata(folder)


@router.post('/api/files/rename')
def rename_file_or_folder(req: RenameRequest):
    name = req.name.strip()
    if name in {".", ".."} or name.startswith('.') or any(char in name for char in ("/", "\\", ":")):
        raise HTTPException(status_code=400, detail="Enter a file or folder name, not a path.")
    try:
        target = server._safe_data_path(req.path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if target == Path(DATA_DIR).resolve():
        raise HTTPException(status_code=400, detail="The storage root cannot be renamed.")
    if server._is_trash_path(target):
        raise HTTPException(status_code=400, detail="Items in Trash cannot be renamed.")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")
    destination = target.parent / name
    try:
        destination = server._safe_data_path(str(destination))
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if destination == target:
        return server._file_metadata(target)
    if destination.exists():
        raise HTTPException(status_code=409, detail="A file or folder with that name already exists.")

    old_path = server._rel(target)
    try:
        target.rename(destination)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not rename {target.name}: {exc}") from exc
    server._remove_document_index_tree(old_path)
    server._schedule_document_index_tree(destination)
    return server._file_metadata(destination)


@router.post('/api/files/upload', status_code=201)
async def upload_files(
    path: str = Form("."),
    files: list[UploadFile] = File(...),
    auto_name_images: bool = Form(False),
):
    try:
        base = server._safe_data_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not base.is_dir():
        raise HTTPException(status_code=404, detail="Upload folder not found.")

    uploaded = []
    for upload in files:
        filename = (upload.filename or "").replace("\\", "/")
        relative = PurePosixPath(filename)
        if not filename or relative.is_absolute() or any(part in {".", ".."} for part in relative.parts) or ":" in relative.parts[0]:
            raise HTTPException(status_code=400, detail="Invalid upload path.")
        try:
            destination = server._safe_data_path(str(base / Path(*relative.parts)))
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        destination.parent.mkdir(parents=True, exist_ok=True)
        original_name = destination.name
        destination = _available_upload_destination(destination)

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
        item = server._file_metadata(destination)
        item["original_name"] = original_name
        server._schedule_document_index(destination, image_description=image_description)
        item.update({"indexed": False, "index_status": "indexing", "stored_at": item["path"]})
        uploaded.append(item)
    return {"uploaded": uploaded}


@router.get('/api/files/index-status')
def file_index_status(path: str):
    try:
        target = server._safe_data_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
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
    try:
        target = server._safe_data_path(req.path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not target.is_file():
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
        return {"path": server._rel(target), "indexed": True, "extractor": result["extractor"],
                "chars": result["chars"], "summary": summary, "warning": result.get("warning"),
                "stored_at": server._rel(target)}
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/api/files/download')
def download_file_or_folder(path: str):
    try:
        target = server._safe_data_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")
    if target.is_file():
        return FileResponse(target, filename=target.name)

    temporary = tempfile.NamedTemporaryFile(prefix="perfient-download-", suffix=".zip", delete=False)
    temporary_path = temporary.name
    temporary.close()
    try:
        with zipfile.ZipFile(temporary_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for root, directories, files in os.walk(target):
                directories[:] = [name for name in directories if not name.startswith('.')]
                relative_root = Path(root).relative_to(target.parent)
                if not files and not directories:
                    archive.writestr(f"{relative_root.as_posix()}/", "")
                for name in files:
                    source = Path(root) / name
                    if source.is_symlink() or name.startswith('.'):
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


def _move_to_trash(target: Path, rel_path: str) -> dict:
    """Soft-delete a file or folder into the trash area. Returns the trash entry."""
    trash_id = server._trash_id_for(rel_path)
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
    server._remove_document_index_tree(rel_path)
    server._invalidate_photos_index()
    entry = {
        "id": trash_id,
        "name": target.name,
        "original_path": rel_path,
        "kind": "folder" if payload.is_dir() else "file",
        "deleted_at": time.time(),
        "size_bytes": size,
    }
    meta_path.write_text(json.dumps(entry), encoding="utf-8")
    return entry


@router.delete('/api/files')
def delete_file_or_folder(req: FilePathRequest):
    try:
        target = server._safe_data_path(req.path)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if target == Path(DATA_DIR).resolve():
        raise HTTPException(status_code=400, detail="The storage root cannot be deleted.")
    if server._is_trash_path(target):
        raise HTTPException(status_code=400, detail="Item is already in the trash. Empty the trash to remove it permanently.")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found.")
    entry = _move_to_trash(target, server._rel(target))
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
    """Most recently modified files anywhere in storage (folders excluded)."""
    base = Path(DATA_DIR).resolve()
    trash_root = server._trash_root().resolve()
    collected = []
    for root, directories, files in os.walk(base):
        root_path = Path(root)
        directories[:] = [d for d in directories if not d.startswith('.')]
        try:
            root_path.resolve().relative_to(trash_root)
            continue
        except ValueError:
            pass
        for name in files:
            if name.startswith('.'):
                continue
            source = root_path / name
            try:
                collected.append(server._file_metadata(source))
            except OSError:
                continue
    collected.sort(key=lambda item: item.get("modified_at", 0), reverse=True)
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
            destination = server._safe_data_path(original)
            if server._is_trash_path(destination):
                raise ValueError("Invalid restore target.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                raise ValueError(f"A file already exists at {original}.")
            shutil.move(str(payload), str(destination))
            server._invalidate_photos_index()
            server._schedule_document_index_tree(destination)
            meta_path.unlink(missing_ok=True)
            restored.append({"id": trash_id, "restored": original})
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
    targets = []
    for rel in req.paths:
        try:
            target = server._safe_data_path(rel)
        except ValueError:
            continue
        if target.exists():
            targets.append(target)
    if not targets:
        raise HTTPException(status_code=404, detail="No valid paths to download.")
    temporary = tempfile.NamedTemporaryFile(prefix="perfient-batch-", suffix=".zip", delete=False)
    temporary_path = temporary.name
    temporary.close()
    base = Path(DATA_DIR).resolve()
    try:
        with zipfile.ZipFile(temporary_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for target in targets:
                if target.is_file():
                    archive.write(target, target.name)
                    continue
                for root, directories, files in os.walk(target):
                    directories[:] = [d for d in directories if not d.startswith('.')]
                    relative_root = Path(root).relative_to(base)
                    if not files and not directories:
                        archive.writestr(f"{relative_root.as_posix()}/", "")
                    for name in files:
                        source = Path(root) / name
                        if source.is_symlink() or name.startswith('.'):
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
    try:
        destination_root = server._safe_data_path(req.destination)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not destination_root.is_dir():
        raise HTTPException(status_code=404, detail="Destination folder not found.")
    if server._is_trash_path(destination_root):
        raise HTTPException(status_code=400, detail="The trash cannot be a destination.")
    done, errors = [], []
    for rel in req.paths:
        try:
            source = server._safe_data_path(rel)
            if not source.exists():
                raise ValueError("Path not found.")
            if server._is_trash_path(source):
                raise ValueError("Item is in the trash; restore it first.")
            destination = destination_root / source.name
            source_rel = server._rel(source)
            if move:
                if source.is_dir() and (destination_root == source or source in destination_root.parents):
                    raise ValueError("Cannot move a folder into itself.")
                shutil.move(str(source), str(destination))
                server._remove_document_index_tree(source_rel)
                server._schedule_document_index_tree(destination)
                done.append({"from": rel, "to": server._rel(destination)})
            else:
                if destination.exists():
                    raise ValueError(f"A file already exists at {server._rel(destination)}.")
                if source.is_dir():
                    if source in destination_root.parents or destination_root == source:
                        raise ValueError("Cannot copy a folder into itself.")
                    shutil.copytree(str(source), str(destination))
                else:
                    shutil.copy2(str(source), str(destination))
                server._schedule_document_index_tree(destination)
                done.append({"from": rel, "to": server._rel(destination)})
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
    try:
        safe_path = server._safe_data_path(filename)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail='Invalid file path.') from exc
    if not safe_path.exists() or not safe_path.is_file():
        raise HTTPException(status_code=404, detail='File not found.')
    return FileResponse(safe_path)
