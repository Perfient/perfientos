"""
Real-Time External Storage Mirroring & Disaster Recovery Engine for Perfient Core.
Continuously mirrors user data, system databases, and configuration to an external USB/SATA
storage drive so that if the Perfient Box corrupts, users can recover their data completely
from the external drive or browse their files natively on any computer.
"""
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from core.config import AUTH_DB_PATH, CHAT_DB_PATH, DATA_DIR, HOST_ROOT
from routers.auth import get_current_session_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/mirror", tags=["mirror"])

MIRROR_FOLDER_NAME = "Perfient_Mirror_Backup"
CONFIG_FILE_NAME = "mirror_config.json"


def _get_mirror_config_path() -> Path:
    perfient_dir = Path(DATA_DIR) / ".perfient"
    perfient_dir.mkdir(parents=True, exist_ok=True)
    return perfient_dir / CONFIG_FILE_NAME


class MirrorEnableRequest(BaseModel):
    device_uuid: str
    device_path: Optional[str] = None
    mount_point: Optional[str] = None
    device_label: Optional[str] = None


class MirrorRestoreRequest(BaseModel):
    mount_point: Optional[str] = None
    restore_config: bool = True
    restore_data: bool = True


def _format_bytes(num_bytes: int) -> str:
    """Formats bytes to a clean, human-readable string (GB, MB, etc.)."""
    if not num_bytes or num_bytes <= 0:
        return "0 B"
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if abs(num_bytes) < 1024.0:
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f} PB"


def _get_source_data_size() -> int:
    """Calculate total bytes of user data and configurations to be mirrored."""
    total = 0
    data_path = Path(DATA_DIR)
    if data_path.is_dir():
        for root, dirs, files in os.walk(data_path):
            dirs[:] = [d for d in dirs if d not in (".backups", ".tmp", "__pycache__", ".git")]
            for f in files:
                if f.endswith(("-shm", "-wal", ".tmp", ".lock")):
                    continue
                try:
                    fp = os.path.join(root, f)
                    total += os.path.getsize(fp)
                except (OSError, FileNotFoundError):
                    pass
    return max(total, 1024 * 1024)  # At least 1 MB


def detect_external_storage_devices() -> List[Dict[str, Any]]:
    """
    Scans for connected external storage media (USB drives, external SSDs/HDDs).
    Filters out system OS disks and internal archive mounts.
    Returns device name, label, filesystem, total space, and available space.
    """
    devices: List[Dict[str, Any]] = []
    seen_mounts = set()
    source_required_bytes = _get_source_data_size()

    # 1. Query lsblk on Linux (direct or via chroot HOST_ROOT)
    lsblk_cmd = [
        "lsblk", "-J", "-b", "-o",
        "NAME,PATH,SIZE,FSTYPE,LABEL,MOUNTPOINT,HOTPLUG,TRAN,MODEL,RM,UUID"
    ]
    raw_json = ""
    for candidate_cmd in [
        ["chroot", HOST_ROOT] + lsblk_cmd if HOST_ROOT and HOST_ROOT != "/" else None,
        lsblk_cmd,
    ]:
        if not candidate_cmd:
            continue
        try:
            res = subprocess.run(candidate_cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0 and res.stdout.strip():
                raw_json = res.stdout.strip()
                break
        except Exception:
            pass

    if raw_json:
        try:
            parsed = json.loads(raw_json)
            blockdevices = parsed.get("blockdevices", [])

            def _inspect_node(node: Dict[str, Any], parent_tran: str = "", parent_model: str = ""):
                tran = (node.get("tran") or parent_tran or "").lower()
                model = node.get("model") or parent_model or "External Storage"
                hotplug = bool(node.get("hotplug") or node.get("rm"))
                fstype = node.get("fstype") or ""
                mountpoint = node.get("mountpoint") or ""
                uuid = node.get("uuid") or node.get("path") or ""
                label = node.get("label") or model
                size = int(node.get("size") or 0)

                # Check children partitions
                children = node.get("children", [])
                if children:
                    for ch in children:
                        _inspect_node(ch, tran, model)
                    return

                # Exclude root/internal partitions
                norm_mp = (mountpoint or "").rstrip("/")
                if norm_mp in ("", "/boot", "/boot/efi", "/host-root", "/"):
                    return
                if "8tb_archive" in norm_mp or norm_mp == "/data":
                    return

                # Qualifying external/removable or USB drive
                is_usb = "usb" in tran or hotplug or norm_mp.startswith(("/media", "/run/media", "/mnt"))
                if is_usb and fstype and fstype not in ("swap", "squashfs", "iso9660"):
                    # Determine true mount path on host or container
                    real_mount = mountpoint
                    if not real_mount or not os.path.exists(real_mount):
                        # Check host-root path
                        candidate_host = os.path.join(HOST_ROOT, norm_mp.lstrip("/"))
                        if os.path.exists(candidate_host):
                            real_mount = candidate_host

                    total_bytes = size
                    free_bytes = 0
                    if real_mount and os.path.exists(real_mount):
                        try:
                            du = shutil.disk_usage(real_mount)
                            total_bytes = du.total
                            free_bytes = du.free
                        except Exception:
                            pass

                    # Need at least 1.1x of current data size for safe mirroring
                    sufficient = free_bytes >= int(source_required_bytes * 1.1)

                    devices.append({
                        "name": node.get("name"),
                        "device_path": node.get("path"),
                        "label": label or f"External Drive ({node.get('name')})",
                        "model": model,
                        "fstype": fstype,
                        "uuid": uuid,
                        "mount_point": mountpoint or real_mount,
                        "is_mounted": bool(mountpoint),
                        "total_bytes": total_bytes,
                        "free_bytes": free_bytes,
                        "total_formatted": _format_bytes(total_bytes),
                        "free_formatted": _format_bytes(free_bytes),
                        "required_bytes": source_required_bytes,
                        "required_formatted": _format_bytes(source_required_bytes),
                        "has_sufficient_space": sufficient,
                    })
                    if real_mount:
                        seen_mounts.add(real_mount)

            for bdev in blockdevices:
                _inspect_node(bdev)
        except Exception as exc:
            logger.warning(f"Error parsing lsblk output: {exc}")

    # 2. Search /proc/mounts and /media mounts fallback
    proc_mounts = os.path.join(HOST_ROOT, "proc", "mounts") if os.path.isdir(HOST_ROOT) else "/proc/mounts"
    if os.path.isfile(proc_mounts):
        try:
            with open(proc_mounts, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.strip().split()
                    if len(parts) >= 3:
                        dev_path, mnt, fst = parts[0], parts[1], parts[2]
                        if mnt.startswith(("/media", "/run/media", "/mnt/external", "/mnt/usb")) and mnt not in seen_mounts:
                            try:
                                du = shutil.disk_usage(mnt)
                                dev_name = Path(dev_path).name
                                label = Path(mnt).name
                                sufficient = du.free >= int(source_required_bytes * 1.1)
                                devices.append({
                                    "name": dev_name,
                                    "device_path": dev_path,
                                    "label": label.replace("_", " "),
                                    "model": "USB Storage Drive",
                                    "fstype": fst,
                                    "uuid": dev_path,
                                    "mount_point": mnt,
                                    "is_mounted": True,
                                    "total_bytes": du.total,
                                    "free_bytes": du.free,
                                    "total_formatted": _format_bytes(du.total),
                                    "free_formatted": _format_bytes(du.free),
                                    "required_bytes": source_required_bytes,
                                    "required_formatted": _format_bytes(source_required_bytes),
                                    "has_sufficient_space": sufficient,
                                })
                                seen_mounts.add(mnt)
                            except Exception:
                                pass
        except Exception:
            pass

    # 3. Development / Windows / Local Simulation Fallback
    if not devices:
        sim_dir = Path(DATA_DIR) / ".external_storage_mock"
        sim_dir.mkdir(parents=True, exist_ok=True)
        try:
            du = shutil.disk_usage(sim_dir)
            devices.append({
                "name": "mock_usb0",
                "device_path": "/dev/sdb1 (Simulated USB)",
                "label": "External USB Drive (Simulated)",
                "model": "External USB 3.2 Drive",
                "fstype": "ext4",
                "uuid": "MOCK-EXTERNAL-USB-01",
                "mount_point": str(sim_dir),
                "is_mounted": True,
                "total_bytes": du.total,
                "free_bytes": du.free,
                "total_formatted": _format_bytes(du.total),
                "free_formatted": _format_bytes(du.free),
                "required_bytes": source_required_bytes,
                "required_formatted": _format_bytes(source_required_bytes),
                "has_sufficient_space": du.free >= source_required_bytes,
            })
        except Exception:
            pass

    return devices


class RealTimeMirrorWorker:
    """
    Background worker that performs continuous, debounced real-time mirroring
    of user files and configuration to the selected external storage medium.
    """
    def __init__(self):
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._sync_requested = threading.Event()
        self._status = "idle"
        self._last_sync_time = 0.0
        self._last_sync_iso = ""
        self._last_error = ""
        self._files_synced = 0
        self._config: Dict[str, Any] = {}
        self._load_persisted_config()

    def _load_persisted_config(self):
        cfg_path = _get_mirror_config_path()
        if cfg_path.is_file():
            try:
                self._config = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning(f"Could not load mirror config: {exc}")
                self._config = {}

    def _save_persisted_config(self):
        cfg_path = _get_mirror_config_path()
        try:
            cfg_path.write_text(json.dumps(self._config, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning(f"Could not save mirror config: {exc}")

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            enabled = bool(self._config.get("enabled", False))
            target_mount = self._config.get("mount_point", "")
            free_bytes = 0
            total_bytes = 0
            if target_mount and os.path.exists(target_mount):
                try:
                    du = shutil.disk_usage(target_mount)
                    total_bytes = du.total
                    free_bytes = du.free
                except Exception:
                    pass

            required_bytes = _get_source_data_size()
            return {
                "enabled": enabled,
                "status": self._status if enabled else "disabled",
                "device_uuid": self._config.get("device_uuid", ""),
                "device_label": self._config.get("device_label", ""),
                "mount_point": target_mount,
                "last_sync_time": self._last_sync_time,
                "last_sync_iso": self._last_sync_iso or "Never",
                "last_error": self._last_error,
                "files_synced": self._files_synced,
                "total_bytes": total_bytes,
                "free_bytes": free_bytes,
                "total_formatted": _format_bytes(total_bytes),
                "free_formatted": _format_bytes(free_bytes),
                "required_bytes": required_bytes,
                "required_formatted": _format_bytes(required_bytes),
                "has_sufficient_space": free_bytes >= required_bytes,
            }

    def enable_mirror(self, device_uuid: str, device_label: str, mount_point: str, device_path: str = "") -> Dict[str, Any]:
        """Validates space and activates the continuous mirror on the external drive."""
        if not mount_point or not os.path.exists(mount_point):
            raise HTTPException(status_code=400, detail="Selected external drive is not currently mounted or accessible.")

        du = shutil.disk_usage(mount_point)
        required = _get_source_data_size()
        if du.free < int(required * 1.05):
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient free space on external storage. Available: {_format_bytes(du.free)}, Required: {_format_bytes(required)}."
            )

        with self._lock:
            self._config = {
                "enabled": True,
                "device_uuid": device_uuid,
                "device_label": device_label or "External Storage Drive",
                "mount_point": mount_point,
                "device_path": device_path,
                "enabled_at": time.time(),
            }
            self._save_persisted_config()
            self._status = "syncing"

        self.start_worker_if_needed()
        self.request_immediate_sync()
        return self.get_status()

    def disable_mirror(self) -> Dict[str, Any]:
        with self._lock:
            self._config["enabled"] = False
            self._save_persisted_config()
            self._status = "disabled"
        return self.get_status()

    def request_immediate_sync(self):
        self._sync_requested.set()

    def start_worker_if_needed(self):
        if self._thread and self._thread.is_alive():
            return
        if not self._config.get("enabled"):
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="RealTimeMirrorWorker", daemon=True)
        self._thread.start()
        logger.info("Real-Time External Storage Mirror worker thread started.")

    def _run_loop(self):
        while not self._stop_event.is_set():
            if not self._config.get("enabled"):
                time.sleep(2)
                continue

            # Wait for sync trigger or 60-second periodic heartbeat
            triggered = self._sync_requested.wait(timeout=60)
            self._sync_requested.clear()

            if self._stop_event.is_set():
                break

            # Debounce brief write bursts
            time.sleep(3)
            self._perform_mirror_pass()

    def _perform_mirror_pass(self):
        mount_point = self._config.get("mount_point")
        if not mount_point or not os.path.exists(mount_point):
            self._status = "drive_disconnected"
            self._last_error = f"Target mount {mount_point} not accessible."
            return

        self._status = "syncing"
        start_time = time.time()
        logger.info(f"Starting real-time mirror pass to {mount_point}...")

        try:
            # 1. Prepare target directory layout
            target_base = Path(mount_point) / MIRROR_FOLDER_NAME
            user_data_dst = target_base / "User_Data"
            system_config_dst = target_base / "System_Configuration"
            user_data_dst.mkdir(parents=True, exist_ok=True)
            system_config_dst.mkdir(parents=True, exist_ok=True)

            # 2. Checkpoint SQLite databases before syncing
            for db_p in [AUTH_DB_PATH, CHAT_DB_PATH]:
                if db_p and os.path.isfile(db_p):
                    try:
                        with sqlite3.connect(db_p, timeout=5) as conn:
                            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    except Exception:
                        pass

            # 3. Mirror User Data Files (incremental)
            src_data = Path(DATA_DIR)
            files_count = 0
            if src_data.is_dir():
                files_count += self._sync_directory(src_data, user_data_dst, exclude_names={".backups", ".tmp", "__pycache__", ".git"})

            # 4. Mirror System Configuration & Settings
            perfient_cfg_src = src_data / ".perfient"
            if perfient_cfg_src.is_dir():
                self._sync_directory(perfient_cfg_src, system_config_dst, exclude_names={"mirror_config.json"})

            # Also mirror frpc.toml if present
            for frpc_cand in ["/app-config/frpc.toml", "frpc.toml"]:
                if os.path.isfile(frpc_cand):
                    shutil.copy2(frpc_cand, system_config_dst / "frpc.toml")

            # 5. Write README_RECOVERY.txt & 1-click restore script for disaster recovery
            self._write_recovery_instructions(target_base)
            self._write_restore_script(target_base)

            # 6. Write backup metadata
            info = {
                "appliance": "Perfient Box",
                "mirrored_at_timestamp": int(time.time()),
                "mirrored_at_iso": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "files_count": files_count,
                "data_size_bytes": _get_source_data_size(),
                "device_uuid": self._config.get("device_uuid"),
                "version": "1.0",
            }
            (target_base / "backup_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")

            self._last_sync_time = time.time()
            self._last_sync_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            self._files_synced = files_count
            self._status = "in_sync"
            self._last_error = ""
            logger.info(f"Mirror pass completed in {time.time() - start_time:.1f}s. {files_count} files mirrored.")

        except Exception as exc:
            logger.exception(f"Mirror pass failed: {exc}")
            self._status = "error"
            self._last_error = str(exc)

    def _sync_directory(self, src: Path, dst: Path, exclude_names: set) -> int:
        """
        Incrementally mirrors src to dst with mtime/size checks.
        Uses rsync if available, with built-in pure Python fallback.
        """
        # Try native rsync if on Linux for peak efficiency
        if shutil.which("rsync"):
            try:
                cmd = ["rsync", "-a", "--delete"]
                for exc in exclude_names:
                    cmd.extend(["--exclude", exc])
                cmd.extend(["--exclude", "*-wal", "--exclude", "*-shm", "--exclude", "*.tmp", "--exclude", "*.lock"])
                cmd.extend([f"{src}/", f"{dst}/"])
                res = subprocess.run(cmd, capture_output=True, timeout=120)
                if res.returncode == 0:
                    # Count files
                    cnt = sum(len(files) for _, _, files in os.walk(dst))
                    return cnt
            except Exception:
                pass

        # Resilient Pure Python Fallback (Zero dependencies)
        count = 0
        dst.mkdir(parents=True, exist_ok=True)
        src_entries = set()

        for root, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d not in exclude_names]
            rel_dir = Path(root).relative_to(src)
            target_sub = dst / rel_dir
            target_sub.mkdir(parents=True, exist_ok=True)

            for f in files:
                if f in exclude_names or f.endswith(("-wal", "-shm", ".tmp", ".lock")):
                    continue
                s_file = Path(root) / f
                d_file = target_sub / f
                src_entries.add(d_file)

                try:
                    s_stat = s_file.stat()
                    # Copy if destination missing or size/mtime differs
                    if not d_file.exists() or d_file.stat().st_size != s_stat.st_size or abs(d_file.stat().st_mtime - s_stat.st_mtime) > 1.0:
                        shutil.copy2(s_file, d_file)
                    count += 1
                except Exception:
                    pass

        # Clean deleted files in mirror
        for root, dirs, files in os.walk(dst):
            for f in files:
                if f in ("backup_info.json", "README_RECOVERY.txt", "restore_to_perfient.sh"):
                    continue
                d_file = Path(root) / f
                if d_file not in src_entries:
                    try:
                        d_file.unlink(missing_ok=True)
                    except Exception:
                        pass

        return count

    def _write_recovery_instructions(self, target_base: Path):
        readme_path = target_base / "README_RECOVERY.txt"
        content = """================================================================================
PERFIENT BOX - SOVEREIGN EXTERNAL DATA & CONFIGURATION MIRROR
================================================================================
This external drive contains a real-time, unencrypted, transparent mirror
of your Perfient Box data, configuration, and settings.

HOW TO ACCESS YOUR DATA ON ANY COMPUTER:
--------------------------------------------------------------------------------
- All your personal documents, photos, finances, and AI files are stored inside
  the 'User_Data' folder in standard, unencrypted files.
- You can plug this drive directly into ANY Windows PC, Mac, or Linux laptop
  and open your files immediately without any special software.

HOW TO RESTORE TO A NEW OR RECOVERED PERFIENT BOX:
--------------------------------------------------------------------------------
Option 1 (Web Interface - Recommended):
  1. Plug this external drive into your Perfient Box USB port.
  2. Open the browser and go to Settings -> Backup & Restore.
  3. Under "Real-Time External Storage Mirror", click "Restore from Mirror".

Option 2 (Terminal Command Line):
  1. Plug this drive into the Perfient Box.
  2. Open an SSH terminal session as root.
  3. Run the included restore script:
     sudo bash ./restore_to_perfient.sh

================================================================================
"""
        readme_path.write_text(content, encoding="utf-8")

    def _write_restore_script(self, target_base: Path):
        restore_script_path = target_base / "restore_to_perfient.sh"
        content = """#!/usr/bin/env bash
# Perfient Box - Standalone Disaster Recovery Script
# Restores user data and system configurations from this external drive.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_DATA_SRC="${SCRIPT_DIR}/User_Data"
SYS_CONFIG_SRC="${SCRIPT_DIR}/System_Configuration"

TARGET_DATA="/mnt/storage/8tb_archive"
[ ! -d "$TARGET_DATA" ] && TARGET_DATA="/data"

echo "========================================================================"
echo " Perfient Box - Sovereign Disaster Recovery"
echo "========================================================================"
echo "Source:  ${SCRIPT_DIR}"
echo "Target:  ${TARGET_DATA}"
echo ""

if [ "$(id -u)" -ne 0 ]; then
    echo "[-] Error: This recovery script must be run as root (e.g. sudo $0)" >&2
    exit 1
fi

echo "[*] Restoring User Data..."
if [ -d "$USER_DATA_SRC" ]; then
    mkdir -p "$TARGET_DATA"
    cp -r "${USER_DATA_SRC}/." "${TARGET_DATA}/"
    echo "[+] User Data successfully restored."
fi

echo "[*] Restoring System Configuration & Databases..."
TARGET_PERFIENT="${TARGET_DATA}/.perfient"
if [ -d "$SYS_CONFIG_SRC" ]; then
    mkdir -p "$TARGET_PERFIENT"
    cp -r "${SYS_CONFIG_SRC}/." "${TARGET_PERFIENT}/"
    echo "[+] System configuration successfully restored."
fi

echo ""
echo "[*] Restarting Perfient Core services..."
if command -v docker >/dev/null 2>&1; then
    docker restart perfient-core-os 2>/dev/null || true
fi

echo "[+] RESTORE COMPLETE! Your Perfient Box is now restored to this mirror state."
"""
        restore_script_path.write_text(content, encoding="utf-8")
        try:
            restore_script_path.chmod(0o755)
        except Exception:
            pass


# Global Singleton Worker
mirror_worker = RealTimeMirrorWorker()
# Auto-start worker if previously enabled
try:
    mirror_worker.start_worker_if_needed()
except Exception:
    pass


@router.get("/devices")
def get_external_storage_devices(user: str = Depends(get_current_session_user)):
    """
    Returns the list of connected external storage devices, their capacities,
    and whether each has sufficient space to hold a mirror of current box data.
    """
    devices = detect_external_storage_devices()
    status = mirror_worker.get_status()
    active_uuid = status.get("device_uuid", "")

    for d in devices:
        d["is_active_mirror"] = bool(status.get("enabled") and d.get("uuid") == active_uuid)

    return {
        "devices": devices,
        "count": len(devices),
        "required_bytes": _get_source_data_size(),
        "required_formatted": _format_bytes(_get_source_data_size()),
        "mirror_active": status.get("enabled", False),
    }


@router.get("/status")
def get_mirror_status(user: str = Depends(get_current_session_user)):
    """Returns the real-time operational state of the external mirror engine."""
    return mirror_worker.get_status()


@router.post("/enable")
def enable_external_mirror(req: MirrorEnableRequest, user: str = Depends(get_current_session_user)):
    """
    Validates space on the specified external storage device and activates
    real-time continuous mirroring.
    """
    devices = detect_external_storage_devices()
    selected_device = None
    for d in devices:
        if d.get("uuid") == req.device_uuid or d.get("device_path") == req.device_path:
            selected_device = d
            break

    mount_point = req.mount_point
    label = req.device_label
    if selected_device:
        mount_point = mount_point or selected_device.get("mount_point")
        label = label or selected_device.get("label")

    if not mount_point:
        raise HTTPException(status_code=400, detail="Could not determine mount point for the selected drive.")

    return mirror_worker.enable_mirror(
        device_uuid=req.device_uuid,
        device_label=label or "External Storage Drive",
        mount_point=mount_point,
        device_path=req.device_path or "",
    )


@router.post("/disable")
def disable_external_mirror(user: str = Depends(get_current_session_user)):
    """Stops the real-time mirror worker and disables external backup mirroring."""
    return mirror_worker.disable_mirror()


@router.post("/sync-now")
def trigger_immediate_mirror_sync(user: str = Depends(get_current_session_user)):
    """Triggers an on-demand immediate incremental sync pass."""
    status = mirror_worker.get_status()
    if not status.get("enabled"):
        raise HTTPException(status_code=400, detail="External mirroring is not currently enabled.")
    mirror_worker.request_immediate_sync()
    return {"status": "sync_triggered", "message": "Incremental mirror synchronization started."}


@router.post("/restore")
def restore_from_external_mirror(req: MirrorRestoreRequest, user: str = Depends(get_current_session_user)):
    """
    Restores user files and system configurations from the external drive's
    Perfient_Mirror_Backup folder.
    """
    status = mirror_worker.get_status()
    mount_point = req.mount_point or status.get("mount_point")

    if not mount_point or not os.path.exists(mount_point):
        raise HTTPException(status_code=400, detail="External drive mount point is not accessible for restore.")

    backup_base = Path(mount_point) / MIRROR_FOLDER_NAME
    if not backup_base.is_dir():
        raise HTTPException(
            status_code=400,
            detail=f"No '{MIRROR_FOLDER_NAME}' folder found on the selected external storage."
        )

    restored_items = []
    data_target = Path(DATA_DIR)

    # 1. Restore User Data
    if req.restore_data:
        src_data = backup_base / "User_Data"
        if src_data.is_dir():
            for root, dirs, files in os.walk(src_data):
                rel = Path(root).relative_to(src_data)
                dst_dir = data_target / rel
                dst_dir.mkdir(parents=True, exist_ok=True)
                for f in files:
                    s_file = Path(root) / f
                    d_file = dst_dir / f
                    shutil.copy2(s_file, d_file)
                    restored_items.append(str(rel / f))

    # 2. Restore System Configurations
    if req.restore_config:
        src_cfg = backup_base / "System_Configuration"
        dst_cfg = data_target / ".perfient"
        dst_cfg.mkdir(parents=True, exist_ok=True)
        if src_cfg.is_dir():
            for f in src_cfg.iterdir():
                if f.is_file():
                    shutil.copy2(f, dst_cfg / f.name)
                    restored_items.append(f".perfient/{f.name}")

    logger.info(f"User '{user}' restored {len(restored_items)} items from external mirror at {mount_point}")
    return {
        "status": "success",
        "restored_count": len(restored_items),
        "message": f"Successfully restored {len(restored_items)} files and configurations from external drive.",
    }
