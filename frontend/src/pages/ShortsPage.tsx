import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  FolderPlus,
  Layers,
  Play,
  Scissors,
  Smartphone,
  Sparkles,
  Upload,
  X,
  Youtube,
} from 'lucide-react';
import { JobRecord, StyleProfile, VideoRecord } from '../types';
import { api, formatEta } from '../api/client';
import { VideoCard } from '../components/VideoCard';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { JobProgressBanner } from '../components/JobProgressBanner';
import { StudioProcessModal } from '../components/StudioProcessModal';

interface ShortsPageProps {
  videos: VideoRecord[];
  initialVideo?: VideoRecord | null;
  initialStyleId?: string;
  onRefresh: () => Promise<void>;
  onRefreshProjects?: () => Promise<void>;
  onPreview: (v: VideoRecord) => void;
  onEdit: (v: VideoRecord) => void;
  onOpenProjectTimeline?: (projectId: string) => void;
  onOpen916Wizard?: () => void;
  onExport: (v: VideoRecord) => void;
  onUpload: (v: VideoRecord) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

interface ShortWarningPopup {
  title: string;
  message: string;
  resolution?: string;
}

function isWidescreen16by9(width: number, height: number): { ok: boolean; isShort: boolean; msg: string } {
  if (!width || !height) return { ok: false, isShort: false, msg: 'Video resolution could not be read.' };
  const ratio = width / height;
  if (height > width || Math.abs(ratio - 1) <= 0.12) {
    return {
      ok: false,
      isShort: true,
      msg: `Yeh video (${width}×${height}) pehle se ek Short / vertical video hai! Shorts sirf 16:9 widescreen videos se hi banaye ja sakte hain.`,
    };
  }
  if (ratio < 1.55 || ratio > 1.95) {
    return {
      ok: false,
      isShort: false,
      msg: `Video resolution ${width}×${height} (${ratio.toFixed(2)}:1) 16:9 widescreen nahi hai. Sirf 16:9 widescreen videos (e.g. 1920×1080, 1280×720) se hi Shorts banaye ja sakte hain.`,
    };
  }
  return { ok: true, isShort: false, msg: '' };
}

export const ShortsPage: React.FC<ShortsPageProps> = ({
  videos,
  initialVideo,
  initialStyleId,
  onRefresh,
  onRefreshProjects,
  onPreview,
  onEdit,
  onOpenProjectTimeline,
  onOpen916Wizard,
  onExport,
  onUpload,
  onNotify,
}) => {
  const [sourceMode, setSourceMode] = useState<'local' | 'youtube'>(initialVideo ? 'local' : 'youtube');
  const [youtubeUrl, setYoutubeUrl] = useState('');
  const [rightsConfirmed, setRightsConfirmed] = useState(false);
  const [localVideoId, setLocalVideoId] = useState(initialVideo?.id || '');
  const [localPathInput, setLocalPathInput] = useState('');
  const [uploadingLocal, setUploadingLocal] = useState(false);
  const [uploadPct, setUploadPct] = useState<number | null>(null);

  const [styles, setStyles] = useState<StyleProfile[]>([]);
  const [styleId, setStyleId] = useState(initialStyleId || '');

  const [durationPreset, setDurationPreset] = useState<15 | 30 | 40 | 60>(30);
  const [creating916Project, setCreating916Project] = useState(false);
  const [maxShorts, setMaxShorts] = useState(3);
  const [faceTracking, setFaceTracking] = useState(true);
  const [zoomAnim, setZoomAnim] = useState(true);
  const [enableMotionOverlays, setEnableMotionOverlays] = useState(true);
  const [enableInternetBroll, setEnableInternetBroll] = useState(true);
  const [transcriptLang, setTranscriptLang] = useState<'auto' | 'hinglish' | 'en' | 'hi'>('auto');
  const [subtitleTpl, setSubtitleTpl] = useState<'fintalks_glow' | 'highlight' | 'word_pop' | 'punchy' | 'studio' | 'minimal'>('fintalks_glow');
  const [hookText, setHookText] = useState('');
  const [ctaText, setCtaText] = useState('');
  const [preferGemini, setPreferGemini] = useState(true);

  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);
  const [showProcessModal, setShowProcessModal] = useState(false);
  const [validatingSource, setValidatingSource] = useState(false);

  const [candidates, setCandidates] = useState<any[]>([]);
  const [sourceVidForCands, setSourceVidForCands] = useState<string>('');
  const [deleteTarget, setDeleteTarget] = useState<VideoRecord | null>(null);
  const [warningPopup, setWarningPopup] = useState<ShortWarningPopup | null>(null);

  useEffect(() => {
    api
      .listStyles()
      .then((r) => {
        setStyles(r.styles);
        if (!initialStyleId) {
          setStyleId((prev) => prev || r.styles.find((s) => s.id === 'style_fintalks_shorts')?.id || '');
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (initialStyleId) {
      setStyleId(initialStyleId);
    }
  }, [initialStyleId]);

  useEffect(() => {
    if (initialVideo) {
      setSourceMode('local');
      setLocalVideoId(initialVideo.id);
    }
  }, [initialVideo]);

  const shortVideos = videos.filter((v) => v.category === 'shorts');
  const sourceChoices = videos.filter((v) => v.category !== 'shorts');

  const showAspectPopupIfInvalid = (v: VideoRecord): boolean => {
    const chk = isWidescreen16by9(v.width, v.height);
    if (!chk.ok) {
      setWarningPopup({
        title: chk.isShort ? 'Ye Pehle Se Ek Short Video Hai!' : '16:9 Widescreen Video Required',
        message: chk.msg,
        resolution: `${v.width}×${v.height}`,
      });
      return false;
    }
    return true;
  };

  const handleDirectLocalUpload = async (files: FileList | null) => {
    if (!files || !files.length) return;
    setUploadingLocal(true);
    setUploadPct(0);
    try {
      const uploaded = await api.importUpload(files[0], 'raw', undefined, (pct) => setUploadPct(pct));
      await onRefresh();
      setLocalVideoId(uploaded.id);
      if (showAspectPopupIfInvalid(uploaded)) {
        onNotify(`Uploaded 16:9 video '${uploaded.title}' (${uploaded.width}×${uploaded.height}) ready for Shorts!`);
      }
    } catch (e: any) {
      onNotify(e.message || 'Local video upload failed.', 'err');
    } finally {
      setUploadingLocal(false);
      setUploadPct(null);
    }
  };

  const handleDirectPathImport = async () => {
    if (!localPathInput.trim()) return;
    setUploadingLocal(true);
    try {
      const imported = await api.importPath(localPathInput.trim(), 'raw', undefined, false);
      setLocalPathInput('');
      await onRefresh();
      setLocalVideoId(imported.id);
      if (showAspectPopupIfInvalid(imported)) {
        onNotify(`Linked 16:9 video '${imported.title}' (${imported.width}×${imported.height})!`);
      }
    } catch (e: any) {
      onNotify(e.message || 'Path import failed.', 'err');
    } finally {
      setUploadingLocal(false);
    }
  };

  const handleSelectLocalVideo = (vidId: string) => {
    setLocalVideoId(vidId);
    const chosen = sourceChoices.find((v) => v.id === vidId);
    if (chosen) {
      showAspectPopupIfInvalid(chosen);
    }
  };

  const pollJob = async (initialJob: JobRecord) => {
    setActiveJob(initialJob);
    setShowProcessModal(true);
    let failCount = 0;
    const timer = setInterval(async () => {
      try {
        const j = await api.getJob(initialJob.id);
        failCount = 0;
        setActiveJob(j);
        if (j.status === 'completed') {
          clearInterval(timer);
          setCandidates(j.result?.candidates || []);
          setSourceVidForCands(j.result?.source_video?.id || localVideoId);
          await onRefresh();
          if (j.result?.fallback_notice) {
            onNotify(`Shorts generated (${j.result.engine_used}): ${j.result.fallback_notice}`);
          } else {
            onNotify(`Generated ${j.result?.rendered_shorts?.length || 0} vertical Short(s)!`);
          }
        } else if (j.status === 'failed' || j.status === 'cancelled') {
          clearInterval(timer);
          const errMsg = j.error_text || 'Shorts job stopped.';
          if (errMsg.toLowerCase().includes('short') || errMsg.toLowerCase().includes('16:9') || errMsg.toLowerCase().includes('widescreen')) {
            setWarningPopup({
              title: 'Already a Short / Not 16:9 Widescreen',
              message: errMsg,
            });
          } else {
            onNotify(errMsg, 'err');
          }
        }
      } catch {
        failCount += 1;
        if (failCount >= 5) clearInterval(timer);
      }
    }, 350);
  };

  const _validateAndResolveSelectedSource = async (): Promise<{ mode: 'youtube'; url: string } | { mode: 'local'; video: VideoRecord } | null> => {
    if (sourceMode === 'youtube') {
      const rawUrl = youtubeUrl.trim();
      if (!rawUrl) {
        onNotify('Enter a YouTube URL first.', 'err');
        return null;
      }
      if (rawUrl.toLowerCase().includes('/shorts/')) {
        setWarningPopup({
          title: 'Ye Pehle Se Ek Short Video Link Hai!',
          message: 'Aapne YouTube Shorts (/shorts/) ka link diya hai. Shorts sirf 16:9 widescreen videos se hi banaye ja sakte hain!',
        });
        return null;
      }
      if (!rightsConfirmed) {
        onNotify('Confirm you own or have permission for this YouTube video.', 'err');
        return null;
      }
      setValidatingSource(true);
      await api.validateShortsSource({ youtube_url: rawUrl });
      setValidatingSource(false);
      return { mode: 'youtube', url: rawUrl };
    }

    if (!localVideoId) {
      onNotify('Upload or select a 16:9 local video first.', 'err');
      return null;
    }
    const chosen = videos.find((v) => v.id === localVideoId);
    if (chosen && !showAspectPopupIfInvalid(chosen)) return null;
    setValidatingSource(true);
    await api.validateShortsSource({ local_video_id: localVideoId });
    setValidatingSource(false);
    if (!chosen) return null;
    return { mode: 'local', video: chosen };
  };

  const handleCreate916ProjectAndEdit = async () => {
    try {
      const src = await _validateAndResolveSelectedSource();
      if (!src) return;
      setCreating916Project(true);
      let targetVideo: VideoRecord | null = src.mode === 'local' ? src.video : null;

      if (src.mode === 'youtube') {
        const importJob = await api.importYoutubeForProject({ youtube_url: src.url, rights_confirmed: true });
        setActiveJob(importJob);
        setShowProcessModal(true);
        const startedAt = Date.now();
        while (Date.now() - startedAt < 300000) {
          const latest = await api.getJob(importJob.id);
          setActiveJob(latest);
          if (latest.status === 'completed' && latest.result?.video) {
            targetVideo = latest.result.video;
            await onRefresh();
            break;
          }
          if (latest.status === 'failed' || latest.status === 'cancelled') {
            throw new Error(latest.error_text || 'YouTube download failed.');
          }
          await new Promise((r) => setTimeout(r, 600));
        }
        setShowProcessModal(false);
      }

      if (!targetVideo) {
        throw new Error('Could not resolve imported 16:9 source video for 9:16 project.');
      }

      const proj = await api.createAndLaunch916ShortProject({
        name: `${targetVideo.title} (${durationPreset}s 9:16)`,
        video_id: targetVideo.id,
        target_duration_sec: durationPreset,
        style_profile_id: styleId || null,
        subtitle_template: subtitleTpl,
        hook_text: hookText || null,
        cta_text: ctaText || null,
        auto_start: true,
      });
      await onRefreshProjects?.();
      onNotify(`Created 9:16 Short Project (${durationPreset}s max) & started AI Auto-Pilot! Opening AI Video Editor...`);
      if (proj?.id && onOpenProjectTimeline) {
        onOpenProjectTimeline(proj.id);
      }
    } catch (e: any) {
      setValidatingSource(false);
      setShowProcessModal(false);
      const code = e.code || e.detail?.code;
      if (code === 'ALREADY_SHORT_URL' || code === 'ALREADY_SHORT_VERTICAL' || code === 'NOT_WIDESCREEN_16_9') {
        setWarningPopup({
          title: code === 'NOT_WIDESCREEN_16_9' ? '16:9 Widescreen Video Required' : 'Ye Pehle Se Ek Short Video Hai!',
          message: e.message,
          resolution: e.detail?.width && e.detail?.height ? `${e.detail.width}×${e.detail.height}` : undefined,
        });
      } else {
        onNotify(e.message || 'Failed to create 9:16 project.', 'err');
      }
    } finally {
      setCreating916Project(false);
    }
  };

  const handleGenerate = async () => {
    try {
      const legacyPreset = durationPreset === 40 ? 45 : durationPreset;
      const payload: any = {
        duration_preset: legacyPreset,
        max_shorts: maxShorts,
        face_tracking: faceTracking,
        subtitle_template: subtitleTpl,
        hook_text: hookText || null,
        cta_text: ctaText || null,
        zoom_animation: zoomAnim,
        enable_motion_overlays: enableMotionOverlays,
        enable_internet_broll: enableInternetBroll,
        transcript_language: transcriptLang,
        prefer_gemini: preferGemini,
        style_profile_id: styleId || null,
        auto_render: true,
      };

      const src = await _validateAndResolveSelectedSource();
      if (!src) return;
      if (src.mode === 'youtube') {
        payload.youtube_url = src.url;
        payload.rights_confirmed = true;
      } else {
        payload.local_video_id = src.video.id;
      }

      const job = await api.generateShorts(payload);
      onNotify('Batch Multi-Clip Shorts Generator started...');
      pollJob(job);
    } catch (e: any) {
      setValidatingSource(false);
      const code = e.code || e.detail?.code;
      if (code === 'ALREADY_SHORT_URL' || code === 'ALREADY_SHORT_VERTICAL' || code === 'NOT_WIDESCREEN_16_9') {
        setWarningPopup({
          title: code === 'NOT_WIDESCREEN_16_9' ? '16:9 Widescreen Video Required' : 'Ye Pehle Se Ek Short Video Hai!',
          message: e.message,
          resolution: e.detail?.width && e.detail?.height ? `${e.detail.width}×${e.detail.height}` : undefined,
        });
      } else {
        onNotify(e.message || 'Failed to start Shorts generation.', 'err');
      }
    }
  };

  const handleReRenderCandidate = async (cand: any) => {
    try {
      await api.renderOneShort({
        video_id: sourceVidForCands || localVideoId,
        start_time: cand.start_time,
        end_time: cand.end_time,
        title: cand.title,
        face_tracking: faceTracking,
        subtitle_template: subtitleTpl,
        hook_text: cand.hook_text || hookText || null,
        cta_text: ctaText || null,
        zoom_animation: zoomAnim,
        enable_motion_overlays: enableMotionOverlays,
        enable_internet_broll: enableInternetBroll,
        transcript_language: transcriptLang,
        style_profile_id: styleId || null,
      });
      await onRefresh();
      onNotify(`Rendered adjusted Short '${cand.title}'.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const isRunning = Boolean(activeJob && (activeJob.status === 'queued' || activeJob.status === 'running'));
  const estShortsSec = maxShorts * 8 + 10;

  return (
    <div className="space-y-6">
      <div className="studio-card rounded-2xl p-6 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full border border-pink-400/30 bg-pink-500/15 px-3 py-0.5 text-[10px] font-bold uppercase tracking-widest text-pink-200">
              <Scissors className="h-3 w-3" /> Merged: 9:16 Project Studio + YouTube Link to Shorts
            </div>
            <h1 className="mt-2 text-2xl font-extrabold tracking-tight text-white">
              YouTube Link &rarr; 9:16 Short Project Studio
            </h1>
            <p className="mt-1 text-xs text-slate-400">
              Paste 16:9 YouTube URL or Local Video &rarr; auto-creates a 9:16 Vertical Project (15s/30s/40s/60s) &rarr; runs AI Auto-Pilot DAG &amp; opens multi-track AI Video Editor.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {onOpen916Wizard && (
              <button
                onClick={onOpen916Wizard}
                className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-500/35 bg-indigo-500/15 px-3 py-2 text-xs font-semibold text-indigo-200 hover:bg-indigo-500/25"
              >
                <Smartphone className="h-3.5 w-3.5 text-pink-300" /> Open 9:16 Project Wizard
              </button>
            )}
            <div className="studio-well flex rounded-xl p-1 text-xs">
            <button
              onClick={() => setSourceMode('youtube')}
              className={`flex items-center gap-1.5 rounded-lg px-3.5 py-2 font-semibold transition ${
                sourceMode === 'youtube' ? 'bg-gradient-to-r from-pink-600 to-rose-600 text-white shadow' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <Youtube className="h-3.5 w-3.5" /> YouTube URL
            </button>
            <button
              onClick={() => setSourceMode('local')}
              className={`rounded-lg px-3.5 py-2 font-semibold transition ${
                sourceMode === 'local' ? 'bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              Local Video File
            </button>
            </div>
          </div>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          {sourceMode === 'youtube' ? (
            <div className="studio-well space-y-3 rounded-2xl p-4 md:col-span-2">
              <input
                value={youtubeUrl}
                onChange={(e) => setYoutubeUrl(e.target.value)}
                placeholder="https://www.youtube.com/watch?v=... (16:9 widescreen public/authorized videos only)"
                className="studio-input w-full rounded-xl px-4 py-2.5 text-sm placeholder-slate-500"
              />
              <label className="flex items-start gap-2.5 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={rightsConfirmed}
                  onChange={(e) => setRightsConfirmed(e.target.checked)}
                  className="mt-0.5"
                />
                <span>
                  I confirm that I own this video or have explicit lawful permission to download and transform it into Shorts. (Only 16:9 widescreen videos accepted.)
                </span>
              </label>
            </div>
          ) : (
            <div className="space-y-3 md:col-span-2">
              <div className="studio-well flex flex-wrap items-center gap-3 rounded-2xl border-dashed border-white/15 p-4">
                <label className="flex cursor-pointer items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 px-4 py-2 text-xs font-semibold text-white shadow transition hover:brightness-110">
                  <Upload className="h-3.5 w-3.5" />
                  {uploadingLocal ? (uploadPct !== null ? `Uploading ${uploadPct}%...` : 'Importing...') : 'Upload Local 16:9 Video'}
                  <input
                    type="file"
                    accept="video/*"
                    disabled={uploadingLocal}
                    className="hidden"
                    onChange={(e) => {
                      handleDirectLocalUpload(e.target.files);
                      e.target.value = '';
                    }}
                  />
                </label>

                <div className="flex min-w-[240px] flex-1 gap-2">
                  <input
                    value={localPathInput}
                    onChange={(e) => setLocalPathInput(e.target.value)}
                    placeholder='Or paste Windows video path e.g. "D:\Capcut export video\Gen AI\0317.mp4"'
                    className="studio-input flex-1 rounded-xl px-3.5 py-2 text-xs placeholder-slate-500"
                  />
                  <button
                    onClick={handleDirectPathImport}
                    disabled={uploadingLocal || !localPathInput.trim()}
                    className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-xs font-semibold text-slate-200 transition hover:bg-white/10 disabled:opacity-40"
                  >
                    <FolderPlus className="h-3.5 w-3.5 text-indigo-300" /> Import Path
                  </button>
                </div>
              </div>

              <select
                value={localVideoId}
                onChange={(e) => handleSelectLocalVideo(e.target.value)}
                className="studio-input w-full rounded-xl px-3.5 py-2.5 text-sm"
              >
                <option value="">Or select an already imported 16:9 video...</option>
                {sourceChoices.map((v) => {
                  const chk = isWidescreen16by9(v.width, v.height);
                  return (
                    <option key={v.id} value={v.id}>
                      {v.title} ({v.width}×{v.height} • {chk.ok ? '16:9 Widescreen' : chk.isShort ? 'Already Short/Vertical' : 'Not 16:9'})
                    </option>
                  );
                })}
              </select>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-medium text-slate-400">Short Target (Max 60s):</span>
            {([15, 30, 40, 60] as const).map((sec) => (
              <button
                key={sec}
                onClick={() => setDurationPreset(sec)}
                className={`rounded-xl px-3 py-1.5 font-bold transition ${
                  durationPreset === sec
                    ? 'bg-pink-600 text-white shadow'
                    : 'studio-input text-slate-300 hover:bg-white/10'
                }`}
              >
                {sec}s Short
              </button>
            ))}
            <span className="ml-2 font-medium text-slate-400">Batch Count:</span>
            <input
              type="number"
              min={1}
              max={8}
              value={maxShorts}
              onChange={(e) => setMaxShorts(Number(e.target.value))}
              className="studio-input w-16 rounded-xl px-2.5 py-1.5 text-slate-100"
            />
          </div>

          <div className="flex flex-wrap items-center gap-3 text-xs">
            <select
              value={styleId}
              onChange={(e) => setStyleId(e.target.value)}
              className="studio-input rounded-xl px-3 py-2 text-slate-100"
            >
              <option value="">Cloned Style: None (Default)</option>
              {styles.map((s) => (
                <option key={s.id} value={s.id}>
                  Style: {s.name} ({s.ai_profile.color_mood})
                </option>
              ))}
            </select>
            <select
              value={subtitleTpl}
              onChange={(e) => setSubtitleTpl(e.target.value as any)}
              className="studio-input rounded-xl px-3 py-2 text-slate-100"
            >
              <option value="fintalks_glow">Subtitle: FinTalks Glow (Neon Mint)</option>
              <option value="highlight">Subtitle: Word Highlight</option>
              <option value="word_pop">Subtitle: Word Pop</option>
              <option value="punchy">Subtitle: Punchy Creator</option>
              <option value="studio">Subtitle: Clean Studio</option>
              <option value="minimal">Subtitle: Minimal</option>
            </select>
            <select
              value={transcriptLang}
              onChange={(e) => setTranscriptLang(e.target.value as any)}
              className="studio-input rounded-xl px-3 py-2 text-slate-100"
              title="Prevents random Urdu/Tamil script corruption on Hinglish & English audio"
            >
              <option value="auto">Captions: Auto (Clean English)</option>
              <option value="hinglish">Captions: Hinglish (Roman)</option>
              <option value="en">Captions: English Only</option>
              <option value="hi">Captions: Hindi (हिंदी)</option>
            </select>
            <label className="flex items-center gap-1.5 text-slate-300">
              <input type="checkbox" checked={faceTracking} onChange={(e) => setFaceTracking(e.target.checked)} />
              YuNet Face Tracking
            </label>
            <label className="flex items-center gap-1.5 text-slate-300">
              <input type="checkbox" checked={zoomAnim} onChange={(e) => setZoomAnim(e.target.checked)} />
              Zoom Motion
            </label>
            <label className="flex items-center gap-1.5 text-slate-300" title="Floating charts, Rupee coins, topic cards & Subscribe pill">
              <input
                type="checkbox"
                checked={enableMotionOverlays}
                onChange={(e) => setEnableMotionOverlays(e.target.checked)}
              />
              Motion Stickers &amp; CTA Pill
            </label>
            <label className="flex items-center gap-1.5 text-slate-300" title="Automatically fetch brand logos & topic B-Roll photos from the internet">
              <input
                type="checkbox"
                checked={enableInternetBroll}
                onChange={(e) => setEnableInternetBroll(e.target.checked)}
              />
              Auto Internet Logos &amp; B-Roll
            </label>
            <label className="flex items-center gap-1.5 text-slate-300">
              <input type="checkbox" checked={preferGemini} onChange={(e) => setPreferGemini(e.target.checked)} />
              Use Gemini (Free Tier)
            </label>
          </div>

          <input
            value={hookText}
            onChange={(e) => setHookText(e.target.value)}
            placeholder="Optional Hook Overlay Text (first 3s)..."
            className="studio-input rounded-xl px-3.5 py-2.5 text-xs placeholder-slate-500"
          />
          <input
            value={ctaText}
            onChange={(e) => setCtaText(e.target.value)}
            placeholder="Optional End CTA Overlay..."
            className="studio-input rounded-xl px-3.5 py-2.5 text-xs placeholder-slate-500"
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            onClick={handleCreate916ProjectAndEdit}
            disabled={isRunning || validatingSource || uploadingLocal || creating916Project}
            className="flex items-center gap-2 rounded-xl bg-gradient-to-r from-pink-600 via-rose-500 to-indigo-600 px-5 py-2.5 text-sm font-bold text-white shadow-[0_6px_24px_rgba(236,72,153,0.35)] transition hover:brightness-110 disabled:opacity-50"
          >
            <Layers className="h-4 w-4" />
            {creating916Project
              ? 'Creating 9:16 Project & Starting AI Edit...'
              : validatingSource
                ? 'Checking 16:9 Source...'
                : `Create 9:16 Project (${durationPreset}s) & Open Editor`}
          </button>

          <button
            onClick={handleGenerate}
            disabled={isRunning || validatingSource || uploadingLocal || creating916Project}
            className="flex items-center gap-2 rounded-xl border border-white/15 bg-white/5 px-4 py-2.5 text-xs font-semibold text-slate-200 transition hover:bg-white/10 disabled:opacity-50"
            title="Legacy batch mode: generate multiple candidate clips directly without opening Timeline Editor"
          >
            <Sparkles className="h-3.5 w-3.5 text-pink-300" />
            {isRunning
              ? `Batch Processing (${Math.round(activeJob?.progress || 0)}%)...`
              : `Batch Generate ${maxShorts} Clips (~${formatEta(estShortsSec)})`}
          </button>
        </div>

        {activeJob && (
          <JobProgressBanner
            job={activeJob}
            fallbackEtaSec={estShortsSec}
            accent="pink"
            onCancel={() => api.cancelJob(activeJob.id)}
          />
        )}
      </div>

      {/* Adjustable Candidates */}
      {candidates.length > 0 && (
        <div className="studio-card rounded-2xl p-5">
          <h2 className="text-sm font-bold text-white">Scored Highlight Candidates (Adjust Start/End &amp; Re-Render)</h2>
          <div className="mt-3.5 grid gap-3.5 md:grid-cols-3">
            {candidates.map((c, idx) => (
              <div key={c.candidate_id} className="studio-well space-y-2.5 rounded-2xl p-4 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-slate-100">{c.title}</span>
                  <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 font-bold text-emerald-300">Score {c.score}</span>
                </div>
                <p className="text-slate-400">{c.reason}</p>
                <div className="grid grid-cols-2 gap-2">
                  <label>
                    <span className="text-slate-500">Start (s)</span>
                    <input
                      type="number"
                      step="0.5"
                      value={c.start_time}
                      onChange={(e) => {
                        const copy = [...candidates];
                        copy[idx] = { ...c, start_time: Number(e.target.value) };
                        setCandidates(copy);
                      }}
                      className="studio-input mt-1 w-full rounded-xl px-2.5 py-1.5"
                    />
                  </label>
                  <label>
                    <span className="text-slate-500">End (s)</span>
                    <input
                      type="number"
                      step="0.5"
                      value={c.end_time}
                      onChange={(e) => {
                        const copy = [...candidates];
                        copy[idx] = { ...c, end_time: Number(e.target.value) };
                        setCandidates(copy);
                      }}
                      className="studio-input mt-1 w-full rounded-xl px-2.5 py-1.5"
                    />
                  </label>
                </div>
                <button
                  onClick={() => handleReRenderCandidate(c)}
                  className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-indigo-600 py-2 font-semibold text-white transition hover:bg-indigo-500"
                >
                  <Play className="h-3 w-3" /> Render Custom Trim
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Rendered Shorts Library */}
      <div>
        <h2 className="mb-3.5 flex items-center gap-2 text-base font-bold text-white">
          <CheckCircle2 className="h-4 w-4 text-emerald-400" /> Exported Vertical Shorts ({shortVideos.length})
        </h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {shortVideos.map((v) => (
            <VideoCard
              key={v.id}
              video={v}
              onPreview={onPreview}
              onEdit={onEdit}
              onGenerateShorts={() => {}}
              onExport={onExport}
              onUpload={onUpload}
              onDelete={setDeleteTarget}
            />
          ))}
        </div>
      </div>

      {/* Warning Popup Modal */}
      {warningPopup && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-md">
          <div className="studio-card w-full max-w-md rounded-2xl border-amber-500/40 p-6 shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-500/20 text-amber-400">
                  <AlertTriangle className="h-6 w-6" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-amber-200">{warningPopup.title}</h3>
                  {warningPopup.resolution && (
                    <span className="font-mono text-xs text-slate-400">Detected resolution: {warningPopup.resolution}</span>
                  )}
                </div>
              </div>
              <button
                onClick={() => setWarningPopup(null)}
                className="rounded-xl p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <p className="mt-4 text-sm leading-relaxed text-slate-200">{warningPopup.message}</p>
            <div className="mt-5 flex justify-end">
              <button
                onClick={() => setWarningPopup(null)}
                className="rounded-xl bg-amber-600 px-5 py-2 text-xs font-bold text-white hover:bg-amber-500"
              >
                OK, Samajh Gaya (Got It)
              </button>
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Delete Short?"
        message={`Delete "${deleteTarget?.title}" permanently from Creator-Studio-AI/Videos/Shorts?`}
        confirmLabel="Delete"
        danger
        onConfirm={async () => {
          if (!deleteTarget) return;
          await api.deleteVideo(deleteTarget.id, true, true);
          setDeleteTarget(null);
          await onRefresh();
        }}
        onCancel={() => setDeleteTarget(null)}
      />

      <StudioProcessModal
        open={showProcessModal}
        title="YouTube / 16:9 to 9:16 Vertical Shorts"
        subtitle="Face-Tracked Reframing, AI Highlight Scoring & Animated Captions"
        job={activeJob}
        sourceVideo={videos.find((v) => v.id === localVideoId) || null}
        aspectRatio="9:16"
        fallbackEtaSec={estShortsSec}
        accent="pink"
        stages={[
          'Validate 16:9 Widescreen',
          'Faster-Whisper Speech ASR',
          'AI Highlight Scoring',
          'YuNet 9:16 & Captions Render',
        ]}
        specs={[
          { label: 'Target Ratio', value: '9:16 (1080×1920)', highlight: true },
          { label: 'Duration Preset', value: `${durationPreset}s × ${maxShorts}` },
          { label: 'Cloned Style', value: styles.find((s) => s.id === styleId)?.name || 'Default Creator', highlight: Boolean(styleId) },
          { label: 'Captions', value: subtitleTpl },
          { label: 'Face Tracking', value: faceTracking ? 'OpenCV YuNet On' : 'Center Crop' },
          { label: 'Zoom Motion', value: zoomAnim ? 'Dynamic Zoom On' : 'Static' },
        ]}
        onCancel={activeJob ? () => api.cancelJob(activeJob.id) : undefined}
        onClose={() => setShowProcessModal(false)}
      />
    </div>
  );
};
