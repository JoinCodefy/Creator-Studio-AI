# Creator Studio AI — System Architecture

## Overview

Creator Studio AI is a local-first, non-destructive Windows desktop and browser studio running on `http://127.0.0.1:3000`.

```
+-------------------------------------------------------------------+
|  Windows Desktop Shell (PySide6 + QWebEngineView) OR Browser Tab  |
|                     http://127.0.0.1:3000                         |
+-------------------------------------------------------------------+
                                 |
                                 v
+-------------------------------------------------------------------+
|  React 19 + TypeScript + Tailwind UI (frontend/dist)              |
|  15 Studio Views: Dashboard, Library, Timeline, AI Studio, etc.   |
+-------------------------------------------------------------------+
                                 | HTTP REST + SSE / Polling
                                 v
+-------------------------------------------------------------------+
|  FastAPI Backend (127.0.0.1:3000) + SQLite WAL Database           |
|                                                                   |
|  [Central AI Multi-Agent Orchestrator (14 Specialized Agents)]    |
|    ├── Gemini Intelligence Agent (official google-genai, gated)   |
|    ├── Ollama Offline Fallback Agent (127.0.0.1:11434)            |
|    ├── Reference Style Agent (OpenCV + FFmpeg + AI profile)       |
|    ├── Video Editor / Shorts / Subtitle / Audio / Color / B-Roll  |
|    ├── Thumbnail / SEO / Quality Control / Storage / YT Upload    |
+-------------------------------------------------------------------+
                                 |
                                 v
+-------------------------------------------------------------------+
|  Local Media & Execution Layer                                    |
|  FFmpeg 9.1 | Faster-Whisper | OpenCV YuNet | PySceneDetect       |
|  Auto-Editor | yt-dlp | Windows Keyring / DPAPI | YouTube Data v3 |
+-------------------------------------------------------------------+
```

## Security & Privacy Guarantees

1. **Localhost Only**: Server binds strictly to `127.0.0.1:3000`.
2. **Non-Destructive Editing**: Source files in `Creator-Studio-AI/Videos/Raw/` and `Reference-Videos/` are never modified in place; edits live as JSON timelines + SQLite state and render to `Edited/`, `Final-1080p/`, `Final-2K/`, `Shorts/`, or `Exports/`.
3. **Zero Silent Cloud Uploads or Billing**:
   - Gemini API calls require a user-supplied Google AI Studio API key stored in Windows Keyring (or DPAPI-encrypted local vault) — never in frontend code.
   - Sending frames/audio/clips to Gemini requires an explicit user privacy toggle (`allow_cloud_media_upload = true`).
   - Free-tier quota exhaustion (`429 RESOURCE_EXHAUSTED`) halts Gemini calls and switches to local Ollama fallback without enabling billing.
4. **No Arbitrary Shell Execution**: All FFmpeg, yt-dlp, and Auto-Editor subprocess calls use explicit argument arrays (`shell=False`) and validated paths inside permitted storage roots.
5. **YouTube Private-First Publishing**: All uploads default to `privacyStatus = "private"` and require an explicit confirmation step after previewing video, channel, title, description, tags, thumbnail, and privacy setting.
