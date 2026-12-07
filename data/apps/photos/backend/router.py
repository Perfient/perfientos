"""
Photos gallery and media streaming router for Perfient Core Photos App.
Operates via the Perfient Developer SDK.
"""
import hashlib
import mimetypes
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse

from core.config import DATA_DIR
from core.sdk import get_sdk

sdk = get_sdk("photos")

router = APIRouter(prefix="/api/photos", tags=["photos"])


@router.get('/status')
def get_photos_status():
    return {"app": "photos", "status": "online", "agent": "visual-cataloger"}

PHOTOS_INDEX_LOCK = threading.Lock()
PHOTOS_INDEX_CACHE: dict[str, dict] = {}
PHOTOS_INDEXED_AT = 0.0

PHOTOS_IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".tif", ".tiff",
    ".bmp", ".avif", ".jfif", ".jpe", ".insp", ".jp2", ".jxl", ".mpo", ".psd",
    ".svg", ".raw", ".rw2", ".3fr", ".ari", ".arw", ".cap", ".cin", ".cr2",
    ".cr3", ".crw", ".dcr", ".dng", ".erf", ".fff", ".iiq", ".k25", ".kdc",
    ".mrw", ".nef", ".nrw", ".orf", ".ori", ".pef", ".raf", ".rwl", ".sr2",
    ".srf", ".srw", ".x3f",
}
PHOTOS_VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".wmv", ".mpg", ".mpeg",
    ".3gp", ".mts", ".m2ts", ".ts", ".vob", ".ogv",
}
PHOTOS_IGNORED_DIRS = {"@eadir", "#recycle", ".stversions", ".stfolder", ".perfient-trash"}


def invalidate_photos_index() -> None:
    global PHOTOS_INDEXED_AT
    with PHOTOS_INDEX_LOCK:
        PHOTOS_INDEX_CACHE.clear()
        PHOTOS_INDEXED_AT = 0.0


def refresh_photos_index(force: bool = False) -> list[dict]:
    """Index original media under Perfient Storage, skipping generated cache trees."""
    global PHOTOS_INDEXED_AT
    with PHOTOS_INDEX_LOCK:
        if not force and time.time() - PHOTOS_INDEXED_AT < 30:
            return list(PHOTOS_INDEX_CACHE.values())
        found = {}
        root = Path(DATA_DIR).resolve()
        for current, directories, files in os.walk(root, followlinks=False):
            current_path = Path(current)
            try:
                _ = current_path.relative_to(root)
            except ValueError:
                directories[:] = []
                continue
            directories[:] = [
                name for name in directories
                if name.lower() not in PHOTOS_IGNORED_DIRS
                and not (current_path / name).is_symlink()
            ]
            for name in files:
                path = current_path / name
                if path.is_symlink():
                    continue
                extension = path.suffix.lower()
                if extension in PHOTOS_IMAGE_EXTENSIONS:
                    media_kind = "image"
                elif extension in PHOTOS_VIDEO_EXTENSIONS:
                    media_kind = "video"
                else:
                    continue
                try:
                    stat = path.stat()
                    relative = path.relative_to(root).as_posix()
                except (OSError, ValueError):
                    continue
                asset_id = hashlib.sha256(relative.encode("utf-8", "surrogatepass")).hexdigest()[:32]
                found[asset_id] = {
                    "id": asset_id,
                    "name": path.name,
                    "kind": media_kind,
                    "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                    "media_url": f"/api/photos/assets/{asset_id}/media",
                    "thumbnail_url": f"/api/photos/assets/{asset_id}/thumbnail",
                    "_path": str(path),
                    "_sort_time": stat.st_mtime,
                }
        PHOTOS_INDEX_CACHE.clear()
        PHOTOS_INDEX_CACHE.update(found)
        PHOTOS_INDEXED_AT = time.time()
        return list(PHOTOS_INDEX_CACHE.values())


@router.get('/assets')
def photos_assets(request: Request, offset: int = 0, limit: int = 100, kind: str = "all", refresh: bool = False):
    sdk.auth.require_user(request)
    offset = max(0, min(offset, 1_000_000))
    limit = max(1, min(limit, 200))
    if kind not in {"all", "image", "video"}:
        raise HTTPException(status_code=400, detail="Invalid media filter.")
    items = refresh_photos_index(force=refresh)
    if kind != "all":
        items = [item for item in items if item["kind"] == kind]
    items.sort(key=lambda item: (item["_sort_time"], item["name"].lower()), reverse=True)
    page = items[offset:offset + limit]
    public_items = [{key: value for key, value in item.items() if not key.startswith("_")} for item in page]
    return {
        "items": public_items,
        "offset": offset,
        "limit": limit,
        "total": len(items),
        "has_more": offset + len(page) < len(items),
    }


@router.get('/assets/{asset_id}/media')
def photos_asset_media(request: Request, asset_id: str):
    sdk.auth.require_user(request)
    if not re.fullmatch(r"[0-9a-f]{32}", asset_id):
        raise HTTPException(status_code=404, detail="Photo not found.")
    refresh_photos_index()
    asset = PHOTOS_INDEX_CACHE.get(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Photo not found.")
    path = Path(asset["_path"]).resolve()
    try:
        path.relative_to(Path(DATA_DIR).resolve())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Photo not found.") from exc
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if media_type.startswith("video/") and (range_header := request.headers.get("range")):
        size = path.stat().st_size
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
        if not match or (not match.group(1) and not match.group(2)):
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        if match.group(1):
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else size - 1
        else:
            suffix = int(match.group(2))
            start, end = max(0, size - suffix), size - 1
        if start >= size or end < start:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        end = min(end, size - 1)
        length = end - start + 1

        def stream_range():
            with path.open("rb") as media_file:
                media_file.seek(start)
                remaining = length
                while remaining:
                    chunk = media_file.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(stream_range(), status_code=206, media_type=media_type, headers={
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(length),
        })
    return FileResponse(path, media_type=media_type, filename=None)


@router.get('/assets/{asset_id}/thumbnail')
def photos_asset_thumbnail(request: Request, asset_id: str):
    sdk.auth.require_user(request)
    if not re.fullmatch(r"[0-9a-f]{32}", asset_id):
        raise HTTPException(status_code=404, detail="Photo not found.")
    refresh_photos_index()
    asset = PHOTOS_INDEX_CACHE.get(asset_id)
    if not asset or asset["kind"] != "image":
        raise HTTPException(status_code=404, detail="Photo not found.")
    source = Path(asset["_path"]).resolve()
    try:
        source.relative_to(Path(DATA_DIR).resolve())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Photo not found.") from exc
    try:
        from PIL import Image, ImageOps
        cache_dir = Path(os.environ.get("PHOTOS_THUMBNAIL_CACHE_DIR", "/app-data/photos-thumbnails"))
        cache_dir.mkdir(parents=True, exist_ok=True)
        stat = source.stat()
        thumbnail = cache_dir / f"{asset_id}-{stat.st_mtime_ns}-{stat.st_size}.jpg"
        if not thumbnail.is_file():
            with Image.open(source) as original:
                image = ImageOps.exif_transpose(original).convert("RGB")
                image.thumbnail((640, 640), Image.Resampling.LANCZOS)
                image.save(thumbnail, "JPEG", quality=82, optimize=True)
        return FileResponse(thumbnail, media_type="image/jpeg")
    except HTTPException:
        raise
    except Exception:
        return FileResponse(source, media_type=mimetypes.guess_type(source.name)[0] or "application/octet-stream")
