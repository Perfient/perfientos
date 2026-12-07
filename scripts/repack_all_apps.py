#!/usr/bin/env python3
"""Repackage all App Hub applications in data/apps/ into installable .zip archives."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path


APPS_ROOT = Path(__file__).resolve().parent.parent / "data" / "apps"
PACKAGES_DIR = APPS_ROOT / "packages"
EXCLUDED_DIRS = {"packages", "templates", "__pycache__"}


def repack_all_apps(apps_root: Path = APPS_ROOT, packages_dir: Path | None = None) -> list[Path]:
    pkg_dir = packages_dir or (apps_root / "packages")
    pkg_dir.mkdir(parents=True, exist_ok=True)
    repacked: list[Path] = []

    print("--- Repacking App Packages ---")
    for app_dir in sorted(apps_root.iterdir()):
        if not app_dir.is_dir() or app_dir.name.startswith(".") or app_dir.name in EXCLUDED_DIRS:
            continue
        if not (app_dir / "perfient.yaml").is_file():
            print(f"Skipping {app_dir.name}: missing perfient.yaml")
            continue

        app_id = app_dir.name
        zip_path = pkg_dir / f"{app_id}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            file_count = 0
            total_uncompressed = 0
            for root, dirs, files in os.walk(app_dir):
                dirs[:] = sorted(
                    d for d in dirs if d not in {"__pycache__", ".git", ".pytest_cache", "node_modules"}
                )
                for fname in sorted(files):
                    if fname.endswith((".pyc", ".pyo", ".tmp")) or fname == ".DS_Store":
                        continue
                    file_path = Path(root) / fname
                    rel_path = file_path.relative_to(app_dir).as_posix()
                    zf.write(file_path, rel_path)
                    file_count += 1
                    total_uncompressed += file_path.stat().st_size

        zip_size = zip_path.stat().st_size
        repacked.append(zip_path)
        print(f"[OK] Repacked {app_id}.zip: {file_count} files, {total_uncompressed:,} bytes -> {zip_size:,} bytes")

    print("\n--- Summary of Packages in data/apps/packages ---")
    for pkg in sorted(pkg_dir.glob("*.zip")):
        print(f"  {pkg.name:28} {pkg.stat().st_size:>10,} bytes")
    return repacked


if __name__ == "__main__":
    repack_all_apps()
