"""Build Creator Studio AI standalone Windows desktop executable via PyInstaller."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP_ENTRY = ROOT / "desktop" / "launcher.py"
FRONTEND_DIST = ROOT / "frontend" / "dist"
BACKEND_ASSETS = ROOT / "backend" / "assets"
DIST_DIR = ROOT / "dist_windows"


def build() -> None:
    if not (FRONTEND_DIST / "index.html").exists():
        raise RuntimeError("Build frontend/dist first with `npm run build` inside frontend/.")

    # Locate live ffmpeg & ffprobe so packaged dist_windows works on fresh PCs with zero prerequisites
    sys.path.insert(0, str(ROOT / "backend"))
    from app.config import get_ffmpeg_exe, get_ffprobe_exe  # noqa: E402

    binary_args: list[str] = []
    for exe_path_str in (get_ffmpeg_exe(), get_ffprobe_exe()):
        p = Path(exe_path_str)
        if p.exists() and p.is_file():
            binary_args.extend(["--add-binary", f"{p};backend/assets/bin"])

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        "CreatorStudioAI",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(ROOT / "build_windows"),
        "--specpath",
        str(ROOT / "build_windows"),
        "--paths",
        str(ROOT / "backend"),
        "--add-data",
        f"{FRONTEND_DIST};frontend/dist",
        "--add-data",
        f"{BACKEND_ASSETS};backend/assets",
    ] + binary_args + [
        "--collect-submodules",
        "app",
        "--collect-submodules",
        "uvicorn",
        "--collect-submodules",
        "fastapi",
        "--collect-submodules",
        "pydantic",
        "--collect-submodules",
        "google.genai",
        "--collect-submodules",
        "faster_whisper",
        "--collect-submodules",
        "yt_dlp",
        "--collect-submodules",
        "scenedetect",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        str(DESKTOP_ENTRY),
    ]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True)
    pkg_dir = DIST_DIR / "CreatorStudioAI"
    print(f"Packaged Windows desktop app in: {pkg_dir}")

    if "--zip" in sys.argv[1:]:
        zip_base = DIST_DIR / "CreatorStudioAI-Windows-x64"
        zip_out = Path(f"{zip_base}.zip")
        if zip_out.exists():
            zip_out.unlink()
        archive_path = shutil.make_archive(str(zip_base), "zip", root_dir=str(DIST_DIR), base_dir="CreatorStudioAI")
        print(f"Created distributable ZIP archive: {archive_path}")


if __name__ == "__main__":
    build()
