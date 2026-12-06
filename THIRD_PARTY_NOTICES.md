# Third-Party Notices

Creator Studio AI's original application code is licensed under the [MIT License](LICENSE).
External tools, bundled assets, Python packages, npm packages, and locally downloaded AI models retain their own upstream licenses.

## Bundled / Downloaded Assets

| Asset | Upstream Source | License | Notes |
|---|---|---|---|
| `backend/assets/face_detection_yunet_2023mar.onnx` | [OpenCV Zoo — YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) (Shiqi Yu et al.) | MIT | Lightweight ONNX face + facial landmark detector for face-aware 9:16 reframing |

## External System Tools (Invoked as Subprocesses, Not Linked)

| Tool | Role | License | Notes |
|---|---|---|---|
| **FFmpeg / FFprobe** (Gyan.dev Full Build) | Decoding, probing, filter-graph rendering, ASS subtitle burning, H.264/H.265/QSV/NVENC encoding, loudness & denoising | GPL-3.0 / LGPL-2.1+ (build-dependent) | Executed strictly as an external process |
| **Ollama** (optional user-installed local runtime) | Local offline LLM inference (`Qwen`, `Gemma`, etc.) | MIT (runtime) | Model weights follow their upstream licenses (e.g., Apache-2.0 for Qwen, Gemma Terms of Use for Gemma) |

## Architectural Patterns & Inspected Open-Source References

During architecture design, five open-source video projects were evaluated (see `docs/OPEN_SOURCE_EVALUATION.md`):

- **druvemedia/clipforge** (MIT): Informed the Windows-first FastAPI + local YuNet face-reframing + localhost:3000 workflow.
- **mehbul/chopify** (MIT): Informed local ASS word-by-word caption generation, silence tightening, and heuristic clip scoring.
- **mutonby/openshorts** (MIT for core only; `cloud/` commercial directory excluded): Informed SSRF public-URL validation patterns (`security_utils.py` / `ssrf_guard.py`) before invoking `yt-dlp`.
- **Batuktech/Cutroom** (MIT): Informed transcript-linked clipping, cancellable job tracking, and confirmed local deletion safeguards.
- **prathameshp107/video-editing** (No license file found): Evaluated and explicitly **excluded**; no code or assets were copied.

## Core Python & JavaScript Runtime Dependencies

- **FastAPI / Pydantic / Uvicorn / Starlette / httpx / psutil / Pillow / NumPy / SciPy**: MIT / BSD-3-Clause / MIT-CMU
- **google-genai / google-api-python-client / google-auth-oauthlib / cryptography**: Apache-2.0
- **faster-whisper / ctranslate2 / onnxruntime / PyAV**: MIT / BSD-3-Clause
- **opencv-python-headless**: Apache-2.0
- **scenedetect**: BSD-3-Clause
- **auto-editor**: Public Domain / Unlicense
- **yt-dlp**: Unlicense
- **PySide6 / Qt6**: LGPL-3.0 (dynamically loaded Python bindings)
- **React / TypeScript / Vite / Tailwind CSS / Lucide React**: MIT / ISC

Whisper, YuNet, and Ollama model weights are stored locally in `Creator-Studio-AI/Models/` (or Ollama/HF cache) under their respective model licenses and are never auto-downloaded without user action or consent.
