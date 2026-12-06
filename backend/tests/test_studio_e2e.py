from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import ensure_storage_layout, get_ffmpeg_exe  # noqa: E402
from app.db.database import Database  # noqa: E402
from app.db.models import (  # noqa: E402
    AutoEditRequest,
    EditingPlan,
    GeminiEditingInstruction,
    RenderRequest,
    SeoGenerateRequest,
    ShortAdjustRenderRequest,
    StyleAnalyzeRequest,
    ThumbnailComposeRequest,
    TimelineClip,
    TimelineState,
    YouTubeToShortsRequest,
    YouTubeUploadRequest,
)
from app.main import app  # noqa: E402
from app.services.auto_editor_ai import AutoEditorAI  # noqa: E402
from app.services.ffmpeg_engine import (  # noqa: E402
    create_contact_sheet,
    detect_audio_clipping_and_silence,
    render_timeline,
)
from app.services.gemini_service import (  # noqa: E402
    GeminiConsentRequiredError,
    GeminiQuotaExhaustedError,
    GeminiService,
)
from app.services.hardware import detect_hardware  # noqa: E402
from app.services.ollama_service import OllamaService  # noqa: E402
from app.services.qc_service import QualityControlService  # noqa: E402
from app.services.scene_service import detect_active_segments_auto_editor, detect_scenes  # noqa: E402
from app.services.secrets import SecretStore  # noqa: E402
from app.services.shorts_engine import (  # noqa: E402
    NotWidescreenShortError,
    ShortsEngine,
    UnsafeURLError,
    validate_public_youtube_url,
    validate_widescreen_for_shorts,
)
from app.services.storage import StorageService, probe_media  # noqa: E402
from app.services.style_analyzer import ReferenceStyleAnalyzer  # noqa: E402
from app.services.thumbnail_seo import ThumbnailSeoService  # noqa: E402
from app.services.transcription import build_animated_ass  # noqa: E402
from app.services.vision_cv import analyze_visual_characteristics, compute_face_crop_center  # noqa: E402
from app.services.youtube_upload import YouTubeUploadService  # noqa: E402


def _create_sample_mp4(out_path: Path, duration: float = 4.0) -> Path:
    """Create a real multi-scene test MP4 (testsrc + sine audio) using FFmpeg."""
    ffmpeg = get_ffmpeg_exe()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration}:size=1280x720:rate=30",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"FFmpeg sample creation failed: {proc.stderr}"
    return out_path


@pytest.fixture()
def isolated_env(tmp_path: Path):
    storage_root = tmp_path / "Creator-Studio-AI"
    paths = ensure_storage_layout(storage_root)
    db = Database(paths["Database"] / "test_studio.db")
    secrets = SecretStore(storage_root)
    return storage_root, paths, db, secrets


def test_hardware_and_ffmpeg_detection():
    hw = detect_hardware()
    assert hw["cpu"]["logical_threads"] >= 1
    assert hw["ram"]["total_gb"] > 1.0
    assert hw["ffmpeg"]["available"] is True
    assert "libx264" in hw["ffmpeg"]["compiled_encoders"]


def test_secrets_encryption_and_masking(isolated_env):
    _, _, _, secrets = isolated_env
    secrets.set_secret("test_gemini_key", "AIzaSyTestSecretKey123456")
    assert secrets.get_secret("test_gemini_key") == "AIzaSyTestSecretKey123456"
    assert secrets.mask_secret("AIzaSyTestSecretKey123456") == "AIza...3456"
    secrets.delete_secret("test_gemini_key")
    assert secrets.get_secret("test_gemini_key") is None


def test_gemini_safeguards_and_schema_validation(isolated_env):
    _, _, db, secrets = isolated_env
    gem = GeminiService(db=db, secrets=secrets)
    gem.update_settings(api_key="AIzaSyFakeTestKey9999", enabled=True, selected_model="gemini-4-hydrogen")

    # Never returns full API key
    st = gem.get_settings()
    assert st["has_api_key"] is True
    assert "FakeTestKey" not in st["api_key_masked"]
    assert st["allow_cloud_media_upload"] is False

    # Consent gate blocks media upload when disabled
    dummy_img = db.db_path.parent / "dummy.jpg"
    dummy_img.write_bytes(b"jpgbytes")
    with pytest.raises(GeminiConsentRequiredError):
        gem.generate_structured("Analyze", EditingPlan, "test", media_paths=[dummy_img])

    # Strict schema validation rejects invalid time ranges
    with pytest.raises(ValueError):
        GeminiEditingInstruction(scene_id="s1", start_time=10.0, end_time=5.0)

    # 429 RESOURCE_EXHAUSTED stops Gemini calls without paid billing
    with patch.object(gem, "_client") as mock_client:
        mock_client.return_value.models.generate_content.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED quota")
        with pytest.raises(GeminiQuotaExhaustedError):
            gem.generate_structured("Plan", EditingPlan, "auto_edit")
    assert gem.get_settings()["quota_exhausted"] is True


def test_ollama_security_and_consent(isolated_env):
    _, _, db, _ = isolated_env
    ol = OllamaService(db=db)
    with pytest.raises(ValueError):
        ol.update_settings("https://evil.example.com", "qwen2.5:3b")
    with pytest.raises(PermissionError):
        ol.pull_model("qwen2.5:3b", consent_confirmed=False)


def test_youtube_url_ssrf_and_upload_safety(isolated_env):
    _, _, db, secrets = isolated_env
    with pytest.raises(UnsafeURLError):
        validate_public_youtube_url("http://127.0.0.1:8000/secret")
    with pytest.raises(UnsafeURLError):
        validate_public_youtube_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(UnsafeURLError):
        validate_public_youtube_url("https://notyoutube.example.com/watch?v=123")

    yt = YouTubeUploadService(db=db, secrets=secrets)
    assert yt.get_status()["default_privacy"] == "private"
    with pytest.raises(PermissionError):
        yt.upload_video(YouTubeUploadRequest(video_id="vid_none", title="Test", explicit_confirm=False))


def test_real_media_pipeline_end_to_end(isolated_env, tmp_path: Path):
    storage_root, paths, db, secrets = isolated_env
    sample_src = _create_sample_mp4(tmp_path / "source_clip.mp4", duration=4.0)

    # 1. Storage import & probing & recovery & confirmed delete
    storage = StorageService(db=db, storage_root=storage_root)
    vid = storage.import_local_file(sample_src, category="raw", title="Sample Source")
    assert vid["duration"] >= 3.5
    assert vid["width"] == 1280
    assert Path(vid["thumbnail_path"]).exists()

    with pytest.raises(PermissionError):
        storage.delete_video(vid["id"], confirmed=False)

    # 2. OpenCV + YuNet + PySceneDetect + Auto-Editor + FFmpeg Audio/Sheet
    vis = analyze_visual_characteristics(Path(vid["file_path"]), max_samples=8)
    assert vis["resolution"] == "1280x720"
    focus = compute_face_crop_center(Path(vid["file_path"]), 0.0, 3.0)
    assert 0.0 <= focus["center_x_norm"] <= 1.0
    scenes = detect_scenes(Path(vid["file_path"]))
    assert len(scenes) >= 1
    ae = detect_active_segments_auto_editor(Path(vid["file_path"]))
    assert isinstance(ae["active_segments"], list)
    aud_qc = detect_audio_clipping_and_silence(Path(vid["file_path"]), vid["duration"])
    assert aud_qc["has_audio"] is True
    sheet = create_contact_sheet(Path(vid["file_path"]), paths["Projects"] / "sheet.jpg", cols=2, rows=2)
    assert sheet.exists()

    # 3. Animated ASS Subtitle generation
    ass_file = build_animated_ass(
        [
            {
                "start": 0.2,
                "end": 2.4,
                "text": "Creator Studio Test",
                "words": [
                    {"word": "Creator", "start": 0.2, "end": 0.8},
                    {"word": "Studio", "start": 0.8, "end": 1.5},
                    {"word": "Test", "start": 1.5, "end": 2.4},
                ],
            }
        ],
        paths["Subtitles"] / "test.ass",
        template="highlight",
    )
    assert ass_file.exists()

    # 4. Reference Style Analyzer (local CV mode)
    ref_vid = storage.import_local_file(sample_src, category="reference", title="Reference Sample")
    style = ReferenceStyleAnalyzer(db=db).analyze_references("Test Style", [ref_vid["id"]], prefer_gemini=False)
    assert style["id"].startswith("style_")
    assert style["metrics"]["avg_contrast"] > 0

    # 5. Multi-Track Timeline Render (2 clips + crossfade + LUT + text + subtitle)
    tl = TimelineState(
        width=1920,
        height=1080,
        fps=30.0,
        clips=[
            TimelineClip(
                id="c1",
                track_id="v1",
                source_path=vid["file_path"],
                video_id=vid["id"],
                label="Part 1",
                source_start=0.0,
                source_end=2.0,
                timeline_start=0.0,
                lut_preset="vibrant_creator",
            ),
            TimelineClip(
                id="c2",
                track_id="v1",
                source_path=vid["file_path"],
                video_id=vid["id"],
                label="Part 2",
                source_start=2.0,
                source_end=4.0,
                timeline_start=1.6,
                transition_in="crossfade",
                transition_duration=0.4,
            ),
            TimelineClip(
                id="t1",
                track_id="s1",
                source_path="",
                label="Title",
                clip_type="text",
                source_start=0.0,
                source_end=2.0,
                timeline_start=0.2,
                text_overlay={"text": "Creator Studio AI"},
            ),
        ],
    )
    out_mp4 = paths["Videos/Final-1080p"] / "rendered_test.mp4"
    render_res = render_timeline(
        tl,
        RenderRequest(project_id="p1", resolution="1080p", fps=30, codec="h264", use_hardware_accel=True, burn_subtitles=True),
        out_mp4,
        subtitle_ass_path=ass_file,
    )
    assert out_mp4.exists() and out_mp4.stat().st_size > 10_000
    assert render_res["upscaled_source_warning"] is not None  # 720p -> 1080p honestly flags upscale

    # 6. Shorts Engine (Vertical 9:16 Render)
    shorts_eng = ShortsEngine(db=db)
    shorts_eng.storage = storage
    # Patch transcription to avoid downloading whisper weights during automated test
    fake_tr = {
        "language": "en",
        "text": "Creator Studio AI test",
        "segments": [{"id": 0, "start": 0.1, "end": 2.5, "text": "Creator Studio AI test", "words": []}],
        "transcript_path": str(paths["Subtitles"] / "fake_tr.json"),
        "srt_path": str(paths["Subtitles"] / "fake_tr.srt"),
    }
    Path(fake_tr["transcript_path"]).write_text(json.dumps(fake_tr), encoding="utf-8")
    db.update_video_fields(vid["id"], transcript_path=fake_tr["transcript_path"])
    short_rec = shorts_eng.render_vertical_short(
        ShortAdjustRenderRequest(
            video_id=vid["id"],
            start_time=0.0,
            end_time=3.0,
            title="Test Vertical Short",
            hook_text="Watch This!",
            cta_text="Subscribe!",
        )
    )
    assert short_rec["width"] == 1080 and short_rec["height"] == 1920

    # 7. Thumbnail & SEO + Quality Control
    thumb_seo = ThumbnailSeoService(db=db)
    thumb_res = thumb_seo.compose_thumbnail(
        ThumbnailComposeRequest(video_id=vid["id"], timestamp=1.0, headline="AI TEST", subheadline="LOCAL", layout="bold_left")
    )
    assert Path(thumb_res["thumbnail_path"]).exists()
    seo_res = thumb_seo.generate_seo_package(SeoGenerateRequest(video_id=vid["id"], topic_hint="Video Editing", prefer_gemini=False))
    assert len(seo_res["titles"]) >= 3

    qc = QualityControlService(db=db).run_video_qc(video_id=vid["id"])
    assert qc["passed"] is True

    # 8. AutoEditorAI with mocked transcribe_video
    with patch("app.services.auto_editor_ai.transcribe_video", return_value=fake_tr):
        auto_res = AutoEditorAI(db=db).build_edit_project(
            AutoEditRequest(video_id=vid["id"], mode="ai_assisted", style_profile_id=style["id"], prefer_gemini=False)
        )
        assert len(auto_res["project"]["timeline"]["clips"]) >= 1


def test_fastapi_endpoints_and_frontend_served():
    client = TestClient(app)
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "Creator Studio AI" in r_root.text
    assert client.get("/api/system/health").status_code == 200
    assert client.get("/api/system/agents").status_code == 200
    assert client.get("/api/ai/ollama/status").status_code == 200


def test_widescreen_16_9_check_and_local_upload_and_url_probe(tmp_path: Path):
    # 1. Direct unit checks for 16:9 widescreen vs already-short / non-16:9
    assert validate_widescreen_for_shorts(1920, 1080)["valid"] is True
    assert validate_widescreen_for_shorts(1280, 720)["valid"] is True

    with pytest.raises(NotWidescreenShortError) as e_url:
        validate_widescreen_for_shorts(1920, 1080, url="https://www.youtube.com/shorts/abc123")
    assert e_url.value.code == "ALREADY_SHORT_URL"

    with pytest.raises(NotWidescreenShortError) as e_vert:
        validate_widescreen_for_shorts(1080, 1920)
    assert e_vert.value.code == "ALREADY_SHORT_VERTICAL"

    with pytest.raises(NotWidescreenShortError) as e_sq:
        validate_widescreen_for_shorts(1080, 1080)
    assert e_sq.value.code == "ALREADY_SHORT_VERTICAL"

    with pytest.raises(NotWidescreenShortError) as e_43:
        validate_widescreen_for_shorts(640, 480)
    assert e_43.value.code == "NOT_WIDESCREEN_16_9"

    # 2. Multipart local upload & quoted Windows path import + API shorts validation
    client = TestClient(app)
    wide_mp4 = _create_sample_mp4(tmp_path / "wide_16_9.mp4", duration=2.0)

    # Create a vertical 9:16 video (720x1280) to test rejection
    vert_mp4 = tmp_path / "already_short.mp4"
    ffmpeg = get_ffmpeg_exe()
    subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=duration=2:size=720x1280:rate=30",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vert_mp4),
        ],
        check=True, capture_output=True,
    )

    uploaded_ids = []
    created_proj_id = None
    try:
        with wide_mp4.open("rb") as fh:
            r_up = client.post("/api/library/import-upload", files={"file": ("wide_16_9.mp4", fh, "video/mp4")}, data={"category": "raw"})
        assert r_up.status_code == 200, r_up.text
        wide_id = r_up.json()["id"]
        uploaded_ids.append(wide_id)

        r_val_ok = client.post("/api/shorts/validate-source", json={"local_video_id": wide_id})
        assert r_val_ok.status_code == 200
        assert r_val_ok.json()["valid"] is True

        # Quoted path import (Windows "Copy as path") with zero-copy link
        r_path = client.post("/api/library/import-path", json={"path": f'"{vert_mp4}"', "category": "raw", "copy_file": False})
        assert r_path.status_code == 200, r_path.text
        vert_id = r_path.json()["id"]
        assert r_path.json()["metadata"].get("linked_external") is True
        uploaded_ids.append(vert_id)

        # Verify HTTP 206 range stream & WebM proxy generation work
        r_stream = client.get(f"/api/library/videos/{wide_id}/stream", headers={"Range": "bytes=0-1023"})
        assert r_stream.status_code == 206
        r_webm = client.get(f"/api/library/videos/{wide_id}/preview-webm")
        assert r_webm.status_code == 200
        assert len(r_webm.content) > 500

        # Verify Timeline Project creation + Undo/Redo + QC API
        r_proj = client.post("/api/projects", json={"name": "Test Timeline", "mode": "manual", "source_video_id": wide_id})
        assert r_proj.status_code == 200
        proj_id = r_proj.json()["id"]
        created_proj_id = proj_id
        tl = r_proj.json()["timeline"]
        tl["noise_reduction"] = True
        assert client.put(f"/api/projects/{proj_id}/timeline", json={"timeline": tl}).status_code == 200
        assert client.post(f"/api/projects/{proj_id}/undo").json()["timeline"]["noise_reduction"] is False
        assert client.post(f"/api/projects/{proj_id}/redo").json()["timeline"]["noise_reduction"] is True
        assert client.post(f"/api/system/qc?video_id={wide_id}&project_id={proj_id}").json()["passed"] is True

        r_val_short = client.post("/api/shorts/validate-source", json={"local_video_id": vert_id})
        assert r_val_short.status_code == 400
        assert r_val_short.json()["detail"]["code"] == "ALREADY_SHORT_VERTICAL"

        r_gen_short = client.post("/api/shorts/generate", json={"local_video_id": vert_id, "auto_render": False})
        assert r_gen_short.status_code == 400
        assert r_gen_short.json()["detail"]["is_short_already"] is True

        r_gen_url_short = client.post(
            "/api/shorts/generate",
            json={"youtube_url": "https://www.youtube.com/shorts/dQw4w9WgXcQ", "rights_confirmed": True},
        )
        assert r_gen_url_short.status_code == 400
        assert r_gen_url_short.json()["detail"]["code"] == "ALREADY_SHORT_URL"
    finally:
        for vid_id in uploaded_ids:
            client.request("DELETE", f"/api/library/videos/{vid_id}", json={"confirmed": True, "delete_file_from_disk": True})
            proxy_p = Path(r"d:\Project\AI Video Editor\Creator-Studio-AI\Projects\proxies") / f"{vid_id}.webm"
            proxy_p.unlink(missing_ok=True)
        if created_proj_id:
            from app.db.database import get_db
            with get_db().connect() as conn:
                conn.execute("DELETE FROM projects WHERE id = ?", (created_proj_id,))
        # Deleting a linked external video must NEVER delete the user's external source file
        assert vert_mp4.exists()

    # 3. Live YouTube 16:9 metadata probe via yt_dlp in-process
    yt_meta = ShortsEngine().probe_youtube_source("https://www.youtube.com/watch?v=aqz-KE-bpKQ")
    assert yt_meta["valid"] is True
    assert yt_meta["width"] >= 1280 and yt_meta["height"] >= 720


def test_creator_style_cloning_url_16_9_and_9_16_and_timeline_preview(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    sample_src = _create_sample_mp4(tmp_path / "creator_long.mp4", duration=4.0)
    storage = StorageService(db=db, storage_root=storage_root)
    raw_vid = storage.import_local_file(sample_src, category="raw", title="Creator Source 16x9")

    # 1. StyleAnalyzeRequest validation: URLs require rights_confirmed=True, /shorts/ allowed as style ref
    with pytest.raises(ValueError):
        StyleAnalyzeRequest(
            name="Unconfirmed",
            reference_urls=["https://www.youtube.com/shorts/abc123"],
            rights_confirmed=False,
        )

    valid_req = StyleAnalyzeRequest(
        name="Creator Punch Style",
        reference_urls=["https://www.youtube.com/shorts/abc123", "https://www.youtube.com/watch?v=xyz"],
        rights_confirmed=True,
        prefer_gemini=False,
    )
    assert len(valid_req.reference_urls) == 2

    # 2. Clone style from simulated downloaded URL clips + verify color_targets & progress/ETA callbacks
    analyzer = ReferenceStyleAnalyzer(db=db)
    ref_vid_url = storage.import_local_file(sample_src, category="reference", title="URL Ref Mock")
    progress_events = []

    def _fake_download(url: str, paths: dict) -> dict:
        return ref_vid_url

    with patch.object(analyzer, "_download_reference_url", side_effect=_fake_download):
        style = analyzer.analyze_references(
            name="Cloned Creator Rhythm",
            reference_video_ids=[],
            reference_urls=["https://www.youtube.com/shorts/demo1"],
            rights_confirmed=True,
            prefer_gemini=False,
            progress_cb=lambda pct, stage, eta=None: progress_events.append((pct, stage, eta)),
        )
    assert style["id"].startswith("style_")
    assert "color_targets" in style["metrics"]
    assert len(progress_events) >= 3

    # 3. Apply cloned style to BOTH a 16:9 Long Video edit AND a 9:16 Short render
    ae_res = AutoEditorAI(db=db).build_edit_project(
        AutoEditRequest(
            video_id=raw_vid["id"],
            project_name="Styled 16x9 Edit",
            mode="fully_automatic",
            style_profile_id=style["id"],
            prefer_gemini=False,
            target_aspect="16:9",
            whisper_model="tiny",
        ),
        progress_cb=lambda pct, stage, eta=None: progress_events.append((pct, stage, eta)),
    )
    assert ae_res["project"]["timeline"]["width"] == 1920
    assert ae_res["project"]["timeline"]["height"] == 1080
    assert ae_res["project"]["timeline"]["clips"][0]["color"]["contrast"] == style["metrics"]["color_targets"]["contrast"]

    short_res = ShortsEngine(db=db).render_vertical_short(
        ShortAdjustRenderRequest(
            video_id=raw_vid["id"],
            start_time=0.0,
            end_time=2.5,
            title="Styled 9x16 Short",
            face_tracking=False,
            style_profile_id=style["id"],
        )
    )
    assert short_res["width"] == 1080
    assert short_res["height"] == 1920
    assert short_res["metadata"]["style_profile_id"] == style["id"]

    # 4. Live NLE endpoints against global app DB: create project -> apply style -> undo -> render preview WebM
    client = TestClient(app)
    uploaded_ids = []
    created_proj_id = None
    created_style_id = None
    try:
        r_imp = client.post("/api/library/import-path", json={"path": str(sample_src), "category": "raw", "copy_file": False})
        assert r_imp.status_code == 200
        vid_id = r_imp.json()["id"]
        uploaded_ids.append(vid_id)

        from app.db.database import get_db

        gdb = get_db()
        created_style_id = f"style_test_nle"
        gdb.save_style_profile(
            {
                "id": created_style_id,
                "name": "API Style",
                "description": "Test",
                "reference_video_ids": [],
                "metrics": {"color_targets": {"contrast": 1.15, "saturation": 1.2, "brightness": 0.02}},
                "ai_profile": {"color_mood": "vibrant_creator", "zoom_pattern": "punch_in", "subtitle_style": "word_pop"},
                "created_at": raw_vid["created_at"],
                "updated_at": raw_vid["created_at"],
            }
        )
        r_proj = client.post("/api/projects", json={"name": "NLE Preview Test", "mode": "manual", "source_video_id": vid_id})
        assert r_proj.status_code == 200
        created_proj_id = r_proj.json()["id"]

        r_apply = client.post(f"/api/projects/{created_proj_id}/apply-style/{created_style_id}")
        assert r_apply.status_code == 200
        assert r_apply.json()["timeline"]["clips"][0]["lut_preset"] == "vibrant_creator"

        # Undo restores previous LUT
        r_undo = client.post(f"/api/projects/{created_proj_id}/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["timeline"]["clips"][0]["lut_preset"] == "none"

        # Quick WebM timeline preview
        r_prev = client.post(f"/api/projects/{created_proj_id}/preview")
        assert r_prev.status_code == 200, r_prev.text
        assert r_prev.json()["duration_seconds"] > 0.5
        r_stream = client.get(f"/api/projects/{created_proj_id}/preview-video")
        assert r_stream.status_code == 200
        assert len(r_stream.content) > 500
        r_proxy = client.get(f"/api/library/videos/{vid_id}/preview-webm?start=1.0")
        assert r_proxy.status_code == 200
        assert len(r_proxy.content) > 500
    finally:
        for vid_id in uploaded_ids:
            client.request("DELETE", f"/api/library/videos/{vid_id}", json={"confirmed": True, "delete_file_from_disk": True})
            (Path(r"d:\Project\AI Video Editor\Creator-Studio-AI\Projects\proxies") / f"{vid_id}.webm").unlink(missing_ok=True)
        if created_proj_id:
            prev_webm = Path(r"d:\Project\AI Video Editor\Creator-Studio-AI\Projects\previews") / f"{created_proj_id}.webm"
            prev_webm.unlink(missing_ok=True)
            from app.db.database import get_db

            with get_db().connect() as conn:
                conn.execute("DELETE FROM projects WHERE id = ?", (created_proj_id,))
        if created_style_id:
            client.delete(f"/api/ai/styles/{created_style_id}")


def test_live_frame_capture_and_endpoint(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    sample_src = _create_sample_mp4(tmp_path / "live_preview_src.mp4", duration=3.0)
    storage = StorageService(db=db, storage_root=storage_root)
    vid = storage.import_local_file(sample_src, category="raw", title="Live Frame Source")

    # 1. Verify render_timeline emits valid edited JPEG via live_frame_path tee
    tl = TimelineState(
        width=1280,
        height=720,
        fps=30.0,
        clips=[
            TimelineClip(
                id="lc1",
                track_id="v1",
                source_path=vid["file_path"],
                video_id=vid["id"],
                label="Trimmed Cut",
                source_start=0.5,
                source_end=2.5,
                timeline_start=0.0,
                lut_preset="vibrant_creator",
            )
        ],
    )
    out_mp4 = paths["Exports"] / "live_frame_check.mp4"
    live_jpg = paths["Projects"] / "live_frames" / "unit_live_check.jpg"
    res = render_timeline(
        tl,
        RenderRequest(project_id="proj_live", resolution="1080p", use_hardware_accel=False),
        out_mp4,
        live_frame_path=live_jpg,
    )
    assert out_mp4.exists() and res["duration_seconds"] > 1.0
    assert live_jpg.exists() and live_jpg.stat().st_size > 200
    jpg_bytes = live_jpg.read_bytes()
    assert jpg_bytes.startswith(b"\xff\xd8") and jpg_bytes.endswith(b"\xff\xd9")

    # 2. Verify /api/system/jobs/{job_id}/live-frame endpoint behavior (404 unknown, 204 pending, 200 image/jpeg)
    from app.db.database import get_db, utc_now_iso
    from app.services.orchestrator import get_job_live_frame_path

    client = TestClient(app)
    r_missing = client.get("/api/system/jobs/nonexistent_job_xyz/live-frame")
    assert r_missing.status_code == 404

    test_job_id = "job_live_frame_test"
    gdb = get_db()
    with gdb.connect() as conn:
        conn.execute("DELETE FROM jobs WHERE id = ?", (test_job_id,))
    now = utc_now_iso()
    gdb.create_job(
        {
            "id": test_job_id,
            "job_type": "render",
            "title": "Live Frame API Test",
            "agent_name": "Video Editor Agent",
            "status": "running",
            "progress": 50.0,
            "stage": "Encoding 50%",
            "payload": {},
            "result": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
    )
    endpoint_jpg = get_job_live_frame_path(test_job_id)
    endpoint_jpg.unlink(missing_ok=True)
    try:
        r_wait = client.get(f"/api/system/jobs/{test_job_id}/live-frame")
        assert r_wait.status_code == 204

        endpoint_jpg.parent.mkdir(parents=True, exist_ok=True)
        endpoint_jpg.write_bytes(jpg_bytes)
        r_ok = client.get(f"/api/system/jobs/{test_job_id}/live-frame")
        assert r_ok.status_code == 200
        assert r_ok.headers["content-type"] == "image/jpeg"
        assert r_ok.content.startswith(b"\xff\xd8")

        # Verify MJPEG live-stream yields continuous multipart frames and terminates when job completes
        import threading

        def _finish_soon():
            time.sleep(0.25)
            gdb.update_job(test_job_id, status="completed", progress=100.0)

        t_fin = threading.Thread(target=_finish_soon, daemon=True)
        t_fin.start()
        with client.stream("GET", f"/api/system/jobs/{test_job_id}/live-stream") as r_mjpeg:
            assert r_mjpeg.status_code == 200
            assert "multipart/x-mixed-replace" in r_mjpeg.headers["content-type"]
            buf = b"".join(r_mjpeg.iter_bytes())
        assert b"--frame" in buf and b"\xff\xd8" in buf
    finally:
        endpoint_jpg.unlink(missing_ok=True)
        with gdb.connect() as conn:
            conn.execute("DELETE FROM jobs WHERE title LIKE 'Live Frame API%' OR id = ?", (test_job_id,))


def test_pro_retention_polish_sfx_ducking_and_render(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    sample_src = _create_sample_mp4(tmp_path / "pro_src.mp4", duration=12.0)
    storage = StorageService(db=db, storage_root=storage_root)
    vid = storage.import_local_file(sample_src, category="raw", title="Pro Polish Sample")

    from app.services.sfx_engine import ensure_sfx_pack
    from app.services.auto_editor_ai import apply_pro_retention_polish

    pack = ensure_sfx_pack(storage_root)
    assert all(k in pack for k in ("whoosh", "whip", "pop", "boom_hit", "flash_riser", "ambient_pad"))
    assert all(Path(v["path"]).exists() and Path(v["path"]).stat().st_size > 1000 for v in pack.values())

    raw_tl = TimelineState(
        width=1280,
        height=720,
        fps=30.0,
        clips=[
            TimelineClip(
                id="c_raw",
                track_id="v1",
                source_path=vid["file_path"],
                video_id=vid["id"],
                label="Raw Footage",
                source_start=0.0,
                source_end=11.0,
                timeline_start=0.0,
            )
        ],
    )
    fake_segs = [
        {"start": 0.2, "end": 4.2, "text": "Why every creator misses this pro editing secret!"},
        {"start": 4.4, "end": 9.8, "text": "Watch how transitions and SFX elevate retention fast."},
    ]
    polished = apply_pro_retention_polish(
        raw_tl,
        transcript_segments=fake_segs,
        storage_root=storage_root,
        fallback_title="Pro Cut",
        include_bgm=True,
    )
    v1_clips = [c for c in polished.clips if c.clip_type == "video"]
    sfx_clips = [c for c in polished.clips if c.clip_type == "audio"]
    txt_clips = [c for c in polished.clips if c.clip_type == "text"]
    assert len(v1_clips) >= 2
    assert any(c.transition_in not in ("none", "crossfade") for c in v1_clips), "Expected pro transitions (whip/zoom/flash)"
    assert len(sfx_clips) >= 2 and any("ambient" in c.label.lower() or "bgm" in c.label.lower() for c in sfx_clips)
    assert len(txt_clips) >= 1

    # Render full pro timeline with xfade transitions + sidechain-ducked BGM + SFX + animated drawtext + vignette/sharpen
    out_pro = paths["Exports"] / "pro_retention_out.mp4"
    res = render_timeline(
        polished,
        RenderRequest(project_id="proj_pro_unit", resolution="1080p", use_hardware_accel=False),
        out_pro,
    )
    assert out_pro.exists() and res["duration_seconds"] >= 5.0
    probe = probe_media(out_pro)
    assert probe["width"] == 1920 and probe["height"] == 1080 and probe["has_audio"] is True
    assert probe["audio_sample_rate"] == 48000, f"Expected standard 48kHz AAC audio, got {probe['audio_sample_rate']}"

    # HTTP route checks: GET /api/projects/sfx-pack & POST /api/projects/{id}/pro-polish
    client = TestClient(app)
    r_sfx = client.get("/api/projects/sfx-pack")
    assert r_sfx.status_code == 200 and len(r_sfx.json().get("sfx", [])) == 6

    r_imp = client.post("/api/library/import-path", json={"path": str(sample_src), "category": "raw", "copy_file": False})
    api_vid_id = r_imp.json()["id"]
    created_pid = None
    try:
        r_p = client.post("/api/projects", json={"name": "Pro HTTP Test", "mode": "manual", "source_video_id": api_vid_id})
        created_pid = r_p.json()["id"]
        r_pol = client.post(f"/api/projects/{created_pid}/pro-polish")
        assert r_pol.status_code == 200
        pol_clips = r_pol.json()["timeline"]["clips"]
        assert any(c["clip_type"] == "audio" for c in pol_clips)
        assert any(c["clip_type"] == "text" for c in pol_clips)
    finally:
        client.request("DELETE", f"/api/library/videos/{api_vid_id}", json={"confirmed": True, "delete_file_from_disk": True})
        if created_pid:
            from app.db.database import get_db as _gdb
            with _gdb().connect() as conn:
                conn.execute("DELETE FROM projects WHERE id = ?", (created_pid,))


def test_fintalks_shorts_motion_overlays_and_image_broll_and_byok(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    sample_src = _create_sample_mp4(tmp_path / "fintalks_src.mp4", duration=7.0)
    storage = StorageService(db=db, storage_root=storage_root)
    vid = storage.import_local_file(sample_src, category="raw", title="FinTalks Source 16x9")

    from app.services.media_fetcher import prepare_broll_overlay_cards
    from app.services.motion_graphics import ensure_fintalks_motion_pack
    from app.services.shorts_engine import _plan_shorts_beat_cuts
    from app.services.style_analyzer import ensure_fintalks_preset_style
    from app.services.secrets import SecretStore

    # 1. Motion graphics PNG pack generated cleanly (with ₹ Rupee bubbles & Subscribe pill)
    mpack = ensure_fintalks_motion_pack(storage_root)
    assert all(k in mpack and mpack[k].exists() and mpack[k].stat().st_size > 2000 for k in (
        "fin_chart_hud", "coin_bubble_left", "coin_bubble_right", "topic_cards_pair", "subscribe_cta_pill"
    ))

    # 1b. Verify FinTalks multi-beat jump-cut zoom & transition schedule + offline/mocked B-Roll card generation
    beats_28s = _plan_shorts_beat_cuts(0.0, 28.0, [{"start": 0.0, "end": 4.2, "text": "Google SIP"}, {"start": 4.2, "end": 9.0, "text": "Mutual Funds"}], enable_zoom=True)
    assert len(beats_28s) >= 6
    assert any(b["zoom"] >= 1.25 for b in beats_28s) and any(b["trans"] != "none" for b in beats_28s)

    fake_png_buf = mpack["coin_bubble_left"].read_bytes()
    with patch("app.services.media_fetcher._http_get_bytes", return_value=fake_png_buf):
        broll_cards = prepare_broll_overlay_cards(
            segments=[
                {"start": 0.5, "end": 3.5, "text": "Google aur Zerodha par SIP Mutual Funds shuru karo"},
                {"start": 4.0, "end": 6.5, "text": "Stock market me long term compounding dekho"},
            ],
            fallback_title="Start SIP Today",
            storage_root=storage_root,
            clip_start=0.0,
            clip_end=6.2,
            max_cues=3,
            allow_network=True,
        )
    assert len(broll_cards) >= 2
    assert any(bc["kind"] == "logo" and bc["label"] == "Google" for bc in broll_cards)
    assert all(Path(bc["card_path"]).exists() for bc in broll_cards)

    # 2. Seed FinTalks Viral preset & build Hindi/Hinglish fintalks_glow ASS subtitles
    preset = ensure_fintalks_preset_style(db)
    assert preset["id"] == "style_fintalks_shorts"
    ass_p = paths["Subtitles"] / "fintalks_hindi_check.ass"
    build_animated_ass(
        [{"start": 0.2, "end": 2.5, "text": "SIP Mutual Funds से ₹1000 बचाएं"}],
        ass_p,
        template="fintalks_glow",
    )
    ass_txt = ass_p.read_text(encoding="utf-8")
    assert "Nirmala UI" in ass_txt and "&H00000000" in ass_txt

    # 3. Render vertical Short with multi-beat zoom/xfade, FinTalks motion overlays + B-Roll + glow captions
    with patch("app.services.media_fetcher._http_get_bytes", return_value=fake_png_buf):
        short_out = ShortsEngine(db=db).render_vertical_short(
            ShortAdjustRenderRequest(
                video_id=vid["id"],
                start_time=0.0,
                end_time=6.2,
                title="Google Start SIP Today",
                face_tracking=False,
                subtitle_template="fintalks_glow",
                hook_text="Start SIP Today",
                cta_text="Thank You!",
                zoom_animation=True,
                enable_motion_overlays=True,
                enable_internet_broll=True,
                style_profile_id=preset["id"],
            )
        )
    assert short_out["width"] == 1080 and short_out["height"] == 1920
    assert Path(short_out["file_path"]).exists() and Path(short_out["file_path"]).stat().st_size > 20000
    assert short_out["metadata"].get("beats_count", 0) >= 2
    assert probe_media(Path(short_out["file_path"]))["audio_sample_rate"] == 48000

    # 4. Verify timeline render supports zoom_out + transparent PNG image overlay as B-Roll + positioned B-Roll cards
    from app.services.transcription import _has_corrupt_mixed_script
    assert _has_corrupt_mixed_script("தا دوستو کیال جالے ہیں") is True
    assert _has_corrupt_mixed_script("Dosto kya haal hai, AI Python challenge") is False

    img_tl = TimelineState(
        width=1280,
        height=720,
        fps=30.0,
        clips=[
            TimelineClip(
                id="v_main",
                track_id="v1",
                source_path=vid["file_path"],
                video_id=vid["id"],
                source_start=0.0,
                source_end=3.0,
                timeline_start=0.0,
                zoom_effect="zoom_out",
            ),
            TimelineClip(
                id="img_broll",
                track_id="v2",
                clip_type="broll",
                source_path=str(broll_cards[0]["card_path"]),
                label=broll_cards[0]["label"],
                source_start=0.0,
                source_end=2.0,
                timeline_start=0.5,
                text_overlay={"overlay_w_ratio": 0.16, "overlay_x": "round(W-w-W*0.04)", "overlay_y": "round(H*0.08)"},
            ),
        ],
    )
    out_img_tl = paths["Exports"] / "img_broll_render.mp4"
    res_tl = render_timeline(img_tl, RenderRequest(project_id="proj_img", resolution="1080p", use_hardware_accel=False), out_img_tl)
    assert out_img_tl.exists() and res_tl["duration_seconds"] >= 2.5
    assert probe_media(out_img_tl)["has_audio"] is True

    # 4b. Verify probe_media decodes non-ASCII Unicode paths without failing on Windows cp1252
    unicode_mp4 = tmp_path / "தا_हिंदी_test.mp4"
    import shutil
    shutil.copy2(out_img_tl, unicode_mp4)
    u_probe = probe_media(unicode_mp4)
    assert u_probe.get("duration", 0.0) >= 2.4 and u_probe.get("has_audio") is True

    # 5. Verify X-Gemini-Api-Key BYOK header + /api/projects/broll-asset path sandboxing
    client = TestClient(app)
    r_byok = client.get("/api/ai/gemini/settings", headers={"X-Gemini-Api-Key": "AIzaSyClientDeviceByok1234"})
    assert r_byok.status_code == 200
    assert r_byok.json()["settings"]["has_api_key"] is True
    assert r_byok.json()["settings"]["key_source"] == "request_byok"
    assert SecretStore(storage_root).get_secret("gemini_api_key") is None

    r_forbidden = client.get("/api/projects/broll-asset", params={"path": "C:/Windows/win.ini"})
    assert r_forbidden.status_code == 403
    from app.config import DEFAULT_STORAGE_ROOT as _DEF_ROOT
    live_cache_dir = ensure_storage_layout(_DEF_ROOT)["Projects"] / "broll_cache"
    live_cache_dir.mkdir(parents=True, exist_ok=True)
    tmp_asset = live_cache_dir / "_pytest_card_probe.png"
    tmp_asset.write_bytes(fake_png_buf)
    try:
        r_asset = client.get("/api/projects/broll-asset", params={"path": str(tmp_asset)})
        assert r_asset.status_code == 200
        assert len(r_asset.content) == len(fake_png_buf)
    finally:
        tmp_asset.unlink(missing_ok=True)


def test_production_presets_brand_kit_cache_transcript_edit_and_recovery(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    from app.db.database import get_db as _live_db
    from app.services.style_analyzer import ensure_built_in_presets, ensure_fintalks_preset_style

    # 1. Built-in presets seed idempotently
    ensure_fintalks_preset_style(db)
    ensure_built_in_presets(db)
    style_ids = {s["id"] for s in db.list_style_profiles()}
    assert {"style_fintalks_shorts", "style_hormozi_bold", "style_ali_clean", "style_docu_cinematic"}.issubset(style_ids)

    # 2. Interrupted job crash recovery marks leftover running jobs as failed/interrupted
    from app.db.database import utc_now_iso
    now = utc_now_iso()
    db.create_job(
        {
            "id": "job_crash_sim",
            "job_type": "render",
            "title": "Crash Sim Job",
            "status": "running",
            "progress": 42.0,
            "stage": "Encoding",
            "agent_name": "Video Editor Agent",
            "payload": {},
            "result": {},
            "error_text": "",
            "created_at": now,
            "updated_at": now,
        }
    )
    recovered = db.recover_interrupted_jobs()
    assert recovered >= 1
    assert db.get_job("job_crash_sim")["status"] == "failed"

    # 3. API checks: Cache stats, Brand Kit update/restore & Interactive Transcript Editor
    client = TestClient(app)
    r_cache = client.get("/api/system/cache")
    assert r_cache.status_code == 200
    assert "reclaimable_mb" in r_cache.json() and "buckets" in r_cache.json()

    orig_bk = _live_db().get_setting("brand_kit", {})
    sample_clip = _create_sample_mp4(tmp_path / "tr_edit_test.mp4", duration=2.5)
    up_vid_id = None
    try:
        r_bk = client.put(
            "/api/system/brand-kit",
            json={"channel_handle": "@PyTestStudio", "watermark_enabled": True, "accent_color": "#2DD4BF", "default_captions_lang": "auto"},
        )
        assert r_bk.status_code == 200
        assert r_bk.json()["brand_kit"]["channel_handle"] == "@PyTestStudio"
        assert r_bk.json()["brand_kit"]["watermark_enabled"] is True

        with sample_clip.open("rb") as fh:
            r_up = client.post("/api/library/import-upload", files={"file": ("tr_edit_test.mp4", fh, "video/mp4")}, data={"category": "raw"})
        assert r_up.status_code == 200
        up_vid_id = r_up.json()["id"]

        r_tr = client.put(
            f"/api/ai/transcript/{up_vid_id}",
            json={"segments": [{"id": 0, "start": 0.1, "end": 1.8, "text": "Python and AI demo"}]},
        )
        assert r_tr.status_code == 200
        body = r_tr.json()
        assert body["text"] == "Python and AI demo"
        assert len(body["segments"][0]["words"]) == 4
        assert Path(body["srt_path"]).exists()
    finally:
        _live_db().set_setting("brand_kit", orig_bk or {})
        if up_vid_id:
            client.request("DELETE", f"/api/library/videos/{up_vid_id}", json={"confirmed": True, "delete_file_from_disk": True})


def test_ai_smart_media_director_full_pipeline(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    from PIL import Image, ImageDraw
    from app.db.database import utc_now_iso
    from app.db.models import DirectorControls, RenderRequest
    from app.services.asset_intelligence import AssetIntelligenceService
    from app.services.media_director import MediaDirectorEngine

    ffmpeg = get_ffmpeg_exe()
    main_mp4 = _create_sample_mp4(tmp_path / "director_main.mp4", duration=6.0)
    broll_mp4 = _create_sample_mp4(tmp_path / "broll_laptop_coding.mp4", duration=3.0)

    sfx_wav = tmp_path / "whoosh_transition.wav"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=520:duration=0.8", "-ar", "44100", "-ac", "1", str(sfx_wav)],
        check=True, capture_output=True,
    )
    bgm_wav = tmp_path / "uplifting_chill_bgm.wav"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=5.0", "-ar", "44100", "-ac", "2", str(bgm_wav)],
        check=True, capture_output=True,
    )

    pip_png = tmp_path / "laptop_chart_card.png"
    im = Image.new("RGBA", (320, 200), (24, 34, 62, 230))
    ImageDraw.Draw(im).rectangle([20, 40, 280, 170], fill=(245, 158, 11, 255))
    im.save(pip_png, format="PNG")

    logo_png = tmp_path / "creator_brand_logo.png"
    lm = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
    ImageDraw.Draw(lm).ellipse([10, 10, 170, 170], fill=(56, 189, 248, 230))
    lm.save(logo_png, format="PNG")

    ref_jpg = tmp_path / "mood_reference.jpg"
    Image.new("RGB", (320, 180), (30, 80, 120)).save(ref_jpg, format="JPEG")

    safe_svg = tmp_path / "arrow_sticker.svg"
    safe_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="240" viewBox="0 0 240 240">'
        '<circle cx="120" cy="120" r="90" fill="#F59E0B" />'
        '<polygon points="100,70 170,120 100,170" fill="#FFFFFF" />'
        "</svg>",
        encoding="utf-8",
    )
    unsafe_svg = tmp_path / "evil.svg"
    unsafe_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', encoding="utf-8")

    # Seed library video + project inside isolated DB
    store = StorageService(db=db, storage_root=storage_root)
    vid = store.import_local_file(main_mp4, category="raw", copy_file=True)
    now = utc_now_iso()
    proj_id = "proj_director_test"
    db.create_project({
        "id": proj_id,
        "name": "Director Test Proj",
        "mode": "ai_assisted",
        "source_video_id": vid["id"],
        "width": 640,
        "height": 360,
        "fps": 24.0,
        "timeline": TimelineState(
            width=640, height=360, fps=24.0, aspect_ratio="16:9",
            clips=[TimelineClip(
                id="main_c1", track_id="v1", source_path=vid["file_path"], video_id=vid["id"],
                label="Main Dialogue", clip_type="video", source_start=0.0, source_end=5.5, timeline_start=0.0,
            )],
        ).model_dump(),
        "created_at": now,
        "updated_at": now,
    })

    svc = AssetIntelligenceService(db=db, storage_root=storage_root)

    # 1. Security validation rejects malicious SVG and invalid category combos
    with pytest.raises(ValueError):
        svc.ingest_uploaded_file(unsafe_svg, "evil.svg", category="overlay_sticker", storage_mode="temporary", project_id=proj_id)
    with pytest.raises(ValueError):
        svc.ingest_uploaded_file(sfx_wav, "whoosh.wav", category="broll_video", storage_mode="temporary", project_id=proj_id)

    # 2. Ingest all 7 categories (6 temp + 1 permanent logo)
    a_sfx = svc.ingest_uploaded_file(sfx_wav, "whoosh_transition.wav", category="sound_effect", storage_mode="temporary", project_id=proj_id, prefer_gemini=False)
    a_broll = svc.ingest_uploaded_file(broll_mp4, "broll_laptop_coding.mp4", category="broll_video", storage_mode="temporary", project_id=proj_id, prefer_gemini=False)
    a_pip = svc.ingest_uploaded_file(pip_png, "laptop_chart_card.png", category="pip_media", storage_mode="temporary", project_id=proj_id, prefer_gemini=False)
    a_sticker = svc.ingest_uploaded_file(safe_svg, "arrow_sticker.svg", category="overlay_sticker", storage_mode="temporary", project_id=proj_id, prefer_gemini=False)
    a_bgm = svc.ingest_uploaded_file(bgm_wav, "uplifting_chill_bgm.wav", category="bgm", storage_mode="temporary", project_id=proj_id, prefer_gemini=False)
    a_logo = svc.ingest_uploaded_file(logo_png, "creator_brand_logo.png", category="logo_brand", storage_mode="permanent", project_id=proj_id, prefer_gemini=False)
    a_ref = svc.ingest_uploaded_file(ref_jpg, "mood_reference.jpg", category="reference_visual", storage_mode="temporary", project_id=proj_id, prefer_gemini=False)

    assert a_sfx["analysis"]["sfx_purpose"] == "whoosh"
    assert a_broll["width"] > 0 and a_broll["duration"] > 2.0
    assert a_pip["has_alpha"] is True
    assert Path(a_sticker["preview_path"]).suffix.lower() == ".png" and Path(a_sticker["preview_path"]).exists()
    assert a_bgm["analysis"]["mood"] in ("calm_ambient", "uplifting", "cinematic", "energetic_drive", "focused_corporate")
    assert a_logo["storage_mode"] == "permanent" and a_ref["category"] == "reference_visual"

    # 3. Analyze video & generate placement plan (full_auto)
    fake_tr = {
        "text": "Look at this laptop coding screen with profit chart growth step by step",
        "segments": [
            {"id": 0, "start": 0.4, "end": 2.6, "text": "Look at this laptop coding screen"},
            {"id": 1, "start": 2.9, "end": 5.2, "text": "Here is profit chart growth reason"},
        ],
        "language": "en",
    }
    eng = MediaDirectorEngine(db=db)
    with patch("app.services.media_director.transcribe_video", return_value=fake_tr):
        plan = eng.build_placement_plan(
            project_id=proj_id,
            video_id=vid["id"],
            controls=DirectorControls(mode="full_auto", effect_intensity=0.7, broll_frequency=0.8, sfx_frequency=0.8, prefer_gemini=False),
        )

    assert len(plan["placements"]) >= 3
    for p in plan["placements"]:
        assert 0.1 <= p["confidence"] <= 1.0
        assert p["reason"] and isinstance(p["signal_breakdown"], dict)
    assert "score" in plan["qc_report"]

    # 4. Apply to timeline, render real multi-track FFmpeg output, and verify Global Undo
    applied = eng.apply_plan_to_timeline(plan["id"], apply_approved_only=True)
    assert applied["applied_clips_count"] >= 3
    proj_after = db.get_project(proj_id)
    assert any(c["id"].startswith("dir_") for c in proj_after["timeline"]["clips"])
    assert any(t["id"] == "a3_bgm" for t in proj_after["timeline"]["tracks"])

    out_dir = tmp_path / "director_out.mp4"
    tl_state = TimelineState(**proj_after["timeline"])
    render_res = render_timeline(tl_state, RenderRequest(project_id=proj_id, resolution="1080p", quality="fast", burn_subtitles=False), out_dir)
    out_probe = probe_media(Path(render_res["output_path"]))
    assert out_probe.get("duration", 0.0) >= 4.5 and out_probe.get("has_audio") is True

    reverted = eng.undo_director_apply(proj_id, plan["id"])
    assert reverted["reverted"] is True
    assert not any(c["id"].startswith("dir_") for c in db.get_project(proj_id)["timeline"]["clips"])

    # 5. Cleanup temporary assets removes temp copies only — permanent logo & external originals stay untouched!
    cleanup_res = svc.cleanup_temporary_project_assets(proj_id)
    assert cleanup_res["removed_count"] == 6
    assert db.get_custom_asset(a_logo["id"]) is not None
    assert Path(a_logo["file_path"]).exists()
    assert sfx_wav.exists() and broll_mp4.exists() and safe_svg.exists()

    # 6. Verify FastAPI /api/director REST endpoints cleanly against isolated DB & storage
    client = TestClient(app)
    with (
        patch("app.api.director.get_db", return_value=db),
        patch("app.api.director.AssetIntelligenceService", return_value=svc),
        patch("app.api.director.MediaDirectorEngine", return_value=eng),
    ):
        with pip_png.open("rb") as fh:
            r_up = client.post(
                "/api/director/assets/upload",
                files=[("files", ("pip_api_card.png", fh, "image/png"))],
                data={"category": "pip_media", "storage_mode": "temporary", "project_id": proj_id, "prefer_gemini": "false"},
            )
        assert r_up.status_code == 200, r_up.text
        up_asset = r_up.json()["assets"][0]

        assert client.get(f"/api/director/assets/{up_asset['id']}/preview").status_code == 200
        r_pat = client.patch(
            f"/api/director/assets/{up_asset['id']}",
            json={"description": "Updated API chart card", "tags": ["chart", "finance"]},
        )
        assert r_pat.status_code == 200
        assert r_pat.json()["asset"]["description"] == "Updated API chart card"

        with sfx_wav.open("rb") as fh2:
            r_rep = client.post(
                "/api/director/assets/upload",
                files=[("files", ("whoosh_api.wav", fh2, "audio/wav"))],
                data={"category": "sound_effect", "storage_mode": "temporary", "project_id": proj_id, "prefer_gemini": "false"},
            )
            assert r_rep.status_code == 200

        r_man = client.post(
            f"/api/director/plans/{plan['id']}/placements/manual",
            json={"project_id": proj_id, "asset_id": up_asset["id"], "start_time": 1.2, "pip_layout": "card"},
        )
        assert r_man.status_code == 200
        plc_id = r_man.json()["placement"]["id"]

        r_plc_patch = client.patch(
            f"/api/director/plans/{plan['id']}/placements/{plc_id}",
            json={"opacity": 0.9, "approved": True},
        )
        assert r_plc_patch.status_code == 200
        assert client.post(f"/api/director/plans/{plan['id']}/qc").status_code == 200
        assert client.post(f"/api/director/projects/{proj_id}/cleanup-temp").json()["removed_count"] >= 2


def test_v3_studio_modules_end_to_end(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    from app.db.database import utc_now_iso
    from app.db.models import (
        CreativeDirectorRunRequest,
        ExplainerGraphicItem,
        ExplainerGraphicSpec,
        SpeechAnalyzeRequest,
        VoiceFxSettings,
    )
    from app.services.batch_engine import BatchProductionService
    from app.services.creative_director import (
        BrandKitManager,
        CreativeDirectorEngine,
        FinalCreativeReviewService,
        MultiPlatformAdapter,
        ProjectVersionService,
    )
    from app.services.motion_graphics import render_explainer_graphic, suggest_explainer_graphics_from_transcript
    from app.services.multicam_engine import MultiCamService
    from app.services.speech_editor import SpeechEditorService
    from app.services.storyboard_engine import StoryboardService
    from app.services.style_analyzer import compare_and_match_shots
    from app.services.transcription import parse_srt_or_vtt, translate_transcript_segments, write_vtt
    from app.services.voice_studio import VoiceStudioService

    ffmpeg = get_ffmpeg_exe()
    cam1_mp4 = _create_sample_mp4(tmp_path / "cam1_master.mp4", duration=6.0)
    cam2_mp4 = _create_sample_mp4(tmp_path / "cam2_side.mp4", duration=6.0)
    vo_wav = tmp_path / "vo_clip.wav"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=1.5", "-ar", "44100", "-ac", "1", str(vo_wav)],
        check=True, capture_output=True,
    )

    store = StorageService(db=db, storage_root=storage_root)
    vid1 = store.import_local_file(cam1_mp4, category="raw", copy_file=True)
    vid2 = store.import_local_file(cam2_mp4, category="reference", copy_file=True)

    tr_file = paths["Subtitles"] / f"{vid1['id']}.transcript.json"
    tr_payload = {
        "language": "en",
        "text": "Stop making this 40 percent mistake in Python step 1 start clean",
        "segments": [
            {
                "id": 0, "start": 0.2, "end": 2.2, "text": "Stop um making this 40 percent mistake",
                "words": [
                    {"word": "Stop", "start": 0.2, "end": 0.6},
                    {"word": "um", "start": 0.7, "end": 0.95},
                    {"word": "making", "start": 1.0, "end": 1.4},
                    {"word": "this", "start": 1.45, "end": 1.65},
                    {"word": "40", "start": 1.7, "end": 1.9},
                    {"word": "percent", "start": 1.95, "end": 2.2},
                ],
            },
            {
                "id": 1, "start": 3.5, "end": 5.4, "text": "Step 1 build 85 percent cleaner video",
                "words": [
                    {"word": "Step", "start": 3.5, "end": 3.8},
                    {"word": "1", "start": 3.85, "end": 4.0},
                    {"word": "build", "start": 4.1, "end": 4.4},
                    {"word": "85", "start": 4.5, "end": 4.8},
                    {"word": "percent", "start": 4.85, "end": 5.1},
                    {"word": "video", "start": 5.15, "end": 5.4},
                ],
            },
        ],
    }
    tr_file.write_text(json.dumps(tr_payload), encoding="utf-8")
    db.update_video_fields(vid1["id"], transcript_path=str(tr_file))
    vid1 = db.get_video(vid1["id"])

    now = utc_now_iso()
    proj_id = "proj_v3_test"
    db.create_project({
        "id": proj_id,
        "name": "V3 Studio Master",
        "mode": "ai_assisted",
        "source_video_id": vid1["id"],
        "width": 640,
        "height": 360,
        "fps": 24.0,
        "timeline": TimelineState(
            width=640, height=360, fps=24.0, aspect_ratio="16:9",
            clips=[TimelineClip(
                id="v3_main", track_id="v1", source_path=vid1["file_path"], video_id=vid1["id"],
                label="Main Track", clip_type="video", source_start=0.0, source_end=5.8, timeline_start=0.0,
            )],
        ).model_dump(),
        "created_at": now,
        "updated_at": now,
    })

    # Module 1 & 2 & 7 & 13 & 16: Creative Director + Storyboard + Graphics + Final QC + Creative Review
    cd = CreativeDirectorEngine(db=db).direct_project(
        CreativeDirectorRunRequest(
            project_id=proj_id, video_id=vid1["id"],
            prompt="Make this a fast cinematic YouTube video with dynamic zoom and explainer charts",
            auto_apply=True, prefer_gemini=False,
        )
    )
    assert cd["status"] == "applied"
    assert cd["storyboard"]["scene_count"] >= 1
    assert cd["review"]["technical_metrics"]["technical_score"] >= 50

    # Module 2 Manual Reorder
    sb = cd["storyboard"]
    order = list(reversed([s["scene_id"] for s in sb["scenes"]]))
    sb_res = StoryboardService(db=db).apply_scene_order_to_timeline(proj_id, sb["scenes"], order)
    assert sb_res["scene_count"] == len(order)

    # Module 3 Multi-Camera FFT Sync & Switch
    mc = MultiCamService(db=db).analyze_cameras(proj_id, [vid1["id"], vid2["id"]], min_switch_sec=2.5)
    assert len(mc["cameras"]) == 2 and len(mc["switches"]) >= 1
    mc_applied = MultiCamService(db=db).apply_multicam_to_timeline(proj_id, mc["cameras"], mc["switches"])
    assert mc_applied["cuts_applied"] >= 1

    # Module 4 Speech & Silence Editor
    sp_ana = SpeechEditorService(db=db).analyze_dialogue(
        SpeechAnalyzeRequest(project_id=proj_id, video_id=vid1["id"], min_pause_sec=0.8, cut_sensitivity=0.65)
    )
    assert any(c["kind"] == "filler_word" for c in sp_ana["cuts"])
    sp_res = SpeechEditorService(db=db).apply_speech_cuts(proj_id, sp_ana["cuts"], add_jump_cut_zoom=True)
    assert sp_res["v1_clips_count"] >= 1

    # Module 6 Voice Studio A/B Preview + FX + Voiceover attachment
    vs = VoiceStudioService(db=db)
    vfx = VoiceFxSettings(preset="studio_podcast", noise_reduction=0.6, eq_presence_db=2.5, compression_ratio=3.0)
    ab = vs.render_ab_preview(vid1["id"], vfx, start_sec=0.0, duration_sec=3.0)
    assert Path(ab["before_path"]).exists() and Path(ab["after_path"]).exists()
    vs.apply_voice_fx_to_project(proj_id, vfx)
    vo_res = vs.attach_voiceover_to_project(proj_id, vo_wav, "narration.wav", timeline_start=0.5)
    assert vo_res["clip"]["track_id"] == "a4_vo"

    # Module 7 Explainer Graphics
    sug = suggest_explainer_graphics_from_transcript(tr_payload["segments"])
    assert len(sug) >= 1
    gfx_png = tmp_path / "pie_test.png"
    render_explainer_graphic(
        ExplainerGraphicSpec(
            template="pie_chart", title="Split",
            items=[ExplainerGraphicItem(label="SIP", value=70), ExplainerGraphicItem(label="Cash", value=30)],
        ),
        gfx_png,
    )
    assert gfx_png.exists() and gfx_png.stat().st_size > 5000

    # Module 8 Shot Matching
    sm = compare_and_match_shots(db, proj_id, vid2["id"], match_strength=0.6, protect_skin_tones=True, apply_to_timeline=True)
    assert "adjustments" in sm["comparison"]

    # Module 9 Multilingual VTT/SRT + Dubbing Consent check
    vtt_out = tmp_path / "caps.vtt"
    write_vtt(tr_payload["segments"], vtt_out)
    parsed_vtt = parse_srt_or_vtt(vtt_out.read_text(encoding="utf-8"))
    assert len(parsed_vtt) == 2
    trans_segs, _ = translate_transcript_segments(tr_payload["segments"], "en", prefer_gemini=False)
    assert len(trans_segs) == 2

    # Module 10 Smart Proxy + Disk Resources
    px = store.generate_smart_proxy_file(vid1["id"], resolution="360p")
    assert Path(px["proxy_path"]).exists()
    assert store.get_system_resources()["disk_free_gb"] >= 0.0

    # Module 11 Versions & Module 14 Brand Kits & Module 12 Multi-Platform
    pvs = ProjectVersionService(db=db)
    s1 = pvs.create_snapshot(proj_id, "Version A")
    db.upsert_brand_kit({
        "id": "bk_v3_test", "name": "Test Brand", "channel_handle": "@V3Test",
        "watermark_enabled": False, "subtitle_template": "word_pop", "cta_text": "Watch Next!",
        "is_default": True, "created_at": now, "updated_at": now,
    })
    BrandKitManager(db=db).apply_to_project(proj_id, "bk_v3_test")
    s2 = pvs.create_snapshot(proj_id, "Version B")
    diff = pvs.compare_versions(s1["id"], s2["id"])
    assert len(diff["added_clips"]) >= 1
    pvs.restore_version(proj_id, s1["id"])
    bundle = pvs.export_portable_bundle(proj_id)
    assert bundle["format"] == "creator_studio_portable_v3"

    adapt = MultiPlatformAdapter(db=db).adapt_project(proj_id, ["youtube_landscape_16_9", "youtube_shorts_9_16", "square_1_1"], create_child_projects=True)
    assert len(adapt["adaptations"]) == 3

    # Module 13/16 QC Proposed Fixes + Real Voice FX FFmpeg Timeline Render
    proj_cur = db.get_project(proj_id)
    tl_render = TimelineState(**proj_cur["timeline"])
    out_v3 = tmp_path / "v3_master_render.mp4"
    r_v3 = render_timeline(tl_render, RenderRequest(project_id=proj_id, resolution="1080p", quality="fast", burn_subtitles=False), out_v3)
    p_v3 = probe_media(Path(r_v3["output_path"]))
    assert p_v3.get("duration", 0.0) >= 2.0 and p_v3.get("has_audio") is True

    rev = FinalCreativeReviewService(db=db).run_review(proj_id, vid1["id"])
    assert rev["technical_metrics"]["technical_score"] >= 40

    # API consent gate test on Dub Attach (must return 403 when consent=False!)
    client = TestClient(app)
    with patch("app.api.studio_v3.get_db", return_value=db):
        with vo_wav.open("rb") as fh_dub:
            r_deny = client.post(
                "/api/studio/subtitles/dub-attach",
                files={"file": ("dub.wav", fh_dub, "audio/wav")},
                data={"project_id": proj_id, "language_label": "Hindi", "voice_owner_consent": "false"},
            )
            assert r_deny.status_code == 403

    # Module 15 Batch Queue smoke check
    bs = BatchProductionService(db=db)
    b_rec = bs.create_and_start_batch("Test SEO Batch", "thumbnail_seo", [{"video_id": vid1["id"]}])
    assert b_rec["id"].startswith("batch_")


def test_rescan_prune_deleted_and_long_multiclip_batched_render(isolated_env, tmp_path: Path):
    storage_root, paths, db, _ = isolated_env
    from app.services.auto_editor_ai import apply_pro_retention_polish

    sample = _create_sample_mp4(tmp_path / "full_long_sim.mp4", duration=6.0)
    store = StorageService(db=db, storage_root=storage_root)
    vid = store.import_local_file(sample, category="raw", copy_file=True)
    assert len(db.list_videos(include_missing=False)) == 1

    # Delete file from managed disk folder and rescan -> must prune deleted video cleanly!
    Path(vid["file_path"]).unlink()
    scan = store.scan_library(prune_missing=True)
    assert scan["pruned_count"] == 1
    assert scan["scanned_count"] == 0
    assert len(db.list_videos(include_missing=True)) == 0

    # Re-create & verify non-overlapping polish + batched >8-clip FFmpeg render path
    vid2 = store.import_local_file(sample, category="raw", copy_file=True)
    clips = [
        TimelineClip(
            id=f"c_{i}", track_id="v1", source_path=vid2["file_path"], video_id=vid2["id"],
            label=f"Seg {i}", clip_type="video",
            source_start=round(max(0.0, i * 0.5 - (0.15 if i > 0 else 0.0)), 2),
            source_end=round(min(6.0, (i + 1) * 0.5), 2),
            timeline_start=round(i * 0.5, 2),
            zoom_effect=("punch_in" if i % 2 == 0 else "zoom_out"),
        )
        for i in range(10)
    ]
    tl = TimelineState(width=640, height=360, fps=24.0, aspect_ratio="16:9", clips=clips)
    polished = apply_pro_retention_polish(tl, transcript_segments=[{"start": i * 0.5, "end": (i + 1) * 0.5, "text": f"Word {i}"} for i in range(10)], storage_root=storage_root, enable_internet_broll=False)
    v1_pol = sorted([c for c in polished.clips if c.clip_type == "video" and c.track_id == "v1"], key=lambda x: x.timeline_start)
    assert all(b.source_start >= a.source_end - 0.01 for a, b in zip(v1_pol, v1_pol[1:]))

    # Force 10 v1 clips through batched chunk renderer (>8 threshold)
    ten_tl = TimelineState(
        width=640, height=360, fps=24.0, aspect_ratio="16:9",
        clips=[
            TimelineClip(
                id=f"b_{i}", track_id="v1", source_path=vid2["file_path"], video_id=vid2["id"],
                label=f"Beat {i}", clip_type="video",
                source_start=round(i * 0.5, 2), source_end=round((i + 1) * 0.5, 2),
                timeline_start=round(i * 0.5, 2),
                zoom_effect=("subtle" if i % 2 == 0 else "none"),
            )
            for i in range(10)
        ],
    )
    out_batched = tmp_path / "batched_out.mp4"
    res = render_timeline(ten_tl, RenderRequest(project_id="p_batch", resolution="1080p", quality="fast", burn_subtitles=False), out_batched)
    p = probe_media(Path(res["output_path"]))
    assert p.get("duration", 0.0) >= 4.5 and p.get("has_audio") is True
    assert not list(tmp_path.glob("_v1_batch_*"))


def test_master_agent_control_center_and_tools(isolated_env, tmp_path: Path, monkeypatch):
    storage_root, paths, db, secrets = isolated_env
    from app.db.models import (
        AgentProfileSaveRequest,
        ToolActionRequest,
        ToolSelectRequest,
        WorkflowNodeApprovalRequest,
        WorkflowPlanRequest,
    )
    from app.services.master_orchestrator import MasterOrchestratorService, recover_interrupted_workflows
    from app.services.tool_registry import ToolRegistryService

    # Isolate FastAPI endpoints onto tmp_path DB/storage
    monkeypatch.setattr("app.config.DEFAULT_STORAGE_ROOT", storage_root)
    monkeypatch.setattr("app.services.tool_registry.DEFAULT_STORAGE_ROOT", storage_root)
    monkeypatch.setattr("app.services.tool_registry.get_db", lambda: db)
    monkeypatch.setattr("app.services.master_orchestrator.get_db", lambda: db)
    monkeypatch.setattr("app.services.master_orchestrator.DEFAULT_STORAGE_ROOT", storage_root)
    monkeypatch.setattr("app.services.auto_editor_ai.DEFAULT_STORAGE_ROOT", storage_root)
    monkeypatch.setattr("app.api.youtube.YouTubeUploadService", lambda: YouTubeUploadService(db=db, secrets=secrets))

    client = TestClient(app)

    # 1. Hardware Detection Verification
    hw_resp = client.get("/api/control-center/hardware")
    assert hw_resp.status_code == 200
    hw = hw_resp.json()
    assert hw["cpu"]["physical_cores"] >= 1
    assert hw["ram"]["total_gb"] >= 1.0
    assert "cuda_available" in hw
    assert "low_disk_warning" in hw["disk"]
    assert hw["recommendations"]["proxy_resolution"] in {"360p", "480p", "720p"}
    assert hw["recommendations"]["max_concurrent_agents"] >= 1
    assert hw["recommendations"]["render_settings"]["encoder"]

    # 2. Tool Registry Truthfulness (all 26 tools, never fake-installed) & Consent Gate
    tools_resp = client.get("/api/control-center/tools?refresh=true")
    assert tools_resp.status_code == 200
    tools_data = tools_resp.json()
    assert tools_data["total"] >= 26
    by_id = tools_data["by_id"]
    for core_tid in ("ffmpeg", "ffprobe", "opencv", "faster_whisper", "scenedetect", "yt_dlp", "youtube_data_api", "html_css_compositor"):
        assert by_id[core_tid]["installed"] is True, f"Core tool {core_tid} should be detected as installed"
    assert by_id["video2x"]["installed"] is False
    assert by_id["rife"]["installed"] is False

    # Mutating tool action MUST return 403 without explicit_confirm=True
    denied = client.post("/api/control-center/tools/moviepy/action", json={"action": "install", "explicit_confirm": False})
    assert denied.status_code == 403

    # Read-only verify works safely without confirm
    ver = client.post("/api/control-center/tools/ffmpeg/action", json={"action": "verify", "explicit_confirm": False})
    assert ver.status_code == 200
    assert ver.json()["status"] == "ok"

    # 3. Intelligent Tool Selection + Manual Override
    sel_resp = client.post(
        "/api/control-center/tools/select",
        json=ToolSelectRequest(
            require_subtitles=True,
            require_scene_detect=True,
            require_cutting_render=True,
            require_motion_graphics=True,
            manual_overrides={"scene_detection": "opencv"},
        ).model_dump(),
    )
    assert sel_resp.status_code == 200
    sel = sel_resp.json()["selected"]
    assert sel["transcription"]["tool_id"] in ("faster_whisper", "whisperx", "openai_whisper")
    assert sel["scene_detection"]["tool_id"] == "opencv"
    assert sel["cutting_render"]["tool_id"] == "ffmpeg"

    # 4. AI Model Manager + Free-Tier / Gemini Quota Exhaustion Fallback Verification
    gem = GeminiService(db=db, secrets=secrets)
    gem.update_settings(api_key="AIzaSyFakeControlKey", enabled=True, selected_model="gemini-3.5-flash-lite")
    models_ok = client.get("/api/control-center/models").json()
    assert models_ok["never_paid"] is True
    assert models_ok["active_reasoning_engine"] == "gemini_free_tier"
    # Simulate quota exhaustion -> automatically degrades cleanly without paid billing!
    cfg = db.get_setting("gemini", {}) or {}
    cfg["quota_exhausted"] = True
    cfg["quota_exhausted_reason"] = "Simulated free-tier 429 RPM limit"
    db.set_setting("gemini", cfg)
    models_fallback = client.get("/api/control-center/models").json()
    assert models_fallback["active_reasoning_engine"] in ("ollama_local", "local_deterministic_rules")
    assert models_fallback["gemini"]["quota_exhausted"] is True

    # 5. Specialist Agents (16) & Agent Profiles (9 built-in + custom create/delete protection)
    agents_list = client.get("/api/control-center/agents").json()["agents"]
    assert len(agents_list) == 16
    profs = client.get("/api/control-center/profiles").json()["profiles"]
    assert len(profs) >= 9
    custom_p = client.post(
        "/api/control-center/profiles",
        json=AgentProfileSaveRequest(
            name="Test Quick Profile",
            description="Minimal test preset",
            enabled_agents=["ai_project_manager", "video_analyst", "smart_cutting_agent", "rendering_agent"],
            render_prefs={"resolution": "1080p"},
        ).model_dump(),
    ).json()["profile"]
    assert custom_p["name"] == "Test Quick Profile"
    # Cannot delete built-in profile
    assert client.delete("/api/control-center/profiles/prof_yt_pro").status_code == 400
    # Can delete custom profile
    assert client.delete(f"/api/control-center/profiles/{custom_p['id']}").status_code == 200

    # Import real sample video once into isolated library for DAG executions
    sample = _create_sample_mp4(tmp_path / "control_center_src.mp4", duration=4.0)
    store = StorageService(db=db, storage_root=storage_root)
    vid = store.import_local_file(sample, category="raw", copy_file=True)

    # Seed realistic Hinglish/KPI transcript JSON on vid so transcription, broll, motion_graphics & shorts agents all do real work!
    tr_seed = {
        "language": "en",
        "segments": [
            {"start": 0.2, "end": 1.8, "text": "Step 1 grow 250% faster with AI editing workflow.", "words": [{"word": "Step", "start": 0.2, "end": 0.6}, {"word": "AI", "start": 1.0, "end": 1.5}]},
            {"start": 2.0, "end": 3.8, "text": "Why smart creators invest 10000 rupees into SIP monthly.", "words": [{"word": "SIP", "start": 2.6, "end": 3.2}]},
        ],
    }
    tr_file = paths["Subtitles"] / f"{vid['id']}.transcript.json"
    tr_file.write_text(json.dumps(tr_seed), encoding="utf-8")
    db.update_video_fields(vid["id"], transcript_path=str(tr_file))

    # 6. Auto Pilot DAG Execution exercising ALL 15 Active Specialist Agents (exact Live DAG Visualizer set!) -> 1080p render
    from app.services.master_orchestrator import ALL_AGENTS_EXCEPT_PUBLISH
    orch = MasterOrchestratorService(db=db)
    wf_auto = orch.create_workflow_plan(
        WorkflowPlanRequest(
            video_id=vid["id"],
            mode="auto_pilot",
            prompt="Edit cleanly with zoom cues, B-roll overlays, SFX transitions, motion graphics, color grade, thumbnail, shorts, QC, and fast 1080p export.",
            enabled_agents=list(ALL_AGENTS_EXCEPT_PUBLISH),
            render_prefs={"resolution": "1080p", "burn_subtitles": True, "use_hardware_accel": False},
            resource_limits={"max_concurrent_tasks": 3, "max_retries": 1, "prefer_gpu": False},
            auto_start=True,
        )
    )
    deadline = time.monotonic() + 90.0
    while time.monotonic() < deadline:
        cur = orch.get_workflow(wf_auto["id"])
        if cur["status"] in ("completed", "failed", "cancelled"):
            wf_auto = cur
            break
        time.sleep(0.3)
    assert wf_auto["status"] == "completed", f"Auto pilot (ALL 15 agents) failed: {wf_auto.get('logs')}"
    completed_ids = {n["id"] for n in wf_auto["nodes"] if n["status"] == "completed"}
    assert set(ALL_AGENTS_EXCEPT_PUBLISH).issubset(completed_ids), f"Missing completed agents: {set(ALL_AGENTS_EXCEPT_PUBLISH) - completed_ids}"
    out_meta = next(n["outputs"] for n in wf_auto["nodes"] if n["id"] == "rendering_agent")
    assert Path(out_meta["output_path"]).exists()
    out_probe = probe_media(Path(out_meta["output_path"]))
    assert out_probe["width"] == 1920 and out_probe["height"] == 1080
    assert out_probe["duration"] > 1.0 and out_probe["has_audio"] is True

    # 7. Hybrid Mode: stops at approval checkpoint -> approve -> completes 2K render
    wf_hyb = client.post(
        "/api/control-center/workflows/plan",
        json=WorkflowPlanRequest(
            video_id=vid["id"],
            mode="hybrid",
            enabled_agents=["ai_project_manager", "smart_cutting_agent", "quality_inspector_agent", "rendering_agent"],
            render_prefs={"resolution": "2K", "burn_subtitles": False, "use_hardware_accel": False},
            auto_start=False,
        ).model_dump(),
    ).json()["workflow"]
    assert wf_hyb["status"] == "waiting_for_approval"
    # Approve ONLY pre-render nodes first so it runs cleanly up to rendering_agent approval checkpoint!
    wf_hyb_mid = client.post(
        f"/api/control-center/workflows/{wf_hyb['id']}/approve",
        json={"approved_node_ids": ["ai_project_manager", "smart_cutting_agent", "quality_inspector_agent"]},
    ).json()["workflow"]
    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        cur = orch.get_workflow(wf_hyb_mid["id"])
        if cur["status"] in ("waiting_for_approval", "completed", "failed"):
            wf_hyb_mid = cur
            break
        time.sleep(0.25)
    assert wf_hyb_mid["status"] == "waiting_for_approval"
    render_node = next(n for n in wf_hyb_mid["nodes"] if n["id"] == "rendering_agent")
    assert render_node["status"] == "waiting_for_approval"

    # Now approve rendering_agent -> finishes 2K (2560x1440) export cleanly!
    client.post(f"/api/control-center/workflows/{wf_hyb['id']}/approve", json={"auto_render": True})
    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        cur = orch.get_workflow(wf_hyb["id"])
        if cur["status"] in ("completed", "failed"):
            wf_hyb_done = cur
            break
        time.sleep(0.25)
    assert wf_hyb_done["status"] == "completed"
    out_2k = next(n["outputs"]["output_path"] for n in wf_hyb_done["nodes"] if n["id"] == "rendering_agent")
    probe_2k = probe_media(Path(out_2k))
    assert probe_2k["width"] == 2560 and probe_2k["height"] == 1440

    # 8. Manual Control: Transient failure auto-retry recovery + Manual Pause/Resume + Crash recovery
    wf_man = orch.create_workflow_plan(
        WorkflowPlanRequest(
            video_id=vid["id"],
            mode="manual_control",
            enabled_agents=["ai_project_manager", "video_analyst"],
            resource_limits={"max_concurrent_tasks": 1, "max_retries": 1},
            auto_start=False,
        )
    )
    orch.start_workflow(wf_man["id"], fault_inject_once={"video_analyst"})
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        cur = orch.get_workflow(wf_man["id"])
        if cur["status"] in ("completed", "failed"):
            wf_man = cur
            break
        time.sleep(0.2)
    assert wf_man["status"] == "completed"
    assert next(n["retries"] for n in wf_man["nodes"] if n["id"] == "video_analyst") == 1

    # Pause/Resume + Crash recovery simulation
    wf_p = orch.create_workflow_plan(
        WorkflowPlanRequest(video_id=vid["id"], mode="manual_control", enabled_agents=["ai_project_manager"], auto_start=False)
    )
    wf_p["status"] = "running"
    wf_p["nodes"][0]["status"] = "running"
    db.save_agent_workflow(wf_p)
    assert recover_interrupted_workflows(db) == 1
    assert orch.get_workflow(wf_p["id"])["status"] == "paused"

    # 9. YouTube Playlists Endpoint + Private-First Playlist Attachment Mock
    class _MockYTClient:
        def playlists(self):
            class _PL:
                def list(self, **kwargs):
                    class _Ex:
                        def execute(self):
                            return {"items": [{"id": "PL_TEST_123", "snippet": {"title": "AI Edits"}, "contentDetails": {"itemCount": 4}}]}
                    return _Ex()
            return _PL()

        def videos(self):
            class _V:
                def insert(self, **kwargs):
                    class _Req:
                        def next_chunk(self):
                            return None, {"id": "YT_VID_999"}
                    return _Req()
            return _V()

        def playlistItems(self):
            self.playlist_inserted = []
            outer = self
            class _PI:
                def insert(self, **kwargs):
                    outer.playlist_inserted.append(kwargs["body"])
                    class _Ex:
                        def execute(self):
                            return {"id": "PLI_1"}
                    return _Ex()
            return _PI()

        def thumbnails(self):
            class _Th:
                def set(self, **kwargs):
                    class _Ex:
                        def execute(self):
                            return {}
                    return _Ex()
            return _Th()

    mock_yt = _MockYTClient()
    with patch("app.services.youtube_upload.build", return_value=mock_yt), patch.object(
        YouTubeUploadService, "_get_credentials", return_value=object()
    ):
        pls_res = client.get("/api/youtube/playlists")
        assert pls_res.status_code == 200
        assert pls_res.json()["playlists"][0]["id"] == "PL_TEST_123"

        up_res = YouTubeUploadService(db=db, secrets=secrets).upload_video(
            YouTubeUploadRequest(
                video_id=vid["id"],
                title="Private Test Upload",
                description="Control Center test",
                privacy_status="private",
                playlist_id="PL_TEST_123",
                explicit_confirm=True,
            )
        )
        assert up_res["status"] == "uploaded_private"
        assert up_res["playlist_id"] == "PL_TEST_123"
        assert mock_yt.playlist_inserted[0]["snippet"]["playlistId"] == "PL_TEST_123"


def test_project_rename_delete_and_sfx_stream(isolated_env) -> None:
    """Verify PATCH/DELETE project endpoints and audio asset streaming for timeline SFX auditioning."""
    import app.api.projects as proj_api

    storage_root, _, db, _ = isolated_env
    client = TestClient(app)

    with patch.object(proj_api, "get_db", return_value=db), patch.object(proj_api, "DEFAULT_STORAGE_ROOT", storage_root):
        created = client.post("/api/projects", json={"name": "Original Cut", "mode": "manual"}).json()
        pid = created["id"]

        renamed = client.patch(f"/api/projects/{pid}", json={"name": "Studio Cut V2"})
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Studio Cut V2"

        # Verify SFX pack WAV can stream cleanly from storage root
        sfx_pack = client.get("/api/projects/sfx-pack").json()["sfx"]
        assert len(sfx_pack) > 0
        wav_path = sfx_pack[0]["path"]
        aud = client.get("/api/projects/broll-asset", params={"path": wav_path})
        assert aud.status_code == 200
        assert len(aud.content) > 100

        deleted = client.delete(f"/api/projects/{pid}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert client.get(f"/api/projects/{pid}").status_code == 404


def test_vertical_916_dynamic_tracks_youtube_and_obs_bridge(isolated_env, tmp_path: Path) -> None:
    """Verify 9:16 cover export, unlimited dynamic timeline tracks, YouTube OAuth PKCE persistence, and OBS Live Shorts bridge."""
    from PIL import Image, ImageDraw
    import app.api.obs as obs_api
    import app.api.projects as proj_api
    from app.db.models import build_pro_director_tracks
    from app.services.obs_bridge import ObsBridgeService
    from app.services.youtube_upload import _PENDING_OAUTH_FLOWS

    storage_root, paths, db, secrets = isolated_env
    src_mp4 = _create_sample_mp4(tmp_path / "landscape_source_916.mp4", duration=4.5)
    vid = StorageService(db=db, storage_root=storage_root).import_local_file(
        src_mp4, category="raw", title="Landscape For 916", copy_file=False
    )

    overlay_png = tmp_path / "dyn_overlay_card.png"
    img = Image.new("RGBA", (360, 200), (24, 34, 68, 225))
    draw = ImageDraw.Draw(img)
    draw.rectangle([8, 8, 352, 192], outline=(99, 102, 241, 255), width=4)
    img.save(overlay_png)

    sfx_wav = tmp_path / "dyn_sfx_whoosh.wav"
    subprocess.run(
        [get_ffmpeg_exe(), "-y", "-f", "lavfi", "-i", "sine=frequency=660:duration=0.6", "-ar", "44100", "-ac", "1", str(sfx_wav)],
        check=True,
        capture_output=True,
    )

    # 1. POST /api/projects preserves explicit 9:16 vertical aspect even with landscape source video
    client = TestClient(app)
    with patch.object(proj_api, "get_db", return_value=db), patch.object(proj_api, "DEFAULT_STORAGE_ROOT", storage_root):
        r_proj = client.post(
            "/api/projects",
            json={"name": "Vertical 916 Cut", "mode": "manual", "source_video_id": vid["id"], "aspect_ratio": "9:16"},
        )
        assert r_proj.status_code == 200
        proj = r_proj.json()
        assert proj["width"] == 1080 and proj["height"] == 1920
        assert proj["timeline"]["aspect_ratio"] == "9:16"

    # 2. Add unlimited dynamic tracks (extra B-Roll v2_2, extra PIP v3_pip_2, extra SFX a2_2) & render 9:16
    tracks = list(build_pro_director_tracks()) + [
        {"id": "v2_2", "name": "B-Roll 2", "kind": "video", "role": "broll", "muted": False, "locked": False},
        {"id": "v3_pip_2", "name": "PIP / Overlay 2", "kind": "video", "role": "pip", "muted": False, "locked": False},
        {"id": "a2_2", "name": "Audio / SFX 2", "kind": "audio", "role": "sfx", "muted": False, "locked": False},
    ]
    tl = TimelineState(
        project_id=proj["id"],
        name=proj["name"],
        aspect_ratio="9:16",
        width=1080,
        height=1920,
        tracks=tracks,
        clips=[
            TimelineClip(
                id="v_main_1",
                track_id="v1",
                clip_type="video",
                source_path=vid["file_path"],
                video_id=vid["id"],
                source_start=0.0,
                source_end=3.0,
                timeline_start=0.0,
            ),
            TimelineClip(
                id="dyn_broll_2",
                track_id="v2_2",
                clip_type="broll",
                source_path=str(overlay_png),
                source_start=0.0,
                source_end=1.4,
                timeline_start=0.3,
                text_overlay={"overlay_w_ratio": 0.45, "overlay_x": "round((W-w)/2)", "overlay_y": "round(H*0.18)"},
            ),
            TimelineClip(
                id="dyn_pip_2",
                track_id="v3_pip_2",
                clip_type="pip",
                source_path=str(overlay_png),
                source_start=0.0,
                source_end=1.2,
                timeline_start=1.1,
                text_overlay={"overlay_w_ratio": 0.35, "overlay_x": "round(W-w-W*0.05)", "overlay_y": "round(H*0.62)"},
            ),
            TimelineClip(
                id="dyn_sfx_2",
                track_id="a2_2",
                clip_type="audio",
                source_path=str(sfx_wav),
                source_start=0.0,
                source_end=0.6,
                timeline_start=0.5,
                volume=0.65,
            ),
        ],
    )
    out_916 = paths["Exports"] / "dynamic_916_render.mp4"
    res_916 = render_timeline(tl, RenderRequest(project_id=proj["id"], resolution="shorts_1080p", use_hardware_accel=False), out_916)
    assert out_916.exists() and res_916["duration_seconds"] >= 2.5
    p916 = probe_media(out_916)
    assert p916["width"] == 1080 and p916["height"] == 1920 and p916["has_audio"] is True

    # 3. YouTube OAuth PKCE state persists across separate YouTubeUploadService instances
    fake_secrets = json.dumps(
        {
            "installed": {
                "client_id": "test-client-id.apps.googleusercontent.com",
                "client_secret": "test-client-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://127.0.0.1:3000/api/youtube/oauth/callback"],
            }
        }
    )

    class _FakeCreds:
        def to_json(self) -> str:
            return json.dumps({"token": "tok_pkce_ok", "refresh_token": "ref_ok"})

    class _FakeFlow:
        def __init__(self) -> None:
            self.code_verifier = "pkce_verifier_saved"
            self.credentials = _FakeCreds()
            self.fetched_code = None

        def authorization_url(self, **kwargs):
            return "https://accounts.google.com/o/oauth2/v2/auth?state=pkce_state_1", "pkce_state_1"

        def fetch_token(self, code: str):
            self.fetched_code = code

    yt1 = YouTubeUploadService(db=db, secrets=secrets)
    yt1.save_client_secrets(fake_secrets)
    fake_flow = _FakeFlow()
    with patch("app.services.youtube_upload.Flow.from_client_config", return_value=fake_flow):
        auth_info = yt1.create_auth_url()
    assert auth_info["state"] == "pkce_state_1"
    assert "pkce_state_1" in _PENDING_OAUTH_FLOWS

    yt2 = YouTubeUploadService(db=db, secrets=secrets)
    with patch.object(YouTubeUploadService, "list_channels", return_value=[{"id": "UC_PKCE", "title": "PKCE Channel"}]):
        cb_res = yt2.complete_oauth_callback(code="auth_code_123", state="pkce_state_1")
    assert cb_res["connected"] is True
    assert fake_flow.fetched_code == "auth_code_123"
    assert "pkce_state_1" not in _PENDING_OAUTH_FLOWS

    # 4. OBS Studio Live Bridge + Non-destructive 9:16 Highlight Capture + API endpoints
    obs_watch = tmp_path / "obs_recordings"
    obs_watch.mkdir(parents=True, exist_ok=True)
    obs_rec = _create_sample_mp4(obs_watch / "2026-12-06_live_stream.mp4", duration=4.5)

    obs_svc = ObsBridgeService(db=db, secrets=secrets, storage_root=storage_root)
    try:
        st_off = obs_svc.get_status(probe_live=False)
        assert st_off["connected"] is False

        def _mock_rpc(host, port, pw, reqs):
            out = []
            for r_type, _r_data in reqs:
                if r_type == "GetVersion":
                    out.append({"ok": True, "comment": "", "data": {"obsVersion": "31.0.1"}})
                elif r_type == "GetRecordDirectory":
                    out.append({"ok": True, "comment": "", "data": {"recordDirectory": str(obs_watch)}})
                elif r_type == "GetSceneList":
                    out.append({"ok": True, "comment": "", "data": {"currentProgramSceneName": "Main Cam", "scenes": [{"sceneName": "Main Cam"}, {"sceneName": "Screen + Face"}]}})
                elif r_type == "GetRecordStatus":
                    out.append({"ok": True, "comment": "", "data": {"outputActive": True, "outputTimecode": "00:02:14", "outputPath": str(obs_rec)}})
                elif r_type == "GetStreamStatus":
                    out.append({"ok": True, "comment": "", "data": {"outputActive": True, "outputTimecode": "00:15:30"}})
                elif r_type == "GetReplayBufferStatus":
                    out.append({"ok": True, "comment": "", "data": {"outputActive": True}})
                else:
                    out.append({"ok": True, "comment": "", "data": {"savedReplayPath": str(obs_rec)}})
            return out

        with patch("app.services.obs_bridge._obs_ws_rpc", side_effect=_mock_rpc), patch.object(
            obs_api, "ObsBridgeService", return_value=obs_svc
        ):
            c_res = client.post("/api/obs/connect", json={"host": "127.0.0.1", "port": 4455, "password": ""})
            assert c_res.status_code == 200
            c_body = c_res.json()
            assert c_body["connected"] is True and c_body["streaming"] is True and c_body["recording"] is True
            assert "Main Cam" in c_body["scenes"]

            ctrl_res = client.post("/api/obs/control", json={"action": "save_replay"})
            assert ctrl_res.status_code == 200

            cap_res = client.post(
                "/api/obs/capture-short",
                json={"duration_sec": 4, "title": "Live OBS Hype Short", "source_file_path": str(obs_rec), "sync_render": True},
            )
            assert cap_res.status_code == 200, cap_res.text
            short_vid = cap_res.json()["short_video"]
            assert short_vid["width"] == 1080 and short_vid["height"] == 1920
            assert Path(short_vid["file_path"]).exists()
            assert len(obs_svc.get_status(probe_live=False)["captures"]) >= 1
    finally:
        obs_svc.stop_watcher()


def test_vertical_916_short_duration_cap_and_ai_highlight(isolated_env, tmp_path: Path) -> None:
    """Verify 9:16 differentiates from 16:9 full videos: creates <=target_duration_sec clips, AI transcribes/edits only <=60s highlight, and render enforces max_duration_sec."""
    import app.api.projects as proj_api

    storage_root, paths, db, _ = isolated_env
    # Create an 85-second landscape source video (> 60s YouTube Shorts cap)
    long_mp4 = _create_sample_mp4(tmp_path / "long_85s_raw.mp4", duration=85.0)
    vid = StorageService(db=db, storage_root=storage_root).import_local_file(
        long_mp4, category="raw", title="Long 85s Source", copy_file=False
    )

    client = TestClient(app)
    with patch.object(proj_api, "get_db", return_value=db), patch.object(proj_api, "DEFAULT_STORAGE_ROOT", storage_root):
        # 1. 16:9 Full Video project keeps complete 85s duration
        r_full = client.post(
            "/api/projects",
            json={"name": "Full 16:9 Edit", "mode": "manual", "source_video_id": vid["id"], "aspect_ratio": "16:9"},
        )
        assert r_full.status_code == 200
        p_full = r_full.json()
        v1_full = [c for c in p_full["timeline"]["clips"] if c["track_id"] == "v1"]
        assert v1_full[0]["source_end"] >= 80.0

        # 2. 9:16 Short project with 40s target trims initial v1 clip strictly to 40s (max 60s)
        r_short = client.post(
            "/api/projects",
            json={
                "name": "40s Vertical Short",
                "mode": "manual",
                "source_video_id": vid["id"],
                "aspect_ratio": "9:16",
                "target_duration_sec": 40,
            },
        )
        assert r_short.status_code == 200
        p_short = r_short.json()
        assert p_short["width"] == 1080 and p_short["height"] == 1920
        assert p_short["timeline"]["target_duration_sec"] == 40
        v1_short = [c for c in p_short["timeline"]["clips"] if c["track_id"] == "v1"]
        assert 39.0 <= (v1_short[0]["source_end"] - v1_short[0]["source_start"]) <= 40.5

    # 3. AI AutoEdit on 9:16 with target_duration_sec=15 only transcribes ~15s highlight & outputs <=15s timeline
    seen_asr_windows = []

    def _fake_transcribe(vp, **kwargs):
        cs = float(kwargs.get("clip_start") or 0.0)
        ce = float(kwargs.get("clip_end") or 85.0)
        seen_asr_windows.append((cs, ce))
        return {
            "language": "en",
            "duration": ce - cs,
            "text": "Quick 15s viral hook demonstration",
            "segments": [
                {"id": 0, "start": cs + 0.5, "end": min(ce, cs + 7.0), "text": "Quick 15s hook!", "words": []},
                {"id": 1, "start": cs + 7.2, "end": ce - 0.3, "text": "Viral vertical insight", "words": []},
            ],
        }

    with patch("app.services.auto_editor_ai.transcribe_video", side_effect=_fake_transcribe), patch(
        "app.services.auto_editor_ai.detect_active_segments_auto_editor",
        return_value={"used_auto_editor": True, "active_segments": [{"start": 12.0, "end": 42.0}]},
    ):
        ai_res = AutoEditorAI(db=db).build_edit_project(
            AutoEditRequest(
                video_id=vid["id"],
                project_name="AI 15s Short",
                mode="fully_automatic",
                target_aspect="9:16",
                target_duration_sec=15,
                prefer_gemini=False,
                enable_internet_broll=False,
            )
        )
    assert len(seen_asr_windows) == 1
    assert (seen_asr_windows[0][1] - seen_asr_windows[0][0]) <= 15.5
    tl_ai = TimelineState.model_validate(ai_res["project"]["timeline"])
    assert tl_ai.aspect_ratio == "9:16"
    assert tl_ai.target_duration_sec == 15
    total_v1_dur = sum((c.source_end - c.source_start) / max(0.25, c.speed) for c in tl_ai.clips if c.track_id == "v1")
    assert 3.0 <= total_v1_dur <= 15.5

    # 4. Render with max_duration_sec=15.0 enforces cap even on the 85s timeline
    out_capped = paths["Exports"] / "short_capped_15s.mp4"
    full_tl_as_916 = TimelineState.model_validate(p_full["timeline"])
    full_tl_as_916.aspect_ratio = "9:16"
    r_info = render_timeline(
        full_tl_as_916,
        RenderRequest(project_id=p_full["id"], resolution="shorts_1080p", use_hardware_accel=False, max_duration_sec=15.0),
        out_capped,
    )
    assert out_capped.exists()
    p_cap = probe_media(out_capped)
    assert p_cap["width"] == 1080 and p_cap["height"] == 1920
    assert 13.0 <= p_cap["duration"] <= 16.0 and r_info["duration_seconds"] <= 16.0


def test_render_queue_job_and_batch_delete(isolated_env) -> None:
    """Verify single job delete, force delete, bulk failed/finished clear, and batch delete."""
    import app.api.studio_v3 as studio_v3_api
    import app.api.system as sys_api
    from app.db.database import utc_now_iso

    _, _, db, _ = isolated_env
    now = utc_now_iso()
    for jid, status in [
        ("job_q_done", "completed"),
        ("job_q_fail", "failed"),
        ("job_q_canc", "cancelled"),
        ("job_q_run", "running"),
    ]:
        db.create_job(
            {
                "id": jid,
                "job_type": "render",
                "title": f"Queue {jid}",
                "status": status,
                "progress": 100.0 if status == "completed" else 20.0,
                "stage": status,
                "agent_name": "Renderer",
                "payload": {},
                "result": {},
                "error_text": "",
                "created_at": now,
                "updated_at": now,
            }
        )
    db.log_agent_event("Renderer", "Test log", job_id="job_q_fail")
    db.save_batch_queue(
        {
            "id": "batch_junk_1",
            "title": "Old Batch",
            "action_type": "shorts",
            "items": [],
            "status": "failed",
            "progress": 0.0,
            "completed_count": 0,
            "failed_count": 1,
            "created_at": now,
            "updated_at": now,
        }
    )

    client = TestClient(app)
    with patch.object(sys_api, "get_db", return_value=db), patch.object(studio_v3_api, "get_db", return_value=db):
        # 1. Clear failed removes failed + cancelled only (keeps completed + running)
        r_cf = client.delete("/api/system/jobs?scope=failed")
        assert r_cf.status_code == 200 and r_cf.json()["deleted_count"] == 2
        assert db.get_job("job_q_fail") is None
        assert db.get_job("job_q_canc") is None
        assert db.get_job("job_q_done") is not None

        # 2. Deleting active running job requires force=true
        r_no_force = client.delete("/api/system/jobs/job_q_run")
        assert r_no_force.status_code == 400
        r_force = client.delete("/api/system/jobs/job_q_run?force=true")
        assert r_force.status_code == 200 and r_force.json()["deleted"] is True

        # 3. Clear completed deletes completed job
        r_done = client.delete("/api/system/jobs/job_q_done")
        assert r_done.status_code == 200 and r_done.json()["deleted"] is True
        assert db.get_job("job_q_done") is None

        # 4. Delete batch queue entry
        r_b = client.delete("/api/studio/batches/batch_junk_1")
        assert r_b.status_code == 200 and r_b.json()["deleted"] is True
        assert db.get_batch_queue("batch_junk_1") is None


def test_multiuser_cloud_isolation_and_private_network_cors(monkeypatch) -> None:
    """Verify multi-user Vercel isolation: owner/env/other-user Gemini keys & YouTube tokens never leak across visitors, and PNA CORS passes."""
    import os
    from app.config import is_cloud_runtime

    client = TestClient(app)

    # 1. Verify Private Network Access & Vercel CORS headers for local PC bridge
    r_opt = client.options(
        "/api/system/health",
        headers={
            "Origin": "https://creator-studio-ai.vercel.app",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert r_opt.status_code in (200, 204)
    assert r_opt.headers.get("access-control-allow-origin") == "https://creator-studio-ai.vercel.app"
    assert r_opt.headers.get("access-control-allow-private-network") == "true"

    # 2. Simulate shared cloud deployment (Vercel / cloud API) with owner env key set
    monkeypatch.setenv("CREATOR_STUDIO_CLOUD_MODE", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyOWNER_SECRET_MUST_NEVER_LEAK")
    assert is_cloud_runtime() is True

    h_res = client.get("/api/system/health")
    assert h_res.status_code == 200
    assert h_res.json()["multi_user_isolated"] is True
    assert h_res.json()["storage_mode"] == "hybrid_cloud"

    # Visitor A without BYOK key must NOT see owner's GEMINI_API_KEY or DPAPI vault key
    g_anon = client.get("/api/ai/gemini/settings", headers={"X-Client-Session-Id": "visitor_anon_001"})
    assert g_anon.status_code == 200
    assert g_anon.json()["settings"]["has_api_key"] is False
    assert g_anon.json()["settings"]["key_source"] == "none"

    # Visitor A brings their own Gemini key via request BYOK header
    g_a = client.get(
        "/api/ai/gemini/settings",
        headers={"X-Client-Session-Id": "visitor_alice_001", "X-Gemini-Api-Key": "AIzaSyALICE_BYOK_123456"},
    )
    assert g_a.status_code == 200
    assert g_a.json()["settings"]["has_api_key"] is True
    assert g_a.json()["settings"]["key_source"] == "request_byok"
    assert "ALICE" not in g_a.json()["settings"]["api_key_masked"]

    # Visitor A attempting PUT /api/ai/gemini/settings must NOT leak key to Visitor B
    client.put(
        "/api/ai/gemini/settings",
        headers={"X-Client-Session-Id": "visitor_alice_001"},
        json={"api_key": "AIzaSyALICE_PUT_KEY_9999", "enabled": True},
    )
    g_b = client.get("/api/ai/gemini/settings", headers={"X-Client-Session-Id": "visitor_bob_002"})
    assert g_b.status_code == 200
    assert g_b.json()["settings"]["has_api_key"] is False

    # 3. YouTube client secrets saved by Alice stay isolated from Bob in shared cloud mode
    alice_yt_cfg = json.dumps(
        {
            "installed": {
                "client_id": "alice-id.apps.googleusercontent.com",
                "client_secret": "alice-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }
    )
    r_yt_a = client.post(
        "/api/youtube/client-secrets",
        headers={"X-Client-Session-Id": "visitor_alice_001"},
        json={"client_secrets_json": alice_yt_cfg},
    )
    assert r_yt_a.status_code == 200 and r_yt_a.json()["client_secrets_configured"] is True

    r_yt_b = client.get("/api/youtube/status", headers={"X-Client-Session-Id": "visitor_bob_002"})
    assert r_yt_b.status_code == 200
    assert r_yt_b.json()["client_secrets_configured"] is False
    assert r_yt_b.json()["connected"] is False

    # Clean up cloud env override and verify vercel.json has valid SPA rewrite
    os.environ.pop("CREATOR_STUDIO_CLOUD_MODE", None)
    vc = json.loads((BACKEND_DIR.parent / "vercel.json").read_text(encoding="utf-8"))
    assert vc["outputDirectory"] == "frontend/dist"
    assert all("${" not in str(rw.get("destination", "")) for rw in vc.get("rewrites", []))


def test_youtube_google_login_multi_channel_picker(isolated_env, monkeypatch) -> None:
    """Verify quick Client ID/Secret setup, app-default Google OAuth, multi-channel/account connect, channel switch, and single-account disconnect."""
    storage_root, _sample_mp4, db, secrets = isolated_env
    monkeypatch.setattr("app.api.youtube.YouTubeUploadService", lambda: YouTubeUploadService(db=db, secrets=secrets))
    client = TestClient(app)

    # 1. Publisher env OAuth client enables 1-click Google Sign-In automatically
    monkeypatch.setenv("YOUTUBE_OAUTH_CLIENT_ID", "pub-client.apps.googleusercontent.com")
    monkeypatch.setenv("YOUTUBE_OAUTH_CLIENT_SECRET", "pub-secret-xyz")
    st_pub = client.get("/api/youtube/status").json()
    assert st_pub["client_secrets_configured"] is True
    assert st_pub["oauth_mode"] == "app_default"

    # 2. User can also configure Client ID + Client Secret directly without raw JSON files
    r_quick = client.post(
        "/api/youtube/quick-client",
        json={"client_id": "custom-client.apps.googleusercontent.com", "client_secret": "custom-secret-123"},
    )
    assert r_quick.status_code == 200
    assert r_quick.json()["oauth_mode"] == "user_custom"

    # 3. Connect two separate Google accounts / Brand channels via OAuth callback and switch between them
    class _Creds:
        def __init__(self, tok: str) -> None:
            self._tok = tok
            self.expired = False
            self.refresh_token = f"ref_{tok}"

        def to_json(self) -> str:
            return json.dumps({"token": self._tok, "refresh_token": self.refresh_token, "client_id": "x", "client_secret": "y"})

    seen_auth_kwargs = {}

    class _FakeFlow:
        def __init__(self, tok: str, st: str) -> None:
            self.credentials = _Creds(tok)
            self._st = st

        def authorization_url(self, **kwargs):
            seen_auth_kwargs.update(kwargs)
            return f"https://accounts.google.com/o/oauth2/v2/auth?state={self._st}&prompt=select_account+consent", self._st

        def fetch_token(self, code: str):
            assert code

    svc = YouTubeUploadService(db=db, secrets=secrets)
    with patch("app.services.youtube_upload.Flow.from_client_config", return_value=_FakeFlow("tok_main_1", "st_acc_1")):
        start1 = client.get("/api/youtube/oauth/start").json()
        assert "select_account" in str(seen_auth_kwargs.get("prompt", ""))
    with patch.object(
        YouTubeUploadService,
        "_fetch_channels_for_credentials",
        return_value=[{"id": "UC_MAIN_1", "title": "Main Tech Channel", "custom_url": "@maintech", "thumbnail": "", "subscriber_count": "12000"}],
    ):
        cb1 = client.get("/api/youtube/oauth/callback", params={"code": "c1", "state": start1["state"]})
        assert cb1.status_code == 200
        assert "Main Tech Channel" in cb1.text

    with patch("app.services.youtube_upload.Flow.from_client_config", return_value=_FakeFlow("tok_shorts_2", "st_acc_2")):
        start2 = client.get("/api/youtube/oauth/start").json()
    with patch.object(
        YouTubeUploadService,
        "_fetch_channels_for_credentials",
        return_value=[{"id": "UC_SHORTS_2", "title": "Shorts Hub", "custom_url": "@shortshub", "thumbnail": "", "subscriber_count": "4500"}],
    ):
        cb2 = client.get("/api/youtube/oauth/callback", params={"code": "c2", "state": start2["state"]})
        assert cb2.status_code == 200
        assert "Shorts Hub" in cb2.text

    # Both channels exist concurrently
    st_both = client.get("/api/youtube/status").json()
    assert st_both["connected"] is True
    assert len(st_both["channels"]) == 2
    assert st_both["selected_channel_id"] == "UC_SHORTS_2"

    # Switch active channel to Main Tech Channel and confirm _get_credentials selects tok_main_1
    r_sel = client.post("/api/youtube/select-channel", json={"channel_id": "UC_MAIN_1"})
    assert r_sel.status_code == 200
    assert r_sel.json()["selected_channel_id"] == "UC_MAIN_1"
    with patch("app.services.youtube_upload.Credentials.from_authorized_user_info", side_effect=lambda info, scopes: _Creds(info["token"])):
        c_main = svc._get_credentials(channel_id="UC_MAIN_1")
        c_shorts = svc._get_credentials(channel_id="UC_SHORTS_2")
    assert c_main._tok == "tok_main_1"
    assert c_shorts._tok == "tok_shorts_2"

    # Disconnect only UC_MAIN_1 and verify UC_SHORTS_2 remains connected and selected
    r_rm = client.post("/api/youtube/accounts/disconnect", json={"channel_id": "UC_MAIN_1"})
    assert r_rm.status_code == 200
    assert r_rm.json()["connected"] is True
    assert [c["id"] for c in r_rm.json()["channels"]] == ["UC_SHORTS_2"]
    assert r_rm.json()["selected_channel_id"] == "UC_SHORTS_2"

    # 4. Vercel 1-Click OAuth Token Relay import + SSRF guard + automatic refresh via relay URL
    r_rel_st = client.get("/api/oauth/google/status")
    assert r_rel_st.status_code == 200
    assert r_rel_st.json()["configured"] is True

    r_ssrf = client.post(
        "/api/youtube/import-oauth-token",
        json={"token": "tok_x", "relay_refresh_url": "http://169.254.169.254/api/oauth/google/refresh"},
    )
    assert r_ssrf.status_code == 400

    with patch.object(
        YouTubeUploadService,
        "_fetch_channels_for_credentials",
        return_value=[{"id": "UC_VERCEL_3", "title": "Cloud OneClick Channel", "custom_url": "@oneclick", "thumbnail": "", "subscriber_count": "980"}],
    ):
        r_imp = client.post(
            "/api/youtube/import-oauth-token",
            json={
                "token": "tok_vercel_initial",
                "refresh_token": "ref_vercel_3",
                "expiry": "2000-01-01T00:00:00Z",
                "relay_refresh_url": "https://creator-studio-ai.vercel.app/api/oauth/google/refresh",
            },
        )
    assert r_imp.status_code == 200
    assert r_imp.json()["selected_channel_id"] == "UC_VERCEL_3"

    class _FakeHttpResp:
        status_code = 200

        @staticmethod
        def json():
            return {"token": "tok_vercel_refreshed", "expires_in": 3600, "expiry": "2099-01-01T00:00:00Z"}

    with patch("app.services.youtube_upload.httpx.post", return_value=_FakeHttpResp()) as m_post:
        ref_creds = svc._get_credentials(channel_id="UC_VERCEL_3")
    assert m_post.called
    assert ref_creds.token == "tok_vercel_refreshed"


def test_appstore_tools_codecs_and_model_installer_progress(monkeypatch) -> None:
    """Verify Codecs probe, frozen-safe pip resolution, consent-gated App-Store async installs, and real progress tracking."""
    import time
    from app.services.tool_registry import ToolRegistryService, _resolve_pip_runner

    client = TestClient(app)

    # 1. Codecs readiness probe reflects real FFmpeg encoders
    codecs_res = client.get("/api/control-center/codecs?refresh=true")
    assert codecs_res.status_code == 200
    cdata = codecs_res.json()
    assert cdata["ffmpeg_ready"] is True
    assert cdata["ready_count"] >= 4
    assert any(c["id"] == "h264" and c["ready"] is True for c in cdata["codecs"])

    # 2. Whisper model catalog includes truthful disk state & expected sizes
    m_res = client.get("/api/control-center/models")
    assert m_res.status_code == 200
    w_models = m_res.json()["whisper"]["models"]
    assert all("installed" in wm and "size_mb" in wm for wm in w_models)

    # 3. App-Store async install MUST enforce explicit_confirm=True (403 otherwise)
    denied = client.post(
        "/api/control-center/install/start",
        json={"kind": "tool", "target_id": "moviepy", "action": "install", "explicit_confirm": False},
    )
    assert denied.status_code == 403

    # 4. Frozen EXE mode must NEVER pick creatorstudioai.exe as pip interpreter
    with monkeypatch.context() as mp:
        mp.setattr("sys.frozen", True, raising=False)
        mp.setattr("sys.executable", r"C:\Apps\CreatorStudioAI.exe")
        runner_frozen, needs_target = _resolve_pip_runner()
        if runner_frozen:
            assert "creatorstudioai" not in Path(runner_frozen[0]).name.lower()
            assert needs_target is True

    # 5. Streaming pip install emits real progress & reaches 100% completion asynchronously
    class _FakeProc:
        def __init__(self) -> None:
            self.stdout = iter(
                [
                    "Collecting moviepy>=2.0.0\n",
                    "Downloading moviepy-2.2.1-py3-none-any.whl (12.5 MB)\n",
                    "Installing collected packages: moviepy\n",
                    "Successfully installed moviepy-2.2.1\n",
                ]
            )

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            pass

    with patch("app.services.tool_registry.subprocess.Popen", return_value=_FakeProc()), patch.object(
        ToolRegistryService, "probe_all_tools", return_value={"by_id": {"moviepy": {"id": "moviepy", "name": "MoviePy", "installed": True}}, "tools": []}
    ):
        started = client.post(
            "/api/control-center/install/start",
            json={"kind": "tool", "target_id": "moviepy", "action": "install", "explicit_confirm": True},
        )
        assert started.status_code == 200
        tid = started.json()["task_id"]
        assert started.json()["status"] in ("running", "completed")

        final_task = None
        for _ in range(60):
            t_resp = client.get(f"/api/control-center/install/tasks/{tid}")
            assert t_resp.status_code == 200
            final_task = t_resp.json()["task"]
            if final_task["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.05)

        assert final_task is not None
        assert final_task["status"] == "completed", f"Install failed: {final_task}"
        assert final_task["progress"] == 100.0
        tasks_list = client.get("/api/control-center/install/tasks").json()["tasks"]
        assert any(t["task_id"] == tid for t in tasks_list)


def test_youtube_import_merged_into_916_project_creation(isolated_env) -> None:
    """Verify /api/shorts/import-youtube guards + async job completion feeding 9:16 Short Project creation."""
    import app.api.projects as proj_api
    import app.api.shorts as shorts_api
    import app.api.system as sys_api
    from app.services.orchestrator import MultiAgentOrchestrator

    storage_root, _paths, db, _secrets = isolated_env
    sample_vid = _create_sample_mp4(storage_root / "Videos" / "Raw" / "yt_16_9_demo.mp4", duration=12.0)
    reg_vid = StorageService(db=db, storage_root=storage_root).register_generated_video(
        sample_vid, category="raw", title="YouTube 16:9 Source", status="imported_youtube"
    )
    orch = MultiAgentOrchestrator(db=db)
    client = TestClient(app)

    # 1. Requires rights_confirmed=True and rejects /shorts/ links
    r_no_rights = client.post(
        "/api/shorts/import-youtube",
        json={"youtube_url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "rights_confirmed": False},
    )
    assert r_no_rights.status_code == 400

    r_is_short = client.post(
        "/api/shorts/import-youtube",
        json={"youtube_url": "https://www.youtube.com/shorts/dQw4w9WgXcQ", "rights_confirmed": True},
    )
    assert r_is_short.status_code == 400

    # 2. Valid 16:9 URL dispatches background import job and feeds 9:16 project creation
    with patch.object(
        shorts_api,
        "_validate_request_source",
        return_value={"valid": True, "width": 1920, "height": 1080, "title": "Demo YT 16:9"},
    ), patch.object(shorts_api, "get_orchestrator", return_value=orch), patch.object(
        sys_api, "get_db", return_value=db
    ), patch.object(
        ShortsEngine, "import_youtube_url", return_value=reg_vid
    ):
        r_imp = client.post(
            "/api/shorts/import-youtube",
            json={"youtube_url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "rights_confirmed": True},
        )
        assert r_imp.status_code == 200
        job_id = r_imp.json()["id"]

        done_job = None
        for _ in range(40):
            jr = client.get(f"/api/system/jobs/{job_id}")
            assert jr.status_code == 200
            done_job = jr.json()
            if done_job["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        assert done_job is not None and done_job["status"] == "completed"
        imported_id = done_job["result"]["video"]["id"]

    with patch.object(proj_api, "get_db", return_value=db), patch.object(proj_api, "DEFAULT_STORAGE_ROOT", storage_root):
        r_proj = client.post(
            "/api/projects",
            json={
                "name": "YT Linked 9:16 Short",
                "mode": "fully_automatic",
                "source_video_id": imported_id,
                "aspect_ratio": "9:16",
                "target_duration_sec": 30,
            },
        )
        assert r_proj.status_code == 200
        p = r_proj.json()
        assert p["width"] == 1080 and p["height"] == 1920
        assert p["timeline"]["aspect_ratio"] == "9:16"
        assert p["timeline"]["target_duration_sec"] == 30


def test_obs_auto_install_launch_and_autolink(isolated_env) -> None:
    """Verify OBS auto-detection, install confirmation gate, WebSocket auto-config, app launch & Auto-Shorts link."""
    import app.api.obs as obs_api
    import app.services.obs_bridge as obs_mod
    from app.services.obs_bridge import ObsBridgeService

    storage_root, _paths, db, secrets = isolated_env
    obs_rec_dir = storage_root / "obs_live_records"
    obs_rec_dir.mkdir(parents=True, exist_ok=True)
    fake_obs_cfg_root = storage_root / "fake_appdata_obs"

    obs_svc = ObsBridgeService(db=db, secrets=secrets, storage_root=storage_root)
    client = TestClient(app)

    def _mock_rpc(host, port, pw, calls):
        out = []
        for req_type, _req_data in calls:
            if req_type == "GetVersion":
                out.append({"ok": True, "comment": "", "data": {"obsVersion": "31.0.1"}})
            elif req_type == "GetRecordDirectory":
                out.append({"ok": True, "comment": "", "data": {"recordDirectory": str(obs_rec_dir)}})
            elif req_type == "GetSceneList":
                out.append({"ok": True, "comment": "", "data": {"currentProgramSceneName": "Main Scene", "scenes": [{"sceneName": "Main Scene"}]}})
            elif req_type == "GetRecordStatus":
                out.append({"ok": True, "comment": "", "data": {"outputActive": False, "outputTimecode": ""}})
            elif req_type == "GetStreamStatus":
                out.append({"ok": True, "comment": "", "data": {"outputActive": False, "outputTimecode": ""}})
            else:
                out.append({"ok": True, "comment": "", "data": {}})
        return out

    launched_paths: list[str] = []
    try:
        with patch.object(obs_api, "ObsBridgeService", return_value=obs_svc), patch.object(
            obs_mod, "_get_obs_config_root", return_value=fake_obs_cfg_root
        ), patch.object(obs_mod, "_find_obs_exe", return_value=None), patch.object(
            obs_mod, "_is_obs_running", return_value=False
        ):
            r_status = client.get("/api/obs/status?probe=false")
            assert r_status.status_code == 200
            st = r_status.json()
            assert st["obs_installed"] is False
            assert st["obs_running"] is False
            assert st["ws_config_enabled"] is False

            # Explicit confirmation is mandatory before installing OBS Studio
            r_unconfirmed = client.post("/api/obs/auto-setup", json={"explicit_confirm_install": False})
            assert r_unconfirmed.status_code == 403

        # Installed OBS flow: configures obs-websocket config.json, launches OBS, connects & links Auto-Shorts
        with patch.object(obs_api, "ObsBridgeService", return_value=obs_svc), patch.object(
            obs_mod, "_get_obs_config_root", return_value=fake_obs_cfg_root
        ), patch.object(obs_mod, "_find_obs_exe", return_value=r"C:\Program Files\obs-studio\bin\64bit\obs64.exe"), patch.object(
            obs_mod, "_is_obs_running", return_value=False
        ), patch.object(
            ObsBridgeService, "_launch_obs_executable", side_effect=lambda p: launched_paths.append(p)
        ), patch.object(
            obs_mod, "_obs_ws_rpc", side_effect=_mock_rpc
        ):
            r_start = client.post(
                "/api/obs/auto-setup",
                json={"explicit_confirm_install": False, "enable_auto_shorts": True, "duration_preset": 45},
            )
            assert r_start.status_code == 200
            tid = r_start.json()["task_id"]

            final_task = None
            for _ in range(60):
                r_poll = client.get(f"/api/obs/auto-setup/{tid}")
                assert r_poll.status_code == 200
                final_task = r_poll.json()
                if final_task["status"] in ("completed", "failed"):
                    break
                time.sleep(0.05)

            assert final_task is not None
            assert final_task["status"] == "completed", f"OBS setup failed: {final_task}"
            assert final_task["progress"] == 100.0
            assert final_task["connected"] is True

        assert launched_paths == [r"C:\Program Files\obs-studio\bin\64bit\obs64.exe"]
        ws_cfg_file = fake_obs_cfg_root / "plugin_config" / "obs-websocket" / "config.json"
        assert ws_cfg_file.exists()
        ws_cfg = json.loads(ws_cfg_file.read_text(encoding="utf-8"))
        assert ws_cfg["server_enabled"] is True
        assert int(ws_cfg["server_port"]) == 4455
        assert bool(ws_cfg["server_password"])

        linked_cfg = obs_svc.get_settings()
        assert linked_cfg["watch_folder"] == str(obs_rec_dir)
        assert linked_cfg["auto_shorts_enabled"] is True
        assert linked_cfg["duration_preset"] == 45
    finally:
        obs_svc.stop_watcher()


def test_highlight_selection_cuts_transitions_and_sfx_audible(isolated_env, tmp_path: Path) -> None:
    """Verify AI/Short highlight picking skips quiet 0s intros, keeps transitions synced, plays looped BGM >8s, and mixes audible SFX."""
    import wave
    import numpy as np
    import app.api.projects as proj_api
    from app.config import get_ffmpeg_exe
    from app.services.auto_editor_ai import AutoEditorAI
    from app.services.ffmpeg_engine import detect_audio_clipping_and_silence
    from app.services.shorts_engine import ShortsEngine

    storage_root, _paths, db, _ = isolated_env
    ff = get_ffmpeg_exe()

    # Build 26s video: 0..11s very quiet blue intro, 11..26s energetic loud highlight
    src_hl = tmp_path / "quiet_intro_loud_hl.mp4"
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", "color=c=0x223355:s=1280x720:d=11",
            "-f", "lavfi", "-i", "sine=frequency=110:sample_rate=48000:duration=11,volume=0.015",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=15",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=15,volume=0.22",
            "-filter_complex", "[0:v][1:a][2:v][3:a]concat=n=2:v=1:a=1[v][a]",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(src_hl),
        ],
        check=True,
        capture_output=True,
    )
    # Build silent 9s clip (no audio track) to prove Shorts SFX + BGM still mix audibly
    src_sil = tmp_path / "silent_16_9.mp4"
    subprocess.run(
        [ff, "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=9", "-an", "-c:v", "libx264", "-preset", "ultrafast", str(src_sil)],
        check=True,
        capture_output=True,
    )

    store = StorageService(db=db, storage_root=storage_root)
    vid_hl = store.import_local_file(src_hl, category="raw", title="Highlight Audit Raw")
    vid_sil = store.import_local_file(src_sil, category="raw", title="Silent Raw Clip")

    client = TestClient(app)
    with patch.object(proj_api, "get_db", return_value=db), patch.object(proj_api, "DEFAULT_STORAGE_ROOT", storage_root):
        r_proj = client.post(
            "/api/projects",
            json={"name": "Smart Start 9:16", "mode": "manual", "source_video_id": vid_hl["id"], "aspect_ratio": "9:16", "target_duration_sec": 15},
        )
        assert r_proj.status_code == 200
        v1_init = [c for c in r_proj.json()["timeline"]["clips"] if c["track_id"] == "v1"]
        assert v1_init[0]["source_start"] >= 9.0, f"Expected highlight start >=9s, got {v1_init[0]['source_start']}"

    ae = AutoEditorAI(db=db)
    ae_res = ae.build_edit_project(
        AutoEditRequest(
            video_id=vid_hl["id"],
            mode="fully_automatic",
            target_aspect="9:16",
            target_duration_sec=15,
            add_subtitles=False,
            prefer_gemini=False,
            enable_internet_broll=False,
        )
    )
    tl_hl = TimelineState.model_validate(ae_res["project"]["timeline"])
    v1_ae = [c for c in tl_hl.clips if c.track_id == "v1"]
    assert v1_ae[0].source_start >= 9.0, f"AutoEdit picked boring intro: {v1_ae[0].source_start}"
    assert any(c.transition_in != "none" for c in v1_ae), "Expected visual transitions across beats"

    out_tl_mp4 = tmp_path / "rendered_hl.mp4"
    render_timeline(tl_hl, RenderRequest(project_id=ae_res["project"]["id"], resolution="shorts_1080p", burn_subtitles=False), out_tl_mp4)
    pr_tl = probe_media(out_tl_mp4)
    qc_tl = detect_audio_clipping_and_silence(out_tl_mp4, pr_tl.get("duration") or 15.0)
    assert qc_tl["has_audio"] is True and not qc_tl["silent_intervals"], f"Unexpected dropout in audio/BGM: {qc_tl}"

    # Verify boom/pop SFX clearly punch above dry background bed
    wav_check = tmp_path / "rendered_hl.wav"
    subprocess.run([ff, "-y", "-i", str(out_tl_mp4), "-vn", "-ar", "48000", "-ac", "2", str(wav_check)], check=True, capture_output=True)
    with wave.open(str(wav_check), "rb") as wf:
        arr = (np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float64) / 32767.0).reshape(-1, 2)
        sr = wf.getframerate()
        boom_pk = 20.0 * np.log10(max(1e-9, np.max(np.abs(arr[0 : int(0.4 * sr)]))))
        base_pk = 20.0 * np.log10(max(1e-9, np.max(np.abs(arr[int(2.0 * sr) : int(2.6 * sr)]))))
        assert boom_pk > base_pk + 4.0, f"SFX peak not audible above dialogue/BGM ({boom_pk:.1f} vs {base_pk:.1f} dBFS)"

    # Verify ShortsEngine outputs audible SFX + BGM even when source clip has no audio stream
    short_sil = ShortsEngine(db=db).render_vertical_short(
        ShortAdjustRenderRequest(
            video_id=vid_sil["id"],
            start_time=0.0,
            end_time=9.0,
            title="Silent SFX Test",
            face_tracking=False,
            zoom_animation=True,
            enable_motion_overlays=False,
            enable_internet_broll=False,
        )
    )
    qc_sil = detect_audio_clipping_and_silence(Path(short_sil["file_path"]), 9.0)
    assert qc_sil["has_audio"] is True and qc_sil["max_volume_db"] is not None and qc_sil["max_volume_db"] > -12.0
    assert not qc_sil["silent_intervals"]


def test_youtube_studio_overview_and_scheduler(isolated_env, tmp_path: Path) -> None:
    """Verify YouTube Upload Studio overview counts (ready/building/scheduled/published + 7-day chart) and schedule lifecycle."""
    from datetime import datetime, timedelta, timezone
    import app.api.youtube as yt_api
    from app.db.database import utc_now_iso
    from app.services.youtube_upload import process_due_youtube_schedules

    storage_root, _paths, db, secrets = isolated_env
    vid_file = _create_sample_mp4(tmp_path / "yt_ready_short.mp4", duration=4.0)
    store = StorageService(db=db, storage_root=storage_root)
    ready_vid = store.register_generated_video(vid_file, category="shorts", title="Ready Short #1", status="short_ready")

    # Seed an active in-progress render job & verify studio-overview counts
    now = utc_now_iso()
    db.create_job(
        {
            "id": "job_yt_building",
            "job_type": "render",
            "title": "Rendering New AI Video",
            "status": "running",
            "progress": 42.0,
            "stage": "Encoding frames",
            "agent_name": "Renderer",
            "payload": {},
            "result": {},
            "error_text": "",
            "created_at": now,
            "updated_at": now,
        }
    )

    yt_svc = YouTubeUploadService(db=db, secrets=secrets)
    client = TestClient(app)

    future_iso = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    with patch.object(yt_api, "YouTubeUploadService", return_value=yt_svc), patch.object(yt_api, "get_db", return_value=db):
        # Confirmation required -> 403
        r_deny = client.post(
            "/api/youtube/schedules",
            json={"video_id": ready_vid["id"], "title": "Need Confirm", "scheduled_for": future_iso, "explicit_confirm": False},
        )
        assert r_deny.status_code == 403

        # Schedule finished video in studio queue
        r_sch1 = client.post(
            "/api/youtube/schedules",
            json={
                "video_id": ready_vid["id"],
                "title": "Scheduled Short Release",
                "scheduled_for": future_iso,
                "schedule_mode": "local_auto_queue",
                "privacy_status": "private",
                "explicit_confirm": True,
            },
        )
        assert r_sch1.status_code == 200
        sch1 = r_sch1.json()
        assert sch1["status"] == "scheduled"

        # Schedule linked to an in-progress build job
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        r_sch2 = client.post(
            "/api/youtube/schedules",
            json={
                "source_job_id": "job_yt_building",
                "title": "Auto-Publish After Render",
                "scheduled_for": past_iso,
                "schedule_mode": "local_auto_queue",
                "explicit_confirm": True,
            },
        )
        assert r_sch2.status_code == 200
        sch2 = r_sch2.json()
        assert sch2["status"] == "waiting_for_render"

        r_ov = client.get("/api/youtube/studio-overview")
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert ov["summary"]["ready_created_count"] == 1
        assert ov["summary"]["shorts_ready_count"] == 1
        assert ov["summary"]["in_progress_count"] == 1
        assert ov["summary"]["scheduled_count"] == 2
        assert len(ov["daily_activity"]) == 7

        # Reschedule sch1 cleanly
        new_future_iso = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
        r_upd = client.patch(f"/api/youtube/schedules/{sch1['id']}", json={"scheduled_for": new_future_iso, "title": "Updated Drop Title"})
        assert r_upd.status_code == 200 and r_upd.json()["title"] == "Updated Drop Title"

    # Simulate render job completion & due scheduler processing -> attaches video and uploads automatically
    db.update_job("job_yt_building", status="completed", progress=100.0, result={"video": ready_vid})
    mock_up = {
        "id": "yt_up_sched_1",
        "video_id": ready_vid["id"],
        "youtube_video_id": "yt_abc_999",
        "youtube_url": "https://www.youtube.com/watch?v=yt_abc_999",
        "status": "uploaded_private",
    }
    with patch.object(YouTubeUploadService, "upload_video", return_value=mock_up) as up_mock:
        processed = process_due_youtube_schedules(db=db, secrets=secrets)
        assert any(p["id"] == sch2["id"] and p["status"] == "uploaded" for p in processed)
        assert up_mock.called

    # Future schedule deletion works cleanly
    with patch.object(yt_api, "YouTubeUploadService", return_value=yt_svc):
        r_del = client.delete(f"/api/youtube/schedules/{sch1['id']}")
        assert r_del.status_code == 200 and r_del.json()["deleted"] is True


def test_motion_canvas_npm_and_auto_editor_binary_detection(isolated_env, tmp_path):
    """Regression test:
    1. Motion Canvas installs @motion-canvas/core + @motion-canvas/2d + @motion-canvas/vite-plugin
       into local Models/tools_npm via --prefix (never non-existent @motion-canvas/cli) and probes healthy.
    2. Binary-only Auto-Editor placed in Models/tools_py/bin/auto-editor.exe is detected even when
       importlib.util.find_spec('auto_editor') and PATH shutil.which('auto-editor') return None,
       and detect_active_segments_auto_editor falls back cleanly if --export json exits non-zero.
    """
    import importlib
    import shutil
    from unittest.mock import MagicMock, patch
    from app.services import scene_service, tool_registry

    storage_root, _paths, db, _secrets = isolated_env

    spec = tool_registry.TOOL_SPEC_BY_ID["motion_canvas"]
    expected_pkgs = ["@motion-canvas/core", "@motion-canvas/2d", "@motion-canvas/vite-plugin"]
    assert spec.get("npm_packages") == expected_pkgs
    assert spec.get("npm_package") == "@motion-canvas/core"
    assert "@motion-canvas/cli" not in expected_pkgs

    svc = tool_registry.ToolRegistryService(db=db)
    npm_dir = storage_root / "Models" / "tools_npm"

    seen_cmds = []
    real_which = shutil.which

    def fake_which(name: str):
        if name in ("npm", "npm.cmd"):
            return str(tmp_path / "npm.cmd")
        if name == "node":
            return str(tmp_path / "node.exe")
        if name in ("auto-editor", "auto-editor.exe"):
            return None
        return real_which(name)

    def fake_run_stream(cmd, task_id, cancel_ev, start_pct=15.0, end_pct=92.0, line_cb=None):
        seen_cmds.append(list(cmd))
        for p in expected_pkgs:
            pkg_json = npm_dir / "node_modules" / Path(*p.split("/")) / "package.json"
            pkg_json.parent.mkdir(parents=True, exist_ok=True)
            pkg_json.write_text(json.dumps({"name": p, "version": "3.17.2"}), encoding="utf-8")
        return 0, f"added {len(expected_pkgs)} packages"

    with patch.object(tool_registry, "DEFAULT_STORAGE_ROOT", storage_root), \
         patch.object(tool_registry.shutil, "which", side_effect=fake_which), \
         patch.object(svc, "_run_streaming_subprocess", side_effect=fake_run_stream):
        assert svc.probe_all_tools(refresh=True)["by_id"]["motion_canvas"]["installed"] is False
        res = svc.execute_tool_action("motion_canvas", "install", explicit_confirm=True)

    assert res["status"] == "ok"
    assert seen_cmds and "--prefix" in seen_cmds[0]
    assert str(npm_dir) in seen_cmds[0]
    assert "@motion-canvas/cli" not in seen_cmds[0]
    for p in expected_pkgs:
        assert p in seen_cmds[0]
    mc_tool = res["tool"]
    assert mc_tool["installed"] is True
    assert mc_tool["functional"] is True
    assert mc_tool["version"] == "3.17.2"
    assert mc_tool["health"] == "healthy"

    # Binary-only Auto-Editor in Models/tools_py/bin/auto-editor.exe (no Python module, not on PATH)
    ae_bin = storage_root / "Models" / "tools_py" / "bin" / "auto-editor.exe"
    ae_bin.parent.mkdir(parents=True, exist_ok=True)
    ae_bin.write_bytes(b"MZ_TEST_BINARY")

    fake_proj = tmp_path / "frozen_proj"
    fake_proj.mkdir(parents=True, exist_ok=True)
    real_find_spec = importlib.util.find_spec
    real_version_probe = tool_registry._run_version_probe

    def fake_find_spec(name, package=None):
        if name == "auto_editor":
            return None
        return real_find_spec(name, package)

    def fake_version_probe(cmd, timeout=4.0):
        if cmd and "auto-editor" in str(cmd[0]).lower():
            return True, "31.11.0"
        return real_version_probe(cmd, timeout=timeout)

    with patch.object(tool_registry, "DEFAULT_STORAGE_ROOT", storage_root), \
         patch.object(tool_registry, "PROJECT_ROOT", fake_proj), \
         patch.object(tool_registry.sys, "executable", str(fake_proj / "CreatorStudioAI.exe")), \
         patch.object(tool_registry.shutil, "which", side_effect=fake_which), \
         patch.object(importlib.util, "find_spec", side_effect=fake_find_spec), \
         patch.object(tool_registry, "_run_version_probe", side_effect=fake_version_probe):
        ae_probe = svc.probe_all_tools(refresh=True)["by_id"]["auto_editor"]

    assert ae_probe["installed"] is True
    assert ae_probe["functional"] is True
    assert ae_probe["version"] == "31.11.0"
    assert "tools_py" in ae_probe["location"]
    assert ae_probe["health"] == "healthy"

    # If installed auto-editor CLI rejects '--export json' (v31+), scene_service falls back cleanly
    dummy_vid = storage_root / "dummy_ae_fallback.mp4"
    dummy_vid.write_bytes(b"0" * 64)
    fallback_energy = {
        "active_segments": [{"start": 0.0, "end": 4.5, "duration": 4.5}],
        "energy_curve": [{"time": 0.5, "energy": 0.7}],
    }
    proc_err = MagicMock(returncode=1, stderr="Error! Unknown export format: json", stdout="")
    with patch.object(scene_service, "DEFAULT_STORAGE_ROOT", storage_root), \
         patch.object(scene_service.sys, "executable", str(fake_proj / "CreatorStudioAI.exe")), \
         patch.object(scene_service.subprocess, "run", return_value=proc_err) as ae_run, \
         patch.object(scene_service, "analyze_audio_energy_timeline", return_value=fallback_energy):
        ae_res = scene_service.detect_active_segments_auto_editor(dummy_vid)

    assert ae_run.called
    assert str(ae_bin) == ae_run.call_args[0][0][0]
    assert ae_res["used_auto_editor"] is False
    assert ae_res["active_segments"] == fallback_energy["active_segments"]
