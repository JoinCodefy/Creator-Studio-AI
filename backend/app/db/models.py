from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, model_validator


VideoCategory = Literal["raw", "edited", "final_1080p", "final_2k", "shorts", "reference"]
EditingMode = Literal["fully_automatic", "ai_assisted", "manual"]
AspectRatio = Literal["16:9", "9:16", "1:1", "4:5"]
CodecChoice = Literal["h264", "h265"]
PrivacyStatus = Literal["private", "unlisted", "public"]


class VideoRecord(BaseModel):
    id: str
    title: str
    file_path: str
    category: VideoCategory
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 30.0
    codec: str = ""
    audio_codec: str = ""
    bitrate: int = 0
    file_size: int = 0
    created_at: str
    modified_at: str
    status: str = "imported"
    youtube_status: str = "not_uploaded"
    thumbnail_path: Optional[str] = None
    transcript_path: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    missing: bool = False


class GeminiEditingInstruction(BaseModel):
    """Strict schema validated before passing any AI instruction to FFmpeg/editor."""

    scene_id: str = Field(..., min_length=1, max_length=64)
    start_time: float = Field(..., ge=0.0)
    end_time: float = Field(..., gt=0.0)
    action: Literal["keep", "cut", "speed_up", "broll_insert", "highlight"] = "keep"
    transition: Literal[
        "none",
        "crossfade",
        "fade_in",
        "fade_out",
        "zoom_in",
        "zoom_out",
        "whip_left",
        "whip_right",
        "slide_up",
        "flash_white",
        "radial",
        "motion_blur",
        "pixelize",
        "dissolve",
    ] = "none"
    subtitle_style: str = Field(default="dynamic", max_length=40)
    zoom: Literal["none", "subtle", "punch_in", "slow_push"] = "none"
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    reason: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def validate_time_range(self) -> "GeminiEditingInstruction":
        if self.end_time <= self.start_time:
            raise ValueError(f"end_time ({self.end_time}) must be > start_time ({self.start_time})")
        return self


class EditingPlan(BaseModel):
    summary: str = ""
    target_aspect: AspectRatio = "16:9"
    music_mood: str = "ambient"
    instructions: List[GeminiEditingInstruction] = Field(default_factory=list)


class Keyframe(BaseModel):
    time: float = Field(..., ge=0.0)
    property: Literal["scale", "x", "y", "opacity", "volume"]
    value: float


class TimelineClip(BaseModel):
    id: str
    track_id: str
    source_path: str
    video_id: Optional[str] = None
    label: str = "Clip"
    clip_type: Literal["video", "audio", "subtitle", "text", "broll", "pip", "overlay", "sticker", "logo", "motion_gfx", "voiceover"] = "video"
    source_start: float = Field(default=0.0, ge=0.0)
    source_end: float = Field(default=5.0, ge=0.0)
    timeline_start: float = Field(default=0.0, ge=0.0)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    transition_in: Literal[
        "none",
        "crossfade",
        "fade",
        "zoom",
        "whip_left",
        "whip_right",
        "slide_up",
        "flash_white",
        "radial",
        "motion_blur",
        "pixelize",
        "dissolve",
    ] = "none"
    transition_duration: float = Field(default=0.35, ge=0.0, le=3.0)
    crop: Optional[Dict[str, float]] = None
    color: Dict[str, float] = Field(
        default_factory=lambda: {
            "brightness": 0.0,
            "contrast": 1.0,
            "saturation": 1.0,
            "gamma": 1.0,
            "blur": 0.0,
            "glow": 0.0,
            "vignette": 0.0,
            "sharpen": 0.0,
            "grain": 0.0,
            "shake": 0.0,
        }
    )
    lut_preset: Literal["none", "cinematic_warm", "teal_orange", "vibrant_creator", "bw_dramatic"] = "none"
    text_overlay: Optional[Dict[str, Any]] = None
    keyframes: List[Keyframe] = Field(default_factory=list)
    zoom_effect: Literal["none", "subtle", "punch_in", "slow_push", "zoom_out"] = "none"
    overlay_style: Optional[Dict[str, Any]] = None
    audio_fx: Optional[Dict[str, Any]] = None

    @property
    def duration(self) -> float:
        return max(0.05, (self.source_end - self.source_start) / max(self.speed, 0.25))


class TimelineTrack(BaseModel):
    id: str
    name: str
    kind: Literal["video", "audio", "overlay", "subtitle"]
    muted: bool = False
    locked: bool = False


class TimelineState(BaseModel):
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    aspect_ratio: AspectRatio = "16:9"
    noise_reduction: bool = False
    normalize_audio: bool = True
    subtitle_style: str = "highlight"
    tracks: List[TimelineTrack] = Field(
        default_factory=lambda: [
            TimelineTrack(id="v1", name="Main Video", kind="video"),
            TimelineTrack(id="v2", name="B-Roll / Overlays", kind="overlay"),
            TimelineTrack(id="s1", name="Subtitles & Titles", kind="subtitle"),
            TimelineTrack(id="a1", name="Original Audio", kind="audio"),
            TimelineTrack(id="a2", name="Music / SFX", kind="audio"),
        ]
    )
    clips: List[TimelineClip] = Field(default_factory=list)
    voice_fx: Optional[Dict[str, Any]] = None
    face_tracking_enabled: bool = False
    background_blur: float = 0.0
    shot_match: Optional[Dict[str, Any]] = None
    brand_kit_id: Optional[str] = None
    target_duration_sec: Optional[int] = Field(default=None, ge=5, le=3600)


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    mode: EditingMode = "manual"
    source_video_id: Optional[str] = None
    style_profile_id: Optional[str] = None
    aspect_ratio: Optional[AspectRatio] = None
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    target_duration_sec: Optional[int] = Field(default=None, ge=5, le=3600)


class RenderRequest(BaseModel):
    project_id: str
    resolution: Literal["1080p", "2k", "shorts_1080p", "shorts_2k"] = "1080p"
    fps: Literal[24, 25, 30, 50, 60] = 30
    codec: CodecChoice = "h264"
    video_bitrate_kbps: int = Field(default=8000, ge=1000, le=50000)
    audio_bitrate_kbps: int = Field(default=192, ge=96, le=512)
    use_hardware_accel: bool = True
    burn_subtitles: bool = True
    output_name: Optional[str] = None
    max_duration_sec: Optional[float] = Field(default=None, ge=1.0, le=3600.0)


class GeminiSettingsUpdate(BaseModel):
    api_key: Optional[str] = None
    enabled: Optional[bool] = None
    selected_model: Optional[str] = None
    local_fallback_enabled: Optional[bool] = None
    allow_cloud_media_upload: Optional[bool] = None


class OllamaSettingsUpdate(BaseModel):
    base_url: str = "http://127.0.0.1:11434"
    selected_model: str = ""
    auto_fallback: bool = True


class StyleAnalyzeRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    reference_video_ids: List[str] = Field(default_factory=list, max_length=5)
    reference_urls: List[str] = Field(default_factory=list, max_length=5)
    rights_confirmed: bool = False
    prefer_gemini: bool = True

    @model_validator(mode="after")
    def validate_refs(self) -> "StyleAnalyzeRequest":
        clean_urls = [u for u in self.reference_urls if u.strip()]
        total = len(self.reference_video_ids) + len(clean_urls)
        if total < 1 or total > 5:
            raise ValueError("Provide between 1 and 5 reference videos or creator links.")
        if clean_urls and not self.rights_confirmed:
            raise ValueError("Confirm lawful permission before analyzing creator reference links.")
        return self


class AutoEditRequest(BaseModel):
    video_id: str
    project_name: Optional[str] = None
    mode: Literal["fully_automatic", "ai_assisted"] = "ai_assisted"
    style_profile_id: Optional[str] = None
    remove_silence: bool = True
    add_subtitles: bool = True
    subtitle_style: str = "highlight"
    prefer_gemini: bool = True
    target_aspect: AspectRatio = "16:9"
    whisper_model: str = "base"
    transcript_language: Literal["auto", "hinglish", "en", "hi"] = "auto"
    enable_internet_broll: bool = True
    target_duration_sec: Optional[int] = Field(default=None, ge=5, le=3600)
    short_window_start: Optional[float] = Field(default=None, ge=0.0)
    short_window_end: Optional[float] = Field(default=None, gt=0.0)


class YouTubeToShortsRequest(BaseModel):
    youtube_url: Optional[str] = None
    local_video_id: Optional[str] = None
    rights_confirmed: bool = False
    duration_preset: Literal[15, 30, 45, 60] = 30
    max_shorts: int = Field(default=3, ge=1, le=10)
    face_tracking: bool = True
    subtitle_template: Literal["fintalks_glow", "highlight", "word_pop", "punchy", "studio", "minimal"] = "fintalks_glow"
    hook_text: Optional[str] = None
    cta_text: Optional[str] = None
    zoom_animation: bool = True
    enable_motion_overlays: bool = True
    style_profile_id: Optional[str] = None
    prefer_gemini: bool = True
    whisper_model: str = "base"
    transcript_language: Literal["auto", "hinglish", "en", "hi"] = "auto"
    enable_internet_broll: bool = True
    target_duration_sec: Optional[int] = Field(default=None, ge=5, le=3600)
    short_window_start: Optional[float] = Field(default=None, ge=0.0)
    short_window_end: Optional[float] = Field(default=None, gt=0.0)
    auto_render: bool = True


class ShortAdjustRenderRequest(BaseModel):
    video_id: str
    start_time: float = Field(..., ge=0.0)
    end_time: float = Field(..., gt=0.0)
    title: str = Field(default="Short Clip", max_length=120)
    face_tracking: bool = True
    subtitle_template: Literal["fintalks_glow", "highlight", "word_pop", "punchy", "studio", "minimal"] = "fintalks_glow"
    hook_text: Optional[str] = None
    cta_text: Optional[str] = None
    zoom_animation: bool = True
    enable_motion_overlays: bool = True
    enable_internet_broll: bool = True
    transcript_language: Literal["auto", "hinglish", "en", "hi"] = "auto"
    style_profile_id: Optional[str] = None
    music_video_path: Optional[str] = None
    music_volume: float = Field(default=0.18, ge=0.0, le=1.0)
    resolution: Literal["shorts_1080p", "shorts_2k"] = "shorts_1080p"


class SeoGenerateRequest(BaseModel):
    video_id: str
    topic_hint: str = ""
    prefer_gemini: bool = True


class ThumbnailComposeRequest(BaseModel):
    video_id: str
    timestamp: float = Field(default=1.0, ge=0.0)
    headline: str = Field(default="", max_length=80)
    subheadline: str = Field(default="", max_length=80)
    layout: Literal["bold_left", "center_badge", "split_contrast", "clean_frame"] = "bold_left"
    accent_color: str = "#F59E0B"


class YouTubeUploadRequest(BaseModel):
    video_id: str
    channel_id: str = ""
    channel_title: str = ""
    title: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    tags: List[str] = Field(default_factory=list)
    category_id: str = "22"
    privacy_status: PrivacyStatus = "private"
    made_for_kids: bool = False
    thumbnail_path: Optional[str] = None
    playlist_id: Optional[str] = None
    publish_at: Optional[str] = None
    explicit_confirm: bool = False


class YouTubeScheduleCreateRequest(BaseModel):
    video_id: str = ""
    source_job_id: str = ""
    channel_id: str = ""
    channel_title: str = ""
    playlist_id: str = ""
    title: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    tags: List[str] = Field(default_factory=list)
    category_id: str = "22"
    privacy_status: PrivacyStatus = "private"
    made_for_kids: bool = False
    thumbnail_path: Optional[str] = None
    scheduled_for: str = Field(..., min_length=8)
    schedule_mode: Literal["youtube_native", "local_auto_queue"] = "local_auto_queue"
    explicit_confirm: bool = False


class YouTubeScheduleUpdateRequest(BaseModel):
    scheduled_for: Optional[str] = None
    title: Optional[str] = Field(default=None, max_length=100)
    privacy_status: Optional[PrivacyStatus] = None
    channel_id: Optional[str] = None
    channel_title: Optional[str] = None
    status: Optional[Literal["scheduled", "cancelled"]] = None


DirectorAssetCategory = Literal[
    "sound_effect",
    "broll_video",
    "pip_media",
    "overlay_sticker",
    "bgm",
    "logo_brand",
    "reference_visual",
]
DirectorStorageMode = Literal["temporary", "permanent"]
DirectorMode = Literal["full_auto", "ai_assisted", "manual"]
PipLayout = Literal["pip", "card", "before_after", "split_screen", "corner", "fullscreen"]
AnimationType = Literal["none", "fade", "slide_left", "slide_right", "slide_up", "slide_down", "scale", "zoom", "pop"]


def build_pro_director_tracks() -> List[TimelineTrack]:
    """Full non-destructive multi-track layout used by AI Smart Media Director."""
    return [
        TimelineTrack(id="v1", name="Main Video", kind="video"),
        TimelineTrack(id="v2", name="B-Roll", kind="overlay"),
        TimelineTrack(id="v3_pip_img", name="PIP Images", kind="overlay"),
        TimelineTrack(id="v3_pip_vid", name="PIP Videos", kind="overlay"),
        TimelineTrack(id="v4_gfx", name="Motion Graphics", kind="overlay"),
        TimelineTrack(id="v5_stickers", name="Stickers & Logos", kind="overlay"),
        TimelineTrack(id="s1", name="Subtitles", kind="subtitle"),
        TimelineTrack(id="s2_ovr", name="Text Overlays", kind="subtitle"),
        TimelineTrack(id="a1", name="Main Dialogue", kind="audio"),
        TimelineTrack(id="a2", name="Sound Effects", kind="audio"),
        TimelineTrack(id="a3_bgm", name="Background Music", kind="audio"),
        TimelineTrack(id="a4_vo", name="Voiceovers", kind="audio"),
    ]


class DirectorControls(BaseModel):
    mode: DirectorMode = "ai_assisted"
    effect_intensity: float = Field(default=0.65, ge=0.0, le=1.0)
    broll_frequency: float = Field(default=0.6, ge=0.0, le=1.0)
    sfx_frequency: float = Field(default=0.55, ge=0.0, le=1.0)
    pip_size: float = Field(default=0.28, ge=0.12, le=0.55)
    animation_speed: float = Field(default=1.0, ge=0.4, le=2.0)
    transition_intensity: float = Field(default=0.6, ge=0.0, le=1.0)
    music_volume: float = Field(default=0.16, ge=0.0, le=0.6)
    subtitle_position: Literal["bottom", "center", "top"] = "bottom"
    max_overlay_count: int = Field(default=12, ge=0, le=50)
    prefer_gemini: bool = True
    whisper_model: str = "base"
    transcript_language: Literal["auto", "hinglish", "en", "hi"] = "auto"


class DirectorPlacement(BaseModel):
    id: str
    asset_id: str
    asset_name: str = ""
    category: DirectorAssetCategory
    asset_type: str
    start_time: float = Field(..., ge=0.0)
    end_time: float = Field(..., gt=0.0)
    source_trim_start: float = Field(default=0.0, ge=0.0)
    source_trim_end: Optional[float] = None
    track_type: Literal["video", "audio", "overlay"]
    track_id: str
    placement_type: str
    volume: float = Field(default=0.7, ge=0.0, le=2.0)
    fade_in: float = Field(default=0.12, ge=0.0, le=5.0)
    fade_out: float = Field(default=0.25, ge=0.0, le=5.0)
    pan: float = Field(default=0.0, ge=-1.0, le=1.0)
    pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)
    duck_dialogue: bool = True
    scale: float = Field(default=1.0, ge=0.08, le=2.0)
    opacity: float = Field(default=1.0, ge=0.05, le=1.0)
    x: float = Field(default=0.72, ge=0.0, le=1.0)
    y: float = Field(default=0.2, ge=0.0, le=1.0)
    rotation: float = Field(default=0.0, ge=-180.0, le=180.0)
    border_radius: int = Field(default=18, ge=0, le=120)
    shadow: bool = True
    pip_layout: PipLayout = "pip"
    animation_in: AnimationType = "pop"
    animation_out: AnimationType = "fade"
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    signal_breakdown: Dict[str, float] = Field(default_factory=dict)
    reason: str = ""
    approved: bool = False


class CustomAssetUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=140)
    description: Optional[str] = Field(default=None, max_length=1000)
    tags: Optional[List[str]] = None
    category: Optional[DirectorAssetCategory] = None
    storage_mode: Optional[DirectorStorageMode] = None


class DirectorAnalyzePlanRequest(BaseModel):
    project_id: str
    video_id: str
    controls: DirectorControls = Field(default_factory=DirectorControls)


class DirectorPlacementPatchRequest(BaseModel):
    start_time: Optional[float] = Field(default=None, ge=0.0)
    end_time: Optional[float] = Field(default=None, gt=0.0)
    source_trim_start: Optional[float] = Field(default=None, ge=0.0)
    source_trim_end: Optional[float] = None
    volume: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    fade_in: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    fade_out: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    pan: Optional[float] = Field(default=None, ge=-1.0, le=1.0)
    pitch_semitones: Optional[float] = Field(default=None, ge=-6.0, le=6.0)
    duck_dialogue: Optional[bool] = None
    scale: Optional[float] = Field(default=None, ge=0.08, le=2.0)
    opacity: Optional[float] = Field(default=None, ge=0.05, le=1.0)
    x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    y: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    rotation: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    border_radius: Optional[int] = Field(default=None, ge=0, le=120)
    shadow: Optional[bool] = None
    pip_layout: Optional[PipLayout] = None
    animation_in: Optional[AnimationType] = None
    animation_out: Optional[AnimationType] = None
    approved: Optional[bool] = None


class DirectorManualPlacementRequest(BaseModel):
    project_id: str
    asset_id: str
    start_time: float = Field(..., ge=0.0)
    end_time: Optional[float] = Field(default=None, gt=0.0)
    pip_layout: PipLayout = "pip"
    x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    y: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    scale: Optional[float] = Field(default=None, ge=0.08, le=2.0)
    volume: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    animation_in: AnimationType = "pop"
    animation_out: AnimationType = "fade"


class DirectorApplyPlanRequest(BaseModel):
    project_id: str
    plan_id: Optional[str] = None
    apply_approved_only: bool = True
    trigger_preview_render: bool = False


# ── V3 Studio Schemas (Modules 1 - 17) ──


class CreativeDirectorProfile(BaseModel):
    target_audience: str = "YouTube & Reels Creators"
    content_category: str = "Educational / Explainer"
    pacing: Literal["fast", "balanced", "cinematic_slow"] = "balanced"
    tone: str = "Engaging, Clear & Authoritative"
    color_intent: str = "vibrant_creator"
    caption_style: str = "fintalks_glow"
    enable_broll: bool = True
    enable_sfx: bool = True
    enable_zoom_effects: bool = True
    enable_graphics: bool = True
    enable_voice_polish: bool = True
    enable_face_tracking: bool = False
    background_blur: float = Field(default=0.0, ge=0.0, le=1.0)
    music_volume: float = Field(default=0.16, ge=0.0, le=0.5)
    style_profile_id: Optional[str] = None
    brand_kit_id: Optional[str] = None


class CreativeDirectorRunRequest(BaseModel):
    project_id: str
    video_id: str
    prompt: str = Field(..., min_length=2, max_length=2000)
    profile_override: Optional[CreativeDirectorProfile] = None
    auto_apply: bool = False
    prefer_gemini: bool = True


class StoryboardReorderRequest(BaseModel):
    project_id: str
    ordered_scene_ids: List[str]
    apply_to_timeline: bool = True


class MulticamAnalyzeRequest(BaseModel):
    project_id: str
    camera_video_ids: List[str] = Field(..., min_length=2, max_length=4)
    min_switch_sec: float = Field(default=4.5, ge=2.0, le=20.0)


class MulticamApplyRequest(BaseModel):
    project_id: str
    manual_offsets_sec: Optional[Dict[str, float]] = None
    min_switch_sec: float = Field(default=4.5, ge=2.0, le=20.0)


class SpeechAnalyzeRequest(BaseModel):
    project_id: str
    video_id: str
    min_pause_sec: float = Field(default=0.75, ge=0.25, le=4.0)
    cut_sensitivity: float = Field(default=0.55, ge=0.1, le=1.0)
    remove_fillers: bool = True
    remove_repetitions: bool = True
    whisper_model: str = "base"
    transcript_language: Literal["auto", "hinglish", "en", "hi"] = "auto"


class SpeechApplyRequest(BaseModel):
    project_id: str
    approved_cut_ids: Optional[List[str]] = None
    add_jump_cut_zoom: bool = True


class VoiceFxSettings(BaseModel):
    enabled: bool = True
    preset: Literal["custom", "studio_podcast", "crisp_creator", "broadcast_warm", "clean_minimal"] = "studio_podcast"
    noise_reduction: float = Field(default=0.6, ge=0.0, le=1.0)
    echo_reduction: float = Field(default=0.35, ge=0.0, le=1.0)
    highpass_hz: int = Field(default=85, ge=0, le=200)
    eq_warmth_db: float = Field(default=2.0, ge=-6.0, le=6.0)
    eq_presence_db: float = Field(default=2.5, ge=-6.0, le=8.0)
    de_ess_strength: float = Field(default=0.45, ge=0.0, le=1.0)
    compression_ratio: float = Field(default=3.0, ge=1.0, le=8.0)
    limiter_db: float = Field(default=-1.2, ge=-6.0, le=-0.1)
    breath_gate: float = Field(default=0.25, ge=0.0, le=1.0)
    loudness_lufs: float = Field(default=-14.0, ge=-24.0, le=-10.0)


class ExplainerGraphicItem(BaseModel):
    label: str
    value: float = 0.0
    sublabel: str = ""


class ExplainerGraphicSpec(BaseModel):
    template: Literal[
        "bar_chart",
        "pie_chart",
        "timeline_steps",
        "location_route_map",
        "process_diagram",
        "number_counter",
        "comparison_card",
        "stat_highlight_card",
    ]
    title: str
    subtitle: str = ""
    items: List[ExplainerGraphicItem] = Field(default_factory=list)
    accent_color: str = "#F59E0B"
    start_time: float = Field(default=1.0, ge=0.0)
    duration: float = Field(default=4.0, ge=1.0, le=15.0)
    x: float = Field(default=0.64, ge=0.0, le=0.9)
    y: float = Field(default=0.1, ge=0.0, le=0.9)
    scale: float = Field(default=0.32, ge=0.15, le=0.9)
    project_id: Optional[str] = None


class ShotMatchRequest(BaseModel):
    project_id: str
    reference_video_id: str
    match_strength: float = Field(default=0.65, ge=0.0, le=1.0)
    exposure_adjust: float = Field(default=1.0, ge=0.0, le=1.5)
    temp_adjust: float = Field(default=1.0, ge=0.0, le=1.5)
    contrast_adjust: float = Field(default=1.0, ge=0.0, le=1.5)
    saturation_adjust: float = Field(default=1.0, ge=0.0, le=1.5)
    protect_skin_tones: bool = True
    apply_to_timeline: bool = True


class SubtitleTranslateRequest(BaseModel):
    video_id: str
    project_id: Optional[str] = None
    target_language: Literal["en", "hi", "hinglish", "es", "fr"] = "en"
    prefer_gemini: bool = True


class BrandKitProfileRequest(BaseModel):
    id: Optional[str] = None
    name: str = Field(..., min_length=1, max_length=100)
    channel_handle: str = ""
    logo_path: str = ""
    watermark_enabled: bool = False
    watermark_position: Literal["top_left", "top_right", "bottom_left", "bottom_right"] = "top_right"
    primary_color: str = "#6366F1"
    secondary_color: str = "#F59E0B"
    font_family: str = "Segoe UI Bold"
    subtitle_template: str = "fintalks_glow"
    intro_path: str = ""
    outro_path: str = ""
    lower_third_style: str = "glass_card"
    cta_text: str = "Subscribe for more!"
    thumbnail_layout: Literal["bold_left", "center_badge", "split_contrast", "clean_frame"] = "bold_left"
    export_defaults: Dict[str, Any] = Field(default_factory=lambda: {"resolution": "1080p", "codec": "h264", "quality": "balanced"})
    is_default: bool = False


class MultiPlatformAdaptRequest(BaseModel):
    project_id: str
    platforms: List[
        Literal["youtube_landscape_16_9", "youtube_shorts_9_16", "instagram_reels_9_16", "instagram_feed_4_5", "square_1_1"]
    ]
    create_child_projects: bool = True
    render_exports: bool = False


class BatchQueueCreateRequest(BaseModel):
    title: str = "Studio Batch Queue"
    action_type: Literal["render", "auto_edit", "shorts", "subtitles", "thumbnail_seo"]
    items: List[Dict[str, Any]] = Field(..., min_length=1, max_length=25)


class ProxyGenerateRequest(BaseModel):
    video_id: str
    resolution: Literal["360p", "480p", "720p"] = "480p"


class QcFixApplyRequest(BaseModel):
    project_id: str
    approved_fix_ids: List[str] = Field(default_factory=list)


# ── Master Agent Control Center & Tool Registry Schemas ──

OrchestratorMode = Literal["auto_pilot", "manual_control", "hybrid"]


class ResourceLimits(BaseModel):
    max_concurrent_tasks: int = Field(default=3, ge=1, le=6)
    task_timeout_sec: int = Field(default=600, ge=30, le=3600)
    max_retries: int = Field(default=1, ge=0, le=3)
    prefer_gpu: bool = True


class WorkflowPlanRequest(BaseModel):
    project_id: Optional[str] = None
    video_id: str
    mode: OrchestratorMode = "auto_pilot"
    prompt: str = "Edit this video professionally with clean pacing, subtitles, zoom motion, balanced audio, and final QC."
    profile_id: Optional[str] = None
    enabled_agents: Optional[List[str]] = None
    selected_tools: Optional[Dict[str, str]] = None
    selected_models: Optional[Dict[str, str]] = None
    editing_prefs: Dict[str, Any] = Field(default_factory=dict)
    render_prefs: Dict[str, Any] = Field(default_factory=dict)
    resource_limits: ResourceLimits = Field(default_factory=ResourceLimits)
    auto_start: bool = False


class WorkflowNodeApprovalRequest(BaseModel):
    approved_node_ids: Optional[List[str]] = None
    skipped_node_ids: Optional[List[str]] = None
    auto_render: bool = False


class AgentProfileSaveRequest(BaseModel):
    id: Optional[str] = None
    name: str = Field(..., min_length=2, max_length=100)
    description: str = ""
    enabled_agents: List[str] = Field(default_factory=list)
    preferred_models: Dict[str, str] = Field(default_factory=dict)
    enabled_tools: List[str] = Field(default_factory=list)
    editing_prefs: Dict[str, Any] = Field(default_factory=dict)
    render_prefs: Dict[str, Any] = Field(default_factory=dict)
    qc_prefs: Dict[str, Any] = Field(default_factory=dict)


class ToolActionRequest(BaseModel):
    action: Literal["verify", "install", "update", "repair", "uninstall"]
    explicit_confirm: bool = False


class AppStoreInstallRequest(BaseModel):
    kind: Literal["tool", "whisper_model", "ollama_model", "vision_model"] = "tool"
    target_id: str
    action: Literal["install", "update", "repair", "uninstall"] = "install"
    explicit_confirm: bool = False


class ToolSelectRequest(BaseModel):
    require_subtitles: bool = True
    require_scene_detect: bool = True
    require_cutting_render: bool = True
    require_motion_graphics: bool = False
    require_3d_graphics: bool = False
    require_enhancement: bool = False
    require_slow_motion: bool = False
    require_audio_separation: bool = False
    require_object_tracking: bool = False
    require_ai_reasoning: bool = True
    manual_overrides: Dict[str, str] = Field(default_factory=dict)
