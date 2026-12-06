# Creator Studio AI

**Local-First AI Video Editing & Shorts Automation Desktop Platform**

Creator Studio AI combines multi-track timeline editing, reference style learning, AI automatic editing, YouTube-to-Shorts vertical reframing, local Whisper transcription, thumbnail & SEO generation, quality control, and private-first YouTube Data API v3 publishing — running locally on Windows (`http://127.0.0.1:3000` and native PySide6 desktop window).

## Key Guarantees & Privacy Rules

- **Free-Tier Gemini + Local Offline AI**: Supports Google AI Studio API keys with dynamic model discovery, strict JSON schema validation, free-tier quota halt on `429 RESOURCE_EXHAUSTED`, zero automatic billing, and automatic local **Ollama** (`Qwen`, `Gemma`) + rule-based fallback.
- **Explicit Cloud Media Consent**: Sending any frame/contact sheet/clip to Gemini is **disabled by default** and requires explicit toggle consent.
- **Zero Destructive Edits**: Original media in `Creator-Studio-AI/Videos/Raw/` is never overwritten.
- **Private-First YouTube Publishing**: All uploads default to `private` and require explicit confirmation after reviewing preview, channel, title, description, tags, thumbnail, and privacy.
- **Local Storage Layout**: Automatically initializes `Creator-Studio-AI/` subdirectories (`Videos/Raw`, `Edited`, `Final-1080p`, `Final-2K`, `Shorts`, `Reference-Videos`, `Style-Profiles`, `Thumbnails`, `Subtitles`, `Audio`, `Projects`, `Exports`, `Database`, `Models`, `Logs`).

## Quick Start (Windows)

### 1. Desktop App Mode (PySide6 + Localhost Engine)
Double-click `start_desktop.bat` or run:
```powershell
.\.venv\Scripts\python.exe desktop\launcher.py
```

### 2. Local Web Dashboard Mode (`http://127.0.0.1:3000`)
Double-click `start_dashboard.bat` or run:
```powershell
$env:PYTHONPATH = "backend"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 3000
```

### 3. Rebuild Frontend UI (after UI edits)
```powershell
Set-Location frontend
npm.cmd run build
```

### 4. Run Automated Verification Suite
```powershell
$env:PYTHONPATH = "backend"
.\.venv\Scripts\python.exe -m pytest backend\tests\test_studio_e2e.py -v
```

### 5. Package Standalone Windows Desktop App
```powershell
.\.venv\Scripts\python.exe desktop\build_exe.py
```

## Documentation
- [Architecture](docs/ARCHITECTURE.md)
- [Open-Source & License Evaluation](docs/OPEN_SOURCE_EVALUATION.md)
- [Third-Party Notices](THIRD_PARTY_NOTICES.md)
- [Phase Progress & Known Limitations](docs/PROGRESS.md)
