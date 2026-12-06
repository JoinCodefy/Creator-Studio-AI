export type PageId =
  | 'home'
  | 'projects'
  | 'editor'
  | 'ai_studio'
  | 'obs_live'
  | 'media'
  | 'templates'
  | 'brand_kit'
  | 'render_queue'
  | 'publish'
  | 'tools_agents'
  | 'settings'
  | 'export';

export type VideoCategory = 'raw' | 'edited' | 'final_1080p' | 'final_2k' | 'shorts' | 'reference';

export interface VideoRecord {
  id: string;
  title: string;
  file_path: string;
  category: VideoCategory;
  duration: number;
  width: number;
  height: number;
  fps: number;
  codec: string;
  audio_codec: string;
  bitrate: number;
  file_size: number;
  created_at: string;
  modified_at: string;
  status: string;
  youtube_status: string;
  thumbnail_path?: string | null;
  transcript_path?: string | null;
  metadata: Record<string, any>;
  missing: boolean;
}

export interface Keyframe {
  time: number;
  property: 'scale' | 'x' | 'y' | 'opacity' | 'volume';
  value: number;
}

export type ProTransitionType =
  | 'none'
  | 'crossfade'
  | 'fade'
  | 'zoom'
  | 'whip_left'
  | 'whip_right'
  | 'slide_up'
  | 'flash_white'
  | 'radial'
  | 'motion_blur'
  | 'pixelize'
  | 'dissolve';

export interface TimelineClip {
  id: string;
  track_id: string;
  source_path: string;
  video_id?: string | null;
  label: string;
  clip_type: 'video' | 'audio' | 'subtitle' | 'text' | 'broll' | 'pip' | 'overlay' | 'sticker' | 'logo' | 'motion_gfx' | 'voiceover';
  source_start: number;
  source_end: number;
  timeline_start: number;
  speed: number;
  volume: number;
  transition_in: ProTransitionType;
  transition_duration: number;
  crop?: { x: number; y: number; w: number; h: number } | null;
  color: {
    brightness: number;
    contrast: number;
    saturation: number;
    gamma: number;
    blur: number;
    glow: number;
    vignette?: number;
    sharpen?: number;
    grain?: number;
    shake?: number;
  };
  lut_preset: 'none' | 'cinematic_warm' | 'teal_orange' | 'vibrant_creator' | 'bw_dramatic';
  text_overlay?: {
    text?: string;
    font_size?: number;
    color?: string;
    y?: string;
    broll_kind?: string;
    label?: string;
    overlay_w_ratio?: number;
    overlay_x?: string;
    overlay_y?: string;
  } | null;
  keyframes: Keyframe[];
  zoom_effect: 'none' | 'subtle' | 'punch_in' | 'slow_push' | 'zoom_out';
  overlay_style?: Record<string, any> | null;
  audio_fx?: Record<string, any> | null;
}

export interface TimelineStateV3Extensions {
  voice_fx?: Record<string, any> | null;
  face_tracking_enabled?: boolean;
  background_blur?: number;
  shot_match?: Record<string, any> | null;
  brand_kit_id?: string | null;
}

export interface TimelineTrack {
  id: string;
  name: string;
  kind: 'video' | 'audio' | 'overlay' | 'subtitle';
  muted: boolean;
  locked: boolean;
}

export interface TimelineState extends TimelineStateV3Extensions {
  width: number;
  height: number;
  fps: number;
  aspect_ratio: '16:9' | '9:16' | '1:1' | '4:5';
  noise_reduction: boolean;
  normalize_audio: boolean;
  subtitle_style: string;
  tracks: TimelineTrack[];
  clips: TimelineClip[];
  target_duration_sec?: number | null;
}

export interface ProjectRecord {
  id: string;
  name: string;
  mode: 'fully_automatic' | 'ai_assisted' | 'manual';
  source_video_id?: string | null;
  style_profile_id?: string | null;
  timeline: TimelineState;
  undo_stack: TimelineState[];
  redo_stack: TimelineState[];
  width: number;
  height: number;
  fps: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface StyleProfile {
  id: string;
  name: string;
  description: string;
  reference_video_ids: string[];
  metrics: Record<string, any>;
  ai_profile: Record<string, any>;
  created_at: string;
  updated_at: string;
}

export interface JobRecord {
  id: string;
  job_type: string;
  title: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  progress: number;
  stage: string;
  agent_name: string;
  payload: Record<string, any>;
  result: Record<string, any>;
  error_text: string;
  created_at: string;
  updated_at: string;
}

export interface AgentInfo {
  name: string;
  role: string;
  engine: string;
  status: 'idle' | 'working';
  current_task?: string | null;
}

export interface AgentLog {
  id: number;
  job_id?: string | null;
  agent_name: string;
  level: string;
  message: string;
  structured: Record<string, any>;
  created_at: string;
}

export interface QCReport {
  id: string;
  target_path: string;
  project_id?: string | null;
  passed: boolean;
  issues: Array<{ severity: string; check: string; message: string }>;
  checks: Record<string, any>;
  created_at: string;
}

export interface GeminiSettings {
  has_api_key: boolean;
  api_key_masked: string;
  enabled: boolean;
  selected_model: string;
  local_fallback_enabled: boolean;
  allow_cloud_media_upload: boolean;
  quota_exhausted: boolean;
  quota_exhausted_reason: string;
  billing_policy: string;
  rate_limit_docs_url: string;
}

export type DirectorAssetCategory =
  | 'sound_effect'
  | 'broll_video'
  | 'pip_media'
  | 'overlay_sticker'
  | 'bgm'
  | 'logo_brand'
  | 'reference_visual';

export type DirectorStorageMode = 'temporary' | 'permanent';
export type DirectorMode = 'full_auto' | 'ai_assisted' | 'manual';

export interface CustomAssetRecord {
  id: string;
  project_id?: string | null;
  category: DirectorAssetCategory;
  storage_mode: DirectorStorageMode;
  name: string;
  original_filename: string;
  file_path: string;
  preview_path: string;
  mime_type: string;
  asset_format: string;
  file_size: number;
  duration: number;
  width: number;
  height: number;
  fps: number;
  has_alpha: boolean;
  has_audio: boolean;
  description: string;
  tags: string[];
  analysis: Record<string, any>;
  created_at: string;
  updated_at: string;
}

export interface DirectorControls {
  mode: DirectorMode;
  effect_intensity: number;
  broll_frequency: number;
  sfx_frequency: number;
  pip_size: number;
  animation_speed: number;
  transition_intensity: number;
  music_volume: number;
  subtitle_position: 'bottom' | 'center' | 'top';
  max_overlay_count: number;
  prefer_gemini: boolean;
  whisper_model: string;
  transcript_language: 'auto' | 'hinglish' | 'en' | 'hi';
}

export interface DirectorPlacement {
  id: string;
  asset_id: string;
  asset_name: string;
  category: DirectorAssetCategory;
  asset_type: string;
  start_time: number;
  end_time: number;
  source_trim_start: number;
  source_trim_end?: number | null;
  track_type: 'video' | 'audio' | 'overlay';
  track_id: string;
  placement_type: string;
  volume: number;
  fade_in: number;
  fade_out: number;
  pan: number;
  pitch_semitones: number;
  duck_dialogue: boolean;
  scale: number;
  opacity: number;
  x: number;
  y: number;
  rotation: number;
  border_radius: number;
  shadow: boolean;
  pip_layout: 'pip' | 'card' | 'before_after' | 'split_screen' | 'corner' | 'fullscreen';
  animation_in: string;
  animation_out: string;
  confidence: number;
  signal_breakdown: Record<string, number>;
  reason: string;
  approved: boolean;
}

export interface DirectorPlanRecord {
  id: string;
  project_id: string;
  video_id: string;
  mode: DirectorMode;
  controls: DirectorControls;
  video_analysis: Record<string, any>;
  placements: DirectorPlacement[];
  qc_report: {
    passed?: boolean;
    score?: number;
    summary?: string;
    checks?: Record<string, any>;
    issues?: Array<{ severity: string; code: string; message: string }>;
  };
  applied: boolean;
  preview_output_path: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export type OrchestratorMode = 'auto_pilot' | 'manual_control' | 'hybrid';

export interface SpecialistAgentMeta {
  id: string;
  name: string;
  role: string;
  category: string;
  default_tool: string;
  fallback_tool: string;
  uses_llm: boolean;
  description: string;
}

export interface WorkflowNodeRecord {
  id: string;
  step_index: number;
  name: string;
  role: string;
  category: string;
  enabled: boolean;
  depends_on: string[];
  requires_approval: boolean;
  approved: boolean;
  status: 'waiting' | 'running' | 'completed' | 'failed' | 'paused' | 'waiting_for_approval' | 'skipped';
  tool_used: string;
  model_used: string;
  retries: number;
  started_at?: string | null;
  finished_at?: string | null;
  duration_sec: number;
  message: string;
  outputs: Record<string, any>;
  error: string;
}

export interface AgentWorkflowRecord {
  id: string;
  project_id: string;
  video_id: string;
  mode: OrchestratorMode;
  prompt: string;
  profile_id: string;
  resource_limits: Record<string, any>;
  selected_tools: Record<string, string>;
  selected_models: Record<string, string>;
  nodes: WorkflowNodeRecord[];
  logs: string[];
  status: string;
  paused: boolean;
  progress: number;
  error_text: string;
  created_at: string;
  updated_at: string;
}

export interface AgentProfileRecord {
  id: string;
  name: string;
  description: string;
  enabled_agents: string[];
  preferred_models: Record<string, string>;
  enabled_tools: string[];
  editing_prefs: Record<string, any>;
  render_prefs: Record<string, any>;
  qc_prefs: Record<string, any>;
  is_builtin: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface ToolRegistryEntry {
  id: string;
  name: string;
  category: string;
  installed: boolean;
  functional: boolean;
  version?: string | null;
  location?: string | null;
  health: 'healthy' | 'needs_setup' | 'not_installed';
  compatibility: string;
  install_method: 'pip' | 'winget' | 'builtin' | 'manual_download';
  pip_package?: string | null;
  winget_id?: string | null;
  core_protected: boolean;
  license_spdx: string;
  docs_url: string;
  description: string;
  notes: string;
}
