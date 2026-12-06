# Open-Source Repository & Component Evaluation

Evaluated on 2026-12-05 prior to building **Creator Studio AI** on Windows 11 (Python 3.14.3, Node.js 22.19.0).

## 1. Inspected GitHub Repositories

| Repository | License | Language / Stack | Windows & Py 3.14 Compatibility | Security & Maintenance | Decision |
|---|---|---|---|---|---|
| `druvemedia/clipforge` | **MIT** | Python (FastAPI) + Next.js + OpenCV YuNet + `faster-whisper` + `yt-dlp` + FFmpeg | Built specifically for Windows (`setup.bat`, `start.bat`), verified Python 3.14 cp314/abi3 wheels, avoids PyTorch bloat | Active (2026-11), clean `THIRD_PARTY_NOTICES.md`, no telemetry/cloud requirement | **Selected patterns**: YuNet (`face_detection_yunet_2023mar.onnx`) face tracking, local FastAPI + localhost:3000 design, Windows-native subprocess safety |
| `mehbul/chopify` | **MIT** | Pure Python CLI & local dashboard (`faster-whisper`, `opencv-python`, `yt-dlp`, FFmpeg ASS) | Has `install.ps1` for Windows, light dependencies | Active (2026-11), 142 stars, MIT license | **Selected patterns**: ASS word-level caption animation, silence tightening, clip scoring heuristics |
| `mutonby/openshorts` | **MIT (core)** / **Commercial (`cloud/` dir)** | Python + FastAPI + Remotion + PySceneDetect + TransNetV2 + Ultralytics/PyTorch + MediaPipe | Heavy Linux/Docker stack (`torch==2.11`, `ultralytics`, `mediapipe==0.10.14` lacks cp314 wheels, `fdlimit.py` POSIX-only) | Active (2026-12), 10k+ stars. **Warning:** `cloud/` has a separate Commercial License (`NOTICE` file) | **Selective pattern reference only**: `cloud/` strictly excluded; heavy PyTorch/Docker deps rejected; **SSRF URL validation pattern** (`security_utils.py`) adapted cleanly in pure Python |
| `prathameshp107/video-editing` | **None (no LICENSE file)** | Markdown agent skills + Pillow scripts | Lightweight | No license file means all rights reserved by default | **Excluded**: Zero code or files reused due to missing open-source license |
| `Batuktech/Cutroom` | **MIT** | TypeScript/React 19 + Express + optional Python scripts | Explicitly targets Ubuntu/Linux (`.venv/bin/python` bash scripts) | Active (2026-11), clean MIT license | **Selected UX patterns**: Transcript-aligned editing, cancellable jobs, confirmed delete flows, caption style presets |

## 2. Motion Graphics & Composition Engine Verification (Remotion License Check)

- **Remotion (`remotion.dev/docs/license`)**: Source-available with a **Free License** for individuals, non-profits, and companies with **up to 3 employees**, and a paid **Company License** ($25/mo creator or $0.01/render automator, $100/mo min) for larger commercial teams.
- **Creator Studio AI Decision**: To guarantee **zero mandatory commercial license restrictions** for any user or team size, Creator Studio AI implements native **MIT/open-source motion graphics, animated titles, keyframed overlays, and karaoke/word-highlight ASS + FFmpeg filter-graph compositions** as the primary engine, while keeping export metadata compatible with external Remotion projects if an eligible user chooses to pair Remotion separately.

## 3. Selected Core Toolchain (Verified Free & Windows Python 3.14 Compatible)

- **FFmpeg 9.1 (Gyan.FFmpeg)** — GPL-3.0 subprocess for decoding, probing, filter-graphs, transitions (`xfade`), color grading/LUTs (`eq`, `curves`, `lut3d`), audio mixing (`loudnorm`, `afftdn`, `amix`), and hardware/CPU encoding (`h264_qsv`, `h264_nvenc`, `libx264`, `libx265`).
- **Faster-Whisper 1.2.1 + CTranslate2 4.9.2** — MIT, native Windows cp314 wheel, no PyTorch required.
- **OpenCV Headless + OpenCV Zoo YuNet (`face_detection_yunet_2023mar.onnx`)** — Apache-2.0 + MIT, avoids PySide6 Qt plugin collisions.
- **PySceneDetect 0.7.3** — BSD-3-Clause scene cut detector.
- **Auto-Editor 31.11.0** — Public Domain silence/dead-air detector.
- **yt-dlp** — Unlicense, public permitted media downloads (strictly no DRM bypass or credential scraping).
- **google-genai 3.7.0** — Official Google GenAI SDK with dynamic `models.list()`, free-tier quota guardrails, explicit media upload consent, and automatic Ollama offline fallback.
- **Ollama** — MIT runtime for local Qwen / Gemma models, invoked locally via `http://127.0.0.1:11434`.
- **google-api-python-client + google-auth-oauthlib** — Official YouTube Data API v3 OAuth 2.0 resumable private upload.
- **PySide6 6.11.1 (`QtWebEngineWidgets`)** — LGPL-3.0 native Windows desktop container around `http://127.0.0.1:3000`.
