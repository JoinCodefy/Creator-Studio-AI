import { getClientGeminiKey, getClientSessionId, getEngineBaseUrl } from '../utils/clientStorage';

export class ApiError extends Error {
  code?: string;
  detail?: any;
  constructor(message: string, code?: string, detail?: any) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.detail = detail;
  }
}

export function getApiBase(): string {
  return getEngineBaseUrl();
}

export function resolveYoutubeOAuthRedirectUri(): string {
  const apiBase = getApiBase();
  if (apiBase) return `${apiBase}/api/youtube/oauth/callback`;
  if (typeof window !== 'undefined' && window.location.origin.startsWith('http')) {
    return `${window.location.origin}/api/youtube/oauth/callback`;
  }
  return 'http://127.0.0.1:3000/api/youtube/oauth/callback';
}

export function apiUrl(path: string): string {
  if (!path) return '';
  if (path.startsWith('http://') || path.startsWith('https://') || path.startsWith('blob:') || path.startsWith('data:')) {
    return path;
  }
  const base = getApiBase();
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  return `${base}${cleanPath}`;
}

export async function probeEngineHealth(baseUrl: string, timeoutMs = 1800): Promise<any | null> {
  const clean = baseUrl.trim().replace(/\/$/, '');
  const target = clean ? `${clean}/api/system/health` : '/api/system/health';
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(target, {
      method: 'GET',
      signal: ctrl.signal,
      headers: { 'X-Client-Session-Id': getClientSessionId() },
    });
    if (!res.ok) return null;
    const ct = res.headers.get('content-type') || '';
    if (!ct.includes('application/json')) return null;
    return await res.json();
  } catch {
    return null;
  } finally {
    window.clearTimeout(timer);
  }
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const fullUrl = apiUrl(url);
  const headers: Record<string, string> = {
    'X-Client-Session-Id': getClientSessionId(),
  };
  if (!(options?.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
  }
  const byokKey = getClientGeminiKey();
  if (byokKey) {
    headers['X-Gemini-Api-Key'] = byokKey;
  }
  const mergedHeaders = options?.headers ? { ...headers, ...(options.headers as Record<string, string>) } : headers;
  const res = await fetch(fullUrl, {
    ...options,
    headers: mergedHeaders,
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    let code: string | undefined;
    let detail: any;
    const raw = await res.text().catch(() => '');
    if (raw) {
      try {
        const err = JSON.parse(raw);
        detail = err.detail;
        if (detail && typeof detail === 'object') {
          msg = detail.message || JSON.stringify(detail);
          code = detail.code;
        } else {
          msg = detail || err.message || msg;
        }
      } catch {
        msg = raw;
      }
    }
    throw new ApiError(msg, code, detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  // System & Hardware
  health: () => request<{ status: string; app: string; version: string }>('/api/system/health'),
  hardware: () => request<any>('/api/system/hardware'),
  storage: () => request<any>('/api/system/storage'),
  agents: () => request<{ agents: any[]; jobs: any[]; logs: any[] }>('/api/system/agents'),
  jobs: () => request<{ jobs: any[] }>('/api/system/jobs'),
  getJob: (id: string) => request<any>(`/api/system/jobs/${id}`),
  cancelJob: (id: string) => request<any>(`/api/system/jobs/${id}/cancel`, { method: 'POST' }),
  retryJob: (id: string) => request<any>(`/api/system/jobs/${id}/retry`, { method: 'POST' }),
  deleteJob: (id: string, force = false) =>
    request<{ deleted: boolean; job_id: string }>(`/api/system/jobs/${encodeURIComponent(id)}${force ? '?force=true' : ''}`, {
      method: 'DELETE',
    }),
  clearJobs: (scope: 'failed' | 'completed' | 'finished' = 'failed', job_type?: string) => {
    const q = new URLSearchParams({ scope });
    if (job_type) q.set('job_type', job_type);
    return request<{ deleted_count: number; scope: string }>(`/api/system/jobs?${q.toString()}`, { method: 'DELETE' });
  },
  getBrandKit: () => request<{ brand_kit: any }>('/api/system/brand-kit'),
  updateBrandKit: (payload: any) =>
    request<{ brand_kit: any }>('/api/system/brand-kit', { method: 'PUT', body: JSON.stringify(payload) }),
  getCacheOverview: () => request<any>('/api/system/cache'),
  clearCache: () => request<{ cleared_files: number; reclaimed_mb: number }>('/api/system/cache/clear', { method: 'POST' }),
  setWorkspaceDir: (workspace_dir: string) =>
    request<any>('/api/system/workspace', { method: 'POST', body: JSON.stringify({ workspace_dir }) }),
  prepareWhisper: (model_size: 'tiny' | 'base' | 'small') =>
    request<any>('/api/system/whisper/prepare', { method: 'POST', body: JSON.stringify({ model_size }) }),
  runQc: (params: { video_id?: string; project_id?: string }) => {
    const q = new URLSearchParams();
    if (params.video_id) q.set('video_id', params.video_id);
    if (params.project_id) q.set('project_id', params.project_id);
    return request<any>(`/api/system/qc?${q.toString()}`, { method: 'POST' });
  },
  listQc: () => request<{ reports: any[] }>('/api/system/qc'),

  // Library
  scanLibrary: (pruneMissing = true) =>
    request<any>(`/api/library/scan?prune_missing=${pruneMissing}`, { method: 'POST' }),
  listVideos: (category?: string, search?: string) => {
    const q = new URLSearchParams();
    if (category) q.set('category', category);
    if (search) q.set('search', search);
    q.set('include_missing', 'false');
    return request<{ videos: any[] }>(`/api/library/videos?${q.toString()}`);
  },
  importUpload: (
    file: File,
    category = 'raw',
    title?: string,
    onProgress?: (pct: number, loaded: number, total: number) => void
  ): Promise<any> => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('category', category);
    if (title) fd.append('title', title);
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', apiUrl('/api/library/import-upload'));
      xhr.setRequestHeader('X-Client-Session-Id', getClientSessionId());
      const byokKey = getClientGeminiKey();
      if (byokKey) xhr.setRequestHeader('X-Gemini-Api-Key', byokKey);
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && onProgress) {
          onProgress(Math.round((ev.loaded / ev.total) * 100), ev.loaded, ev.total);
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText));
          } catch {
            reject(new ApiError('Invalid JSON response from upload server'));
          }
        } else {
          let msg = `Upload failed (HTTP ${xhr.status})`;
          try {
            const err = JSON.parse(xhr.responseText);
            msg = typeof err.detail === 'string' ? err.detail : err.detail?.message || msg;
          } catch {
            if (xhr.responseText) msg = xhr.responseText;
          }
          reject(new ApiError(msg));
        }
      };
      xhr.onerror = () => reject(new ApiError('Network error while uploading video. Check that local server is running.'));
      xhr.send(fd);
    });
  },
  importPath: (path: string, category = 'raw', title?: string, copy_file = false) =>
    request<any>('/api/library/import-path', {
      method: 'POST',
      body: JSON.stringify({ path, category, title, copy_file }),
    }),
  recoverVideo: (id: string, new_path?: string) =>
    request<any>(`/api/library/videos/${id}/recover`, {
      method: 'POST',
      body: JSON.stringify({ new_path }),
    }),
  deleteVideo: (id: string, confirmed: boolean, delete_file_from_disk = true) =>
    request<any>(`/api/library/videos/${id}`, {
      method: 'DELETE',
      body: JSON.stringify({ confirmed, delete_file_from_disk }),
    }),
  openVideoFolder: (id: string) =>
    request<{ opened: boolean; path: string; folder: string }>(`/api/library/videos/${id}/open-folder`, {
      method: 'POST',
    }),

  // Projects & Timeline
  listProjects: () => request<{ projects: any[] }>('/api/projects'),
  createProject: (payload: any) =>
    request<any>('/api/projects', { method: 'POST', body: JSON.stringify(payload) }),
  getProject: (id: string) => request<any>(`/api/projects/${id}`),
  renameProject: (id: string, name: string) =>
    request<any>(`/api/projects/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  deleteProject: (id: string) => request<any>(`/api/projects/${id}`, { method: 'DELETE' }),
  brollAssetUrl: (path: string) => apiUrl(`/api/projects/broll-asset?path=${encodeURIComponent(path)}`),
  updateTimeline: (id: string, timeline: any) =>
    request<any>(`/api/projects/${id}/timeline`, {
      method: 'PUT',
      body: JSON.stringify({ timeline }),
    }),
  undoTimeline: (id: string) => request<any>(`/api/projects/${id}/undo`, { method: 'POST' }),
  redoTimeline: (id: string) => request<any>(`/api/projects/${id}/redo`, { method: 'POST' }),
  previewProject: (id: string) =>
    request<{ project_id: string; preview_url: string; duration_seconds: number; elapsed_seconds: number }>(
      `/api/projects/${id}/preview`,
      { method: 'POST' }
    ),
  applyStyleToProject: (projectId: string, styleId: string) =>
    request<any>(`/api/projects/${projectId}/apply-style/${styleId}`, { method: 'POST' }),
  proPolishProject: (projectId: string) =>
    request<any>(`/api/projects/${projectId}/pro-polish`, { method: 'POST' }),
  sfxPack: () => request<{ sfx: Array<{ id: string; label: string; filename: string; role: string; path: string }> }>('/api/projects/sfx-pack'),
  renderProject: (payload: any) =>
    request<any>('/api/projects/render', { method: 'POST', body: JSON.stringify(payload) }),

  // Gemini, Ollama, Styles, Auto-Edit, SEO, Thumbnails
  getGemini: () => request<any>('/api/ai/gemini/settings'),
  updateGemini: (payload: any) =>
    request<any>('/api/ai/gemini/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  testGemini: () => request<any>('/api/ai/gemini/test', { method: 'POST' }),
  resetGeminiQuota: () => request<any>('/api/ai/gemini/reset-quota-flag', { method: 'POST' }),
  listGeminiModels: () => request<{ models: any[] }>('/api/ai/gemini/models'),

  getOllama: () => request<any>('/api/ai/ollama/status'),
  updateOllama: (payload: any) =>
    request<any>('/api/ai/ollama/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  startOllama: () => request<any>('/api/ai/ollama/start', { method: 'POST' }),
  pullOllama: (model: string, consent_confirmed: boolean) =>
    request<any>('/api/ai/ollama/pull', {
      method: 'POST',
      body: JSON.stringify({ model, consent_confirmed }),
    }),

  listStyles: () => request<{ styles: any[] }>('/api/ai/styles'),
  analyzeStyle: (payload: any) =>
    request<any>('/api/ai/styles/analyze', { method: 'POST', body: JSON.stringify(payload) }),
  updateStyle: (id: string, payload: any) =>
    request<any>(`/api/ai/styles/${id}`, { method: 'PUT', body: JSON.stringify(payload) }),
  deleteStyle: (id: string) => request<any>(`/api/ai/styles/${id}`, { method: 'DELETE' }),

  autoEdit: (payload: any) =>
    request<any>('/api/ai/auto-edit', { method: 'POST', body: JSON.stringify(payload) }),
  transcribe: (video_id: string, model_size = 'small', language = 'auto') =>
    request<any>('/api/ai/transcribe', {
      method: 'POST',
      body: JSON.stringify({ video_id, model_size, language }),
    }),
  getTranscript: (video_id: string) => request<any>(`/api/ai/transcript/${video_id}`),
  updateTranscript: (
    video_id: string,
    segments: Array<{ id: number; start: number; end: number; text: string }>,
    project_id?: string | null
  ) =>
    request<any>(`/api/ai/transcript/${video_id}`, {
      method: 'PUT',
      body: JSON.stringify({ segments, project_id: project_id || null }),
    }),

  generateSeo: (payload: any) =>
    request<any>('/api/ai/seo', { method: 'POST', body: JSON.stringify(payload) }),
  thumbnailCandidates: (video_id: string) =>
    request<{ candidates: any[] }>(`/api/ai/thumbnails/candidates/${video_id}`),
  composeThumbnail: (payload: any) =>
    request<any>('/api/ai/thumbnails/compose', { method: 'POST', body: JSON.stringify(payload) }),

  // Shorts & 9:16 Unified Project Flow
  validateShortsSource: (payload: { youtube_url?: string; local_video_id?: string }) =>
    request<any>('/api/shorts/validate-source', { method: 'POST', body: JSON.stringify(payload) }),
  importYoutubeForProject: (payload: { youtube_url: string; rights_confirmed: boolean }) =>
    request<any>('/api/shorts/import-youtube', { method: 'POST', body: JSON.stringify(payload) }),
  generateShorts: (payload: any) =>
    request<any>('/api/shorts/generate', { method: 'POST', body: JSON.stringify(payload) }),
  renderOneShort: (payload: any) =>
    request<any>('/api/shorts/render-one', { method: 'POST', body: JSON.stringify(payload) }),
  createAndLaunch916ShortProject: async (opts: {
    name: string;
    video_id: string;
    target_duration_sec: number;
    style_profile_id?: string | null;
    subtitle_template?: string;
    hook_text?: string | null;
    cta_text?: string | null;
    auto_start?: boolean;
  }) => {
    const created = await api.createProject({
      name: opts.name,
      mode: 'fully_automatic',
      source_video_id: opts.video_id,
      style_profile_id: opts.style_profile_id || null,
      aspect_ratio: '9:16',
      width: 1080,
      height: 1920,
      fps: 30,
      target_duration_sec: opts.target_duration_sec,
    });
    const proj = created?.project || created;
    if (opts.auto_start !== false && proj?.id) {
      await api
        .controlPlanWorkflow({
          project_id: proj.id,
          video_id: opts.video_id,
          mode: 'auto_pilot',
          profile_id: 'prof_shorts',
          prompt: [
            `Create an engaging ${opts.target_duration_sec}s vertical 9:16 Short from the best highlight.`,
            opts.hook_text ? `Hook: ${opts.hook_text}.` : '',
            opts.cta_text ? `End CTA: ${opts.cta_text}.` : '',
          ]
            .filter(Boolean)
            .join(' '),
          editing_prefs: {
            aspect: '9:16',
            target_duration_sec: opts.target_duration_sec,
            subtitle_template: opts.subtitle_template || 'fintalks_glow',
            ...(opts.hook_text ? { hook_text: opts.hook_text } : {}),
            ...(opts.cta_text ? { cta_text: opts.cta_text } : {}),
            ...(opts.style_profile_id ? { style_profile_id: opts.style_profile_id } : {}),
          },
          render_prefs: {
            resolution: 'shorts_1080p',
            burn_subtitles: true,
            use_hardware_accel: true,
          },
          auto_start: true,
        })
        .catch(() => {});
    }
    return proj;
  },

  // YouTube
  youtubeStatus: () => request<any>('/api/youtube/status'),
  vercelGoogleOAuthStatus: async (): Promise<{ configured: boolean; mode: string; redirect_uri?: string }> => {
    try {
      const res = await fetch('/api/oauth/google/status', { cache: 'no-store' });
      const ct = res.headers.get('content-type') || '';
      if (!res.ok || !ct.includes('application/json')) {
        return { configured: false, mode: 'not_configured' };
      }
      return await res.json();
    } catch {
      return { configured: false, mode: 'not_configured' };
    }
  },
  importYoutubeOAuthToken: (payload: {
    token: string;
    refresh_token?: string;
    expiry?: string | null;
    expires_in?: number | null;
    scopes?: string[];
    relay_refresh_url?: string | null;
  }) =>
    request<any>('/api/youtube/import-oauth-token', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  saveYoutubeSecrets: (client_secrets_json: string) =>
    request<any>('/api/youtube/client-secrets', {
      method: 'POST',
      body: JSON.stringify({ client_secrets_json }),
    }),
  saveYoutubeQuickClient: (client_id: string, client_secret: string) =>
    request<any>('/api/youtube/quick-client', {
      method: 'POST',
      body: JSON.stringify({ client_id, client_secret }),
    }),
  startYoutubeOAuth: (redirect_uri?: string, login_hint?: string) => {
    const q = new URLSearchParams();
    if (redirect_uri) q.set('redirect_uri', redirect_uri);
    if (login_hint) q.set('login_hint', login_hint);
    const qs = q.toString() ? `?${q.toString()}` : '';
    return request<{ auth_url: string; state: string; redirect_uri?: string }>(`/api/youtube/oauth/start${qs}`);
  },
  selectYoutubeChannel: (channel_id: string) =>
    request<any>('/api/youtube/select-channel', {
      method: 'POST',
      body: JSON.stringify({ channel_id }),
    }),
  disconnectYoutubeAccount: (payload: { account_id?: string; channel_id?: string }) =>
    request<any>('/api/youtube/accounts/disconnect', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  disconnectYoutube: () => request<any>('/api/youtube/disconnect', { method: 'POST' }),
  youtubeChannels: () => request<{ channels: any[] }>('/api/youtube/channels'),
  youtubeUpload: (payload: any) =>
    request<any>('/api/youtube/upload', { method: 'POST', body: JSON.stringify(payload) }),
  youtubeHistory: () => request<{ uploads: any[] }>('/api/youtube/history'),
  youtubeStudioOverview: () => request<any>('/api/youtube/studio-overview'),
  youtubeSchedules: () => request<{ schedules: any[] }>('/api/youtube/schedules'),
  youtubeCreateSchedule: (payload: any) =>
    request<any>('/api/youtube/schedules', { method: 'POST', body: JSON.stringify(payload) }),
  youtubeUpdateSchedule: (scheduleId: string, payload: any) =>
    request<any>(`/api/youtube/schedules/${encodeURIComponent(scheduleId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  youtubeRunScheduleNow: (scheduleId: string) =>
    request<any>(`/api/youtube/schedules/${encodeURIComponent(scheduleId)}/run-now`, { method: 'POST' }),
  youtubeDeleteSchedule: (scheduleId: string) =>
    request<any>(`/api/youtube/schedules/${encodeURIComponent(scheduleId)}`, { method: 'DELETE' }),

  // AI Smart Media Director
  directorAssetFileUrl: (assetId: string) => apiUrl(`/api/director/assets/${assetId}/file`),
  directorAssetPreviewUrl: (assetId: string) => apiUrl(`/api/director/assets/${assetId}/preview`),
  directorListAssets: (params?: { project_id?: string; category?: string; storage_mode?: string; search?: string }) => {
    const q = new URLSearchParams();
    if (params?.project_id) q.set('project_id', params.project_id);
    if (params?.category) q.set('category', params.category);
    if (params?.storage_mode) q.set('storage_mode', params.storage_mode);
    if (params?.search) q.set('search', params.search);
    const qs = q.toString() ? `?${q.toString()}` : '';
    return request<{ assets: any[] }>(`/api/director/assets${qs}`);
  },
  directorUploadAssets: (
    files: File[],
    opts: { category: string; storage_mode: 'temporary' | 'permanent'; project_id?: string; description?: string; tags?: string[]; prefer_gemini?: boolean }
  ) => {
    const form = new FormData();
    files.forEach((f) => form.append('files', f));
    form.append('category', opts.category);
    form.append('storage_mode', opts.storage_mode);
    if (opts.project_id) form.append('project_id', opts.project_id);
    if (opts.description) form.append('description', opts.description);
    form.append('tags_json', JSON.stringify(opts.tags || []));
    form.append('prefer_gemini', String(opts.prefer_gemini ?? true));
    return request<{ assets: any[]; errors: any[] }>('/api/director/assets/upload', { method: 'POST', body: form });
  },
  directorReplaceAsset: (assetId: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<{ asset: any }>(`/api/director/assets/${assetId}/replace`, { method: 'POST', body: form });
  },
  directorUpdateAsset: (assetId: string, payload: any) =>
    request<{ asset: any }>(`/api/director/assets/${assetId}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  directorDeleteAsset: (assetId: string) =>
    request<any>(`/api/director/assets/${assetId}`, { method: 'DELETE' }),
  directorCleanupTemp: (projectId: string) =>
    request<any>(`/api/director/projects/${projectId}/cleanup-temp`, { method: 'POST' }),
  directorStartPlan: (payload: { project_id: string; video_id: string; controls: any }) =>
    request<{ job: any }>('/api/director/plan', { method: 'POST', body: JSON.stringify(payload) }),
  directorGetPlan: (projectId: string) =>
    request<{ plan: any | null }>(`/api/director/projects/${projectId}/plan`),
  directorPatchPlacement: (planId: string, placementId: string, payload: any) =>
    request<{ plan: any }>(`/api/director/plans/${planId}/placements/${placementId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  directorApproveAll: (planId: string, approved = true) =>
    request<{ plan: any }>(`/api/director/plans/${planId}/placements/approve-all?approved=${approved}`, { method: 'POST' }),
  directorAddManualPlacement: (planId: string, payload: any) =>
    request<{ plan: any; placement: any }>(`/api/director/plans/${planId}/placements/manual`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  directorDeletePlacement: (planId: string, placementId: string) =>
    request<{ plan: any }>(`/api/director/plans/${planId}/placements/${placementId}`, { method: 'DELETE' }),
  directorApplyPlan: (planId: string, payload: { project_id: string; apply_approved_only?: boolean; trigger_preview_render?: boolean }) =>
    request<any>(`/api/director/plans/${planId}/apply`, { method: 'POST', body: JSON.stringify(payload) }),
  directorUndo: (projectId: string, planId?: string) =>
    request<any>(`/api/director/projects/${projectId}/undo${planId ? `?plan_id=${planId}` : ''}`, { method: 'POST' }),
  directorRerunQc: (planId: string) =>
    request<{ qc_report: any; plan: any }>(`/api/director/plans/${planId}/qc`, { method: 'POST' }),

  // Studio V3 (Modules 1 - 17)
  studioRunCreativeDirector: (payload: any) =>
    request<{ job: any }>('/api/studio/creative-director/run', { method: 'POST', body: JSON.stringify(payload) }),
  studioGetCreativeDirector: (projectId: string) =>
    request<{ creative_direction: any | null }>(`/api/studio/creative-director/${projectId}`),
  studioApplyCreativeProfile: (projectId: string, profile: any, graphics?: any[]) =>
    request<any>(`/api/studio/creative-director/${project_idSafe(projectId)}/apply`, {
      method: 'PUT',
      body: JSON.stringify({ profile, graphics }),
    }),
  studioBuildStoryboard: (projectId: string, videoId: string, whisperModel = 'base') =>
    request<{ storyboard: any }>(`/api/studio/storyboard/build?project_id=${projectId}&video_id=${videoId}&whisper_model=${whisperModel}`, { method: 'POST' }),
  studioReorderStoryboard: (projectId: string, ordered_scene_ids: string[], apply_to_timeline = true) =>
    request<{ storyboard: any; applied: any }>('/api/studio/storyboard/reorder', {
      method: 'POST',
      body: JSON.stringify({ project_id: projectId, ordered_scene_ids, apply_to_timeline }),
    }),
  studioAnalyzeMulticam: (payload: { project_id: string; camera_video_ids: string[]; min_switch_sec?: number }) =>
    request<{ multicam: any }>('/api/studio/multicam/analyze', { method: 'POST', body: JSON.stringify(payload) }),
  studioApplyMulticam: (payload: { project_id: string; manual_offsets_sec?: Record<string, number> }) =>
    request<any>('/api/studio/multicam/apply', { method: 'POST', body: JSON.stringify(payload) }),
  studioAnalyzeSpeech: (payload: any) =>
    request<any>('/api/studio/speech/analyze', { method: 'POST', body: JSON.stringify(payload) }),
  studioApplySpeech: (payload: any) =>
    request<any>('/api/studio/speech/apply', { method: 'POST', body: JSON.stringify(payload) }),
  studioTrackPortrait: (payload: any) =>
    request<any>('/api/studio/portrait/track', { method: 'POST', body: JSON.stringify(payload) }),
  studioVoicePresets: () => request<{ presets: Record<string, any> }>('/api/studio/voice/presets'),
  studioVoiceAbPreview: (payload: any) =>
    request<any>('/api/studio/voice/ab-preview', { method: 'POST', body: JSON.stringify(payload) }),
  studioVoiceApply: (projectId: string, settings: any) =>
    request<any>(`/api/studio/voice/apply/${projectId}`, { method: 'POST', body: JSON.stringify(settings) }),
  studioUploadVoiceover: (projectId: string, file: File, timeline_start = 0, volume = 1.0) => {
    const f = new FormData();
    f.append('project_id', projectId);
    f.append('timeline_start', String(timeline_start));
    f.append('volume', String(volume));
    f.append('file', file);
    return request<any>('/api/studio/voice/voiceover-upload', { method: 'POST', body: f });
  },
  studioSuggestGraphics: (videoId: string) =>
    request<{ suggestions: any[]; segments_scanned: number }>(`/api/studio/graphics/suggest/${videoId}`),
  studioRenderGraphic: (spec: any) =>
    request<any>('/api/studio/graphics/render-add', { method: 'POST', body: JSON.stringify(spec) }),
  studioShotMatch: (payload: any) =>
    request<any>('/api/studio/shot-match/apply', { method: 'POST', body: JSON.stringify(payload) }),
  studioTranslateSubtitles: (payload: any) =>
    request<any>('/api/studio/subtitles/translate', { method: 'POST', body: JSON.stringify(payload) }),
  studioImportSubtitles: (videoId: string, file: File, language = 'auto') => {
    const f = new FormData();
    f.append('video_id', videoId);
    f.append('language', language);
    f.append('file', file);
    return request<any>('/api/studio/subtitles/import', { method: 'POST', body: f });
  },
  studioAttachDub: (projectId: string, file: File, language_label: string, voice_owner_consent: boolean) => {
    const f = new FormData();
    f.append('project_id', projectId);
    f.append('language_label', language_label);
    f.append('voice_owner_consent', String(voice_owner_consent));
    f.append('file', file);
    return request<any>('/api/studio/subtitles/dub-attach', { method: 'POST', body: f });
  },
  studioGenerateProxy: (video_id: string, resolution: '360p' | '480p' | '720p') =>
    request<any>('/api/studio/proxies/generate', { method: 'POST', body: JSON.stringify({ video_id, resolution }) }),
  studioListProxies: () => request<{ proxies: any[]; resources: any }>('/api/studio/proxies/list'),
  studioCreateSnapshot: (project_id: string, label: string, notes = '') =>
    request<{ version: any }>('/api/studio/versions/snapshot', { method: 'POST', body: JSON.stringify({ project_id, label, notes }) }),
  studioListSnapshots: (projectId: string) =>
    request<{ versions: any[] }>(`/api/studio/versions/${projectId}`),
  studioCompareSnapshots: (version_a: string, version_b: string) =>
    request<any>(`/api/studio/versions/compare?version_a=${version_a}&version_b=${version_b}`),
  studioRestoreSnapshot: (project_id: string, version_id: string) =>
    request<any>('/api/studio/versions/restore', { method: 'POST', body: JSON.stringify({ project_id, version_id }) }),
  studioRenameSnapshot: (version_id: string, label: string) =>
    request<any>(`/api/studio/versions/${version_id}/rename?label=${encodeURIComponent(label)}`, { method: 'PATCH' }),
  studioExportPortable: (projectId: string) => request<any>(`/api/studio/versions/export/${projectId}`),
  studioImportPortable: (bundle: any) =>
    request<any>('/api/studio/versions/import', { method: 'POST', body: JSON.stringify(bundle) }),
  studioAdaptPlatforms: (payload: any) =>
    request<any>('/api/studio/adapt', { method: 'POST', body: JSON.stringify(payload) }),
  studioFinalQc: (projectId?: string, videoId?: string) => {
    const q = new URLSearchParams();
    if (projectId) q.set('project_id', projectId);
    if (videoId) q.set('video_id', videoId);
    return request<{ qc_report: any }>(`/api/studio/qc/inspect?${q.toString()}`, { method: 'POST' });
  },
  studioApplyQcFixes: (project_id: string, approved_fix_ids: string[]) =>
    request<any>('/api/studio/qc/apply-fixes', { method: 'POST', body: JSON.stringify({ project_id, approved_fix_ids }) }),
  studioListBrandKits: () => request<{ brand_kits: any[] }>('/api/studio/brand-kits'),
  studioSaveBrandKit: (payload: any) =>
    request<{ brand_kit: any }>('/api/studio/brand-kits', { method: 'POST', body: JSON.stringify(payload) }),
  studioDeleteBrandKit: (id: string) => request<any>(`/api/studio/brand-kits/${id}`, { method: 'DELETE' }),
  studioApplyBrandKit: (kitId: string, projectId: string) =>
    request<any>(`/api/studio/brand-kits/${kitId}/apply/${projectId}`, { method: 'POST' }),
  studioListBatches: () => request<{ batches: any[] }>('/api/studio/batches'),
  studioCreateBatch: (payload: any) =>
    request<{ batch: any }>('/api/studio/batches', { method: 'POST', body: JSON.stringify(payload) }),
  studioRetryBatch: (batchId: string) =>
    request<{ batch: any }>(`/api/studio/batches/${batchId}/retry`, { method: 'POST' }),
  studioCancelBatch: (batchId: string) =>
    request<{ batch: any }>(`/api/studio/batches/${batchId}/cancel`, { method: 'POST' }),
  studioDeleteBatch: (batchId: string) =>
    request<{ deleted: boolean; batch_id: string }>(`/api/studio/batches/${encodeURIComponent(batchId)}`, { method: 'DELETE' }),
  studioRunCreativeReview: (projectId: string, videoId: string) =>
    request<{ review: any }>(`/api/studio/review/run?project_id=${projectId}&video_id=${videoId}`, { method: 'POST' }),
  studioApplyReviewFixes: (project_id: string, approved_fix_ids: string[]) =>
    request<any>('/api/studio/review/apply-fixes', { method: 'POST', body: JSON.stringify({ project_id, approved_fix_ids }) }),

  youtubePlaylists: (channel_id?: string) => {
    const qs = channel_id ? `?channel_id=${encodeURIComponent(channel_id)}` : '';
    return request<{ playlists: any[] }>(`/api/youtube/playlists${qs}`);
  },

  controlHardware: (refresh = false) =>
    request<any>(`/api/control-center/hardware?refresh=${refresh}`),
  controlTools: (refresh = false) =>
    request<{ total: number; installed_count: number; functional_count: number; missing_optional_count: number; checked_at: string; tools: any[] }>(
      `/api/control-center/tools?refresh=${refresh}`
    ),
  controlSelectTools: (payload: any) =>
    request<any>('/api/control-center/tools/select', { method: 'POST', body: JSON.stringify(payload) }),
  controlToolAction: (toolId: string, action: 'verify' | 'install' | 'update' | 'repair' | 'uninstall', explicit_confirm = false) =>
    request<any>(`/api/control-center/tools/${toolId}/action`, {
      method: 'POST',
      body: JSON.stringify({ action, explicit_confirm }),
    }),
  controlModels: (refreshCloud = false) =>
    request<any>(`/api/control-center/models?refresh_cloud=${refreshCloud}`),
  controlCodecs: (refresh = false) =>
    request<any>(`/api/control-center/codecs?refresh=${refresh}`),
  controlInstallStart: (payload: {
    kind: 'tool' | 'whisper_model' | 'ollama_model' | 'vision_model';
    target_id: string;
    action: 'install' | 'update' | 'repair' | 'uninstall';
    explicit_confirm: boolean;
  }) =>
    request<any>('/api/control-center/install/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  controlInstallTasks: () => request<{ tasks: any[] }>('/api/control-center/install/tasks'),
  controlInstallCancel: (taskId: string) =>
    request<{ task: any }>(`/api/control-center/install/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }),
  controlAgents: () => request<{ agents: any[] }>('/api/control-center/agents'),
  controlProfiles: () => request<{ profiles: any[] }>('/api/control-center/profiles'),
  controlSaveProfile: (payload: any) =>
    request<{ profile: any }>('/api/control-center/profiles', { method: 'POST', body: JSON.stringify(payload) }),
  controlDeleteProfile: (profileId: string) =>
    request<any>(`/api/control-center/profiles/${profileId}`, { method: 'DELETE' }),
  controlWorkflows: (limit = 30) =>
    request<{ workflows: any[] }>(`/api/control-center/workflows?limit=${limit}`),
  controlWorkflow: (wfId: string) =>
    request<{ workflow: any }>(`/api/control-center/workflows/${wfId}`),
  controlPlanWorkflow: (payload: any) =>
    request<{ workflow: any }>('/api/control-center/workflows/plan', { method: 'POST', body: JSON.stringify(payload) }),
  controlStartWorkflow: (wfId: string) =>
    request<{ workflow: any }>(`/api/control-center/workflows/${wfId}/start`, { method: 'POST' }),
  controlPauseWorkflow: (wfId: string) =>
    request<{ workflow: any }>(`/api/control-center/workflows/${wfId}/pause`, { method: 'POST' }),
  controlResumeWorkflow: (wfId: string) =>
    request<{ workflow: any }>(`/api/control-center/workflows/${wfId}/resume`, { method: 'POST' }),
  controlCancelWorkflow: (wfId: string) =>
    request<{ workflow: any }>(`/api/control-center/workflows/${wfId}/cancel`, { method: 'POST' }),
  controlApproveWorkflow: (wfId: string, payload: { approved_node_ids?: string[]; skipped_node_ids?: string[]; auto_render?: boolean } = {}) =>
    request<{ workflow: any }>(`/api/control-center/workflows/${wfId}/approve`, { method: 'POST', body: JSON.stringify(payload) }),
  controlRetryNode: (wfId: string, nodeId: string) =>
    request<{ workflow: any }>(`/api/control-center/workflows/${wfId}/nodes/${nodeId}/retry`, { method: 'POST' }),

  // OBS Studio Live Bridge & Auto-Shorts
  obsStatus: (probe = true) => request<any>(`/api/obs/status?probe=${probe}`),
  obsConnect: (payload: { host: string; port: number; password?: string }) =>
    request<any>('/api/obs/connect', { method: 'POST', body: JSON.stringify(payload) }),
  obsDisconnect: () => request<any>('/api/obs/disconnect', { method: 'POST' }),
  obsUpdateSettings: (payload: any) =>
    request<any>('/api/obs/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  obsControl: (action: string, scene_name?: string) =>
    request<any>('/api/obs/control', { method: 'POST', body: JSON.stringify({ action, scene_name }) }),
  obsCaptureShort: (payload: { duration_sec?: number; title?: string; source_file_path?: string; sync_render?: boolean }) =>
    request<any>('/api/obs/capture-short', { method: 'POST', body: JSON.stringify(payload) }),
  obsScanFolder: (process_newest = false) =>
    request<any>(`/api/obs/scan-folder?process_newest=${process_newest}`, { method: 'POST' }),
  obsAutoSetup: (payload: {
    explicit_confirm_install?: boolean;
    enable_auto_shorts?: boolean;
    duration_preset?: 15 | 30 | 45 | 60;
    restart_if_ws_disabled?: boolean;
  }) => request<any>('/api/obs/auto-setup', { method: 'POST', body: JSON.stringify(payload) }),
  obsAutoSetupStatus: (taskId: string) =>
    request<any>(`/api/obs/auto-setup/${encodeURIComponent(taskId)}`),
};

function project_idSafe(id: string): string {
  return encodeURIComponent(id);
}

export function formatDuration(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  return `${m}:${String(rem).padStart(2, '0')}`;
}

export function formatEta(sec?: number | null): string {
  if (sec === undefined || sec === null || Number.isNaN(sec)) return '--';
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}m ${rem}s`;
}

export function browserSupportsMp4Codec(codec: string): boolean {
  if (typeof document === 'undefined') return false;
  const vid = document.createElement('video');
  const h264 = vid.canPlayType('video/mp4; codecs="avc1.42E01E"');
  if (!h264) return false;
  const lc = (codec || '').toLowerCase();
  if (lc.includes('hevc') || lc.includes('h265')) {
    return Boolean(
      vid.canPlayType('video/mp4; codecs="hvc1.1.6.L93.B0"') ||
      vid.canPlayType('video/mp4; codecs="hev1.1.6.L93.B0"')
    );
  }
  return true;
}

export function formatBytes(bytes: number): string {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}
