import React, { useEffect, useMemo, useState } from 'react';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Film,
  Image,
  Monitor,
  Music,
  Palette,
  SkipForward,
  Sliders,
  Smartphone,
  Sparkles,
  Square,
  Upload,
  Wand2,
  X,
  Youtube,
} from 'lucide-react';
import { ProjectRecord, StyleProfile, VideoRecord } from '../types';
import { api, formatDuration } from '../api/client';
import { StudioButton } from './ui/StudioUI';

interface NewProjectWizardModalProps {
  open: boolean;
  videos: VideoRecord[];
  initialFormat?: 'landscape' | 'portrait' | null;
  onClose: () => void;
  onCreated: (project: ProjectRecord, startAutoPilot?: boolean, selectedStyleName?: string) => void;
  onRefreshLibrary: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const FORMAT_PRESETS = [
  {
    id: 'landscape',
    label: 'Landscape 16:9',
    aspect: '16:9',
    icon: Monitor,
    options: [
      { label: '1080p HD (1920×1080)', w: 1920, h: 1080 },
      { label: '2K QHD (2560×1440)', w: 2560, h: 1440 },
      { label: '4K UHD (3840×2160)', w: 3840, h: 2160 },
    ],
  },
  {
    id: 'portrait',
    label: 'Portrait 9:16',
    aspect: '9:16',
    icon: Smartphone,
    options: [
      { label: 'Shorts / Reels HD (1080×1920)', w: 1080, h: 1920 },
      { label: 'Shorts 2K (1440×2560)', w: 1440, h: 2560 },
    ],
  },
  {
    id: 'square',
    label: 'Square 1:1',
    aspect: '1:1',
    icon: Square,
    options: [{ label: 'Feed Square (1080×1080)', w: 1080, h: 1080 }],
  },
  {
    id: 'social',
    label: 'Social 4:5',
    aspect: '4:5',
    icon: Smartphone,
    options: [{ label: 'Portrait Post (1080×1350)', w: 1080, h: 1350 }],
  },
  {
    id: 'custom',
    label: 'Custom Format',
    aspect: 'custom',
    icon: Sliders,
    options: [],
  },
];

const BUILTIN_EDIT_STYLES = [
  { id: 'prof_yt_pro', name: 'Professional YouTube', desc: 'Clean pacing cuts, zoom rhythm, subtitles & -14 LUFS voice' },
  { id: 'prof_docu_cine', name: 'Cinematic Documentary', desc: 'Story-first flow, atmospheric SFX, warm film color grade' },
  { id: 'prof_edu', name: 'Educational', desc: 'Concept callouts, crisp caption highlights & steady pacing' },
  { id: 'prof_tech_review', name: 'Tech Review', desc: 'Comparison overlays, punchy studio EQ & 2K crisp sharpness' },
  { id: 'prof_podcast', name: 'Podcast', desc: 'Long-pause dialogue trim, vocal warmth & punch-in zooms' },
  { id: 'prof_gaming', name: 'Gaming', desc: 'High-energy highlights, impact SFX hits & kinetic captions' },
  { id: 'prof_vlog', name: 'Vlog', desc: 'Snappy jump cuts, outdoor noise reduction & B-roll cutaways' },
  { id: 'prof_shorts', name: 'Shorts', desc: 'Vertical 9:16 face-centered hooks, bold glowing captions' },
];

export const NewProjectWizardModal: React.FC<NewProjectWizardModalProps> = ({
  open,
  videos,
  initialFormat,
  onClose,
  onCreated,
  onRefreshLibrary,
  onNotify,
}) => {
  const [step, setStep] = useState(1);
  const [projectName, setProjectName] = useState('Untitled Studio Project');

  const [formatId, setFormatId] = useState('landscape');
  const [width, setWidth] = useState(1920);
  const [height, setHeight] = useState(1080);
  const [fps, setFps] = useState(30);
  const [shortDurationSec, setShortDurationSec] = useState<15 | 30 | 40 | 60>(30);

  const usableVideos = useMemo(() => videos.filter((v) => !v.missing), [videos]);
  const [mainVideoId, setMainVideoId] = useState('');
  const [extraVideoIds, setExtraVideoIds] = useState<string[]>([]);
  const [refVideoId, setRefVideoId] = useState('');
  const [queuedAssets, setQueuedAssets] = useState<Array<{ category: string; files: File[] }>>([]);

  const [editMode, setEditMode] = useState<'auto_pilot' | 'ai_assisted' | 'manual'>('ai_assisted');
  const [styleChoice, setStyleChoice] = useState('prof_yt_pro');
  const [refStyles, setRefStyles] = useState<StyleProfile[]>([]);
  const [creating, setCreating] = useState(false);

  const [ytImportUrl, setYtImportUrl] = useState('');
  const [ytRightsOk, setYtRightsOk] = useState(false);
  const [ytImporting, setYtImporting] = useState(false);
  const [ytImportStage, setYtImportStage] = useState('');
  const [ytImportPct, setYtImportPct] = useState(0);

  useEffect(() => {
    if (!open) return;
    setStep(1);
    setProjectName(initialFormat === 'portrait' ? `9:16 Short ${new Date().toLocaleDateString()}` : `Studio Edit ${new Date().toLocaleDateString()}`);
    setYtImportUrl('');
    setYtRightsOk(false);
    setYtImporting(false);
    setYtImportStage('');
    setYtImportPct(0);
    if (initialFormat === 'portrait') {
      setFormatId('portrait');
      setWidth(1080);
      setHeight(1920);
      setStyleChoice('prof_shorts');
      setEditMode('auto_pilot');
    } else {
      setFormatId('landscape');
      setWidth(1920);
      setHeight(1080);
      setStyleChoice('prof_yt_pro');
    }
    if (!mainVideoId && usableVideos.length > 0) {
      const raw = usableVideos.find((v) => v.category === 'raw') || usableVideos[0];
      setMainVideoId(raw.id);
    }
    api.listStyles().then((r) => setRefStyles(r.styles || [])).catch(() => {});
  }, [open, initialFormat]);

  if (!open) return null;

  const handleImportYouTubeMainVideo = async () => {
    const raw = ytImportUrl.trim();
    if (!raw) return onNotify('Paste a YouTube 16:9 URL first.', 'err');
    if (raw.toLowerCase().includes('/shorts/')) {
      return onNotify('YouTube Shorts (/shorts/) URLs nahi chalenge — 16:9 horizontal YouTube video link daalein.', 'err');
    }
    if (!ytRightsOk) return onNotify('Pehle permission checkbox tick karein.', 'err');
    setYtImporting(true);
    setYtImportStage('Validating YouTube link...');
    setYtImportPct(5);
    try {
      const job = await api.importYoutubeForProject({ youtube_url: raw, rights_confirmed: true });
      const started = Date.now();
      while (Date.now() - started < 240000) {
        const latest = await api.getJob(job.id);
        setYtImportPct(Math.round(latest.progress || 10));
        setYtImportStage(latest.stage || 'Downloading 16:9 video...');
        if (latest.status === 'completed' && latest.result?.video?.id) {
          await onRefreshLibrary();
          setMainVideoId(latest.result.video.id);
          setYtImportUrl('');
          onNotify(`Imported "${latest.result.video.title}" as Main Video!`);
          return;
        }
        if (latest.status === 'failed' || latest.status === 'cancelled') {
          throw new Error(latest.error_text || 'YouTube import failed.');
        }
        await new Promise((r) => setTimeout(r, 800));
      }
      throw new Error('YouTube import timed out.');
    } catch (e: any) {
      onNotify(e.message || 'YouTube import failed.', 'err');
    } finally {
      setYtImporting(false);
    }
  };

  const handleUploadNewMainVideo = async (file: File) => {
    try {
      const res = await api.importUpload(file, 'raw');
      await onRefreshLibrary();
      if (res.video?.id) {
        setMainVideoId(res.video.id);
        onNotify(`Imported main video: ${res.video.title}`);
      }
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleQueueMediaFiles = (category: string, filesList: FileList | null) => {
    if (!filesList || filesList.length === 0) return;
    const files = Array.from(filesList);
    setQueuedAssets((prev) => [...prev, { category, files }]);
    onNotify(`Queued ${files.length} file(s) for ${category}`);
  };

  const handleCreate = async () => {
    if (!projectName.trim()) {
      setStep(1);
      return onNotify('Please enter a project name.', 'err');
    }
    setCreating(true);
    try {
      const matchedStyle = refStyles.find((s) => s.id === styleChoice);
      const apiMode =
        editMode === 'auto_pilot' ? 'fully_automatic' : editMode === 'ai_assisted' ? 'ai_assisted' : 'manual';
      const targetAspect: '16:9' | '9:16' | '1:1' | '4:5' =
        height > width ? (width * 4 === height * 5 || Math.abs(height / width - 1.25) < 0.05 ? '4:5' : '9:16') : Math.abs(width - height) < 20 ? '1:1' : '16:9';

      const created = await api.createProject({
        name: projectName.trim(),
        mode: apiMode,
        source_video_id: mainVideoId || null,
        style_profile_id: matchedStyle ? matchedStyle.id : null,
        aspect_ratio: targetAspect,
        width,
        height,
        fps,
        target_duration_sec: targetAspect === '9:16' ? shortDurationSec : null,
      });

      let proj: ProjectRecord = created?.project || created;

      // Preserve user's chosen Wizard format dimensions/aspect ratio/fps cleanly on timeline
      if (proj && (proj.width !== width || proj.height !== height || Math.round(proj.fps) !== Math.round(fps))) {
        const updatedTl = {
          ...proj.timeline,
          width,
          height,
          fps,
          aspect_ratio: targetAspect,
          target_duration_sec: targetAspect === '9:16' ? shortDurationSec : null,
        };
        const upd = await api.updateTimeline(proj.id, updatedTl).catch(() => null);
        if (upd) proj = upd?.project || upd;
      }

      // Append additional selected videos if chosen
      if (proj && extraVideoIds.length > 0) {
        const tl = { ...proj.timeline };
        let cursor = tl.clips.reduce((m, c) => Math.max(m, c.timeline_start + (c.source_end - c.source_start)), 0);
        for (const vidId of extraVideoIds) {
          const v = usableVideos.find((x) => x.id === vidId);
          if (!v) continue;
          const dur = Math.max(1, v.duration || 5);
          tl.clips.push({
            id: `clip_ext_${Math.random().toString(36).slice(2, 9)}`,
            track_id: 'v2',
            source_path: v.file_path,
            video_id: v.id,
            label: v.title,
            clip_type: 'video',
            source_start: 0,
            source_end: dur,
            timeline_start: Number(cursor.toFixed(2)),
            speed: 1,
            volume: 1,
            transition_in: 'none',
            transition_duration: 0,
            color: { brightness: 0, contrast: 1, saturation: 1, gamma: 1, blur: 0, glow: 0 },
            lut_preset: 'none',
            keyframes: [],
            zoom_effect: 'none',
          });
          cursor += dur;
        }
        await api.updateTimeline(proj.id, tl).catch(() => {});
      }

      // Upload queued project assets cleanly into project's temporary Smart Media Director storage
      const catMap: Record<string, string> = {
        broll: 'broll_video',
        sfx: 'sound_effect',
        pip_media: 'pip_media',
        logos: 'logo_brand',
        bgm: 'bgm',
      };
      for (const batch of queuedAssets) {
        await api
          .directorUploadAssets(batch.files, {
            category: catMap[batch.category] || batch.category,
            storage_mode: 'temporary',
            project_id: proj.id,
          })
          .catch(() => {});
      }

      onNotify(`Project "${proj.name}" created.`);
      onCreated(proj, editMode === 'auto_pilot', styleChoice);
      onClose();
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-white/10 bg-[#121620] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] bg-[#0B0D12] px-6 py-4">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wider text-blue-400">
              Step {step} of 6
            </div>
            <h2 className="text-base font-bold text-white">Create New Video Project</h2>
          </div>
          <button onClick={onClose} className="rounded-lg p-1.5 text-slate-400 hover:bg-white/5 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Progress Bar */}
        <div className="grid grid-cols-6 gap-1 bg-[#0B0D12] px-6 pb-3">
          {[1, 2, 3, 4, 5, 6].map((n) => (
            <div key={n} className={`h-1 rounded-full transition-colors ${n <= step ? 'bg-blue-500' : 'bg-white/10'}`} />
          ))}
        </div>

        {/* Body */}
        <div className="flex-1 space-y-4 overflow-y-auto p-6 text-xs">
          {step === 1 && (
            <div className="space-y-3">
              <h3 className="text-sm font-semibold text-white">1. Name Your Project</h3>
              <p className="text-slate-400">Give this project a clear name. You can change or snapshot versions anytime later.</p>
              <input
                autoFocus
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                placeholder="e.g., Finance Explainer Episode 12"
                className="studio-input w-full rounded-lg px-3.5 py-2.5 text-sm font-medium"
              />
            </div>
          )}

          {step === 2 && (
            <div className="space-y-4">
              <div>
                <h3 className="text-sm font-semibold text-white">2. Select Video Format & Frame Rate</h3>
                <p className="text-slate-400">Choose destination screen framing. This adapts your preview monitor and export resolution.</p>
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                {FORMAT_PRESETS.map((fmt) => {
                  const Icon = fmt.icon;
                  const active = formatId === fmt.id;
                  return (
                    <button
                      key={fmt.id}
                      onClick={() => {
                        setFormatId(fmt.id);
                        if (fmt.options[0]) {
                          setWidth(fmt.options[0].w);
                          setHeight(fmt.options[0].h);
                        }
                        if (fmt.id === 'portrait') {
                          setStyleChoice((s) => (s === 'prof_yt_pro' ? 'prof_shorts' : s));
                        } else if (fmt.id === 'landscape') {
                          setStyleChoice((s) => (s === 'prof_shorts' ? 'prof_yt_pro' : s));
                        }
                      }}
                      className={`flex flex-col items-start gap-2 rounded-lg border p-3.5 text-left transition ${
                        active ? 'border-blue-500 bg-blue-500/10' : 'border-white/10 bg-[#191F2B] hover:border-white/20'
                      }`}
                    >
                      <div className="flex w-full items-center justify-between">
                        <Icon className={`h-4 w-4 ${active ? 'text-blue-400' : 'text-slate-400'}`} />
                        <span
                          className={`rounded-full px-2 py-0.5 text-[9px] font-bold uppercase ${
                            fmt.id === 'portrait'
                              ? 'bg-pink-500/20 text-pink-300'
                              : fmt.id === 'landscape'
                                ? 'bg-indigo-500/20 text-indigo-300'
                                : 'bg-white/10 text-slate-300'
                          }`}
                        >
                          {fmt.id === 'portrait' ? 'Max 60s Short' : fmt.id === 'landscape' ? 'Full Video' : fmt.aspect}
                        </span>
                      </div>
                      <div className="font-semibold text-white">{fmt.label}</div>
                      <div className="text-[11px] text-slate-400">
                        {fmt.options.length ? fmt.options.map((o) => `${o.w}×${o.h}`).join(' · ') : 'Custom size & FPS'}
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Resolution picker / custom inputs */}
              <div className="studio-well rounded-lg p-4">
                {formatId !== 'custom' ? (
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap gap-2">
                      {(FORMAT_PRESETS.find((f) => f.id === formatId)?.options || []).map((opt) => (
                        <button
                          key={opt.label}
                          onClick={() => {
                            setWidth(opt.w);
                            setHeight(opt.h);
                          }}
                          className={`rounded-md border px-3 py-1.5 font-medium ${
                            width === opt.w && height === opt.h
                              ? 'border-blue-500 bg-blue-600 text-white'
                              : 'border-white/10 bg-[#191F2B] text-slate-300'
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                    <label className="flex items-center gap-2 text-slate-300">
                      <span>Frame Rate:</span>
                      <select value={fps} onChange={(e) => setFps(Number(e.target.value))} className="studio-input rounded-md px-2 py-1">
                        {[24, 25, 30, 50, 60].map((v) => (
                          <option key={v} value={v}>{v} fps</option>
                        ))}
                      </select>
                    </label>
                  </div>
                ) : (
                  <div className="grid grid-cols-3 gap-3">
                    <label className="space-y-1">
                      <span className="text-slate-400">Width (px)</span>
                      <input type="number" min={240} max={3840} value={width} onChange={(e) => setWidth(Number(e.target.value) || 1920)} className="studio-input w-full rounded-md px-2.5 py-1.5" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-slate-400">Height (px)</span>
                      <input type="number" min={240} max={3840} value={height} onChange={(e) => setHeight(Number(e.target.value) || 1080)} className="studio-input w-full rounded-md px-2.5 py-1.5" />
                    </label>
                    <label className="space-y-1">
                      <span className="text-slate-400">Frame Rate</span>
                      <input type="number" min={15} max={120} value={fps} onChange={(e) => setFps(Number(e.target.value) || 30)} className="studio-input w-full rounded-md px-2.5 py-1.5" />
                    </label>
                  </div>
                )}
              </div>

              {/* Crisp Differentiation: 9:16 Vertical Shorts (15s/30s/40s/60s Max 60s) vs 16:9 Full Video */}
              {formatId === 'portrait' ? (
                <div className="rounded-xl border border-pink-500/35 bg-pink-950/20 p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-bold text-pink-200">Short / Reel Target Duration (Strict Max 60s)</div>
                      <div className="text-[11px] text-slate-300">
                        Unlike 16:9 full videos, AI picks and edits only the strongest highlight window up to your chosen Short length.
                      </div>
                    </div>
                    <span className="rounded-full bg-pink-500/20 px-2.5 py-0.5 text-[10px] font-bold text-pink-200">
                      9:16 SHORTS MODE
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    {[
                      { sec: 15 as const, tag: 'Fast Hook' },
                      { sec: 30 as const, tag: 'Recommended' },
                      { sec: 40 as const, tag: 'Mid Story' },
                      { sec: 60 as const, tag: 'Max 60s Limit' },
                    ].map((opt) => (
                      <button
                        key={opt.sec}
                        type="button"
                        onClick={() => setShortDurationSec(opt.sec)}
                        className={`rounded-lg border px-3 py-2 text-left transition ${
                          shortDurationSec === opt.sec
                            ? 'border-pink-400 bg-pink-600/30 text-white shadow'
                            : 'border-white/10 bg-[#141925] text-slate-300 hover:border-pink-500/40'
                        }`}
                      >
                        <div className="text-sm font-extrabold">{opt.sec}s Short</div>
                        <div className="text-[10px] text-slate-400">{opt.tag}</div>
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="rounded-xl border border-indigo-500/25 bg-indigo-950/15 px-3.5 py-2.5 text-[11px] text-indigo-200">
                  <strong>Full-Length Edit Mode:</strong> AI analyzes and preserves your complete raw video timeline (switch to <strong>Portrait 9:16</strong> above for 15s / 30s / 40s / 60s Shorts).
                </div>
              )}
            </div>
          )}

          {step === 3 && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-white">3. Import Media & Assets (Optional)</h3>
                  <p className="text-slate-400">Pick a main video from your local library or upload footage, B-roll, SFX, images, logos & music.</p>
                </div>
              </div>

              <div className="grid gap-3 md:grid-cols-2">
                <div className="studio-well space-y-2 rounded-lg p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-slate-200">Main Video</span>
                    <label className="inline-flex cursor-pointer items-center gap-1 rounded-md bg-blue-600/20 px-2 py-1 text-[11px] font-medium text-blue-300 hover:bg-blue-600/30">
                      <Upload className="h-3 w-3" /> Upload New
                      <input type="file" accept="video/*" className="hidden" onChange={(e) => e.target.files?.[0] && handleUploadNewMainVideo(e.target.files[0])} />
                    </label>
                  </div>
                  <select value={mainVideoId} onChange={(e) => setMainVideoId(e.target.value)} className="studio-input w-full rounded-lg px-2.5 py-2">
                    <option value="">Blank Timeline (Import inside editor)</option>
                    {usableVideos.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.title} ({formatDuration(v.duration)}, {v.width}×{v.height})
                      </option>
                    ))}
                  </select>
                  <div className="mt-2 space-y-2 rounded-lg border border-pink-500/20 bg-pink-950/15 p-2.5">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold text-pink-200">
                      <Youtube className="h-3.5 w-3.5 text-rose-400" /> Or Import 16:9 YouTube Link Directly
                    </div>
                    <div className="flex gap-1.5">
                      <input
                        value={ytImportUrl}
                        onChange={(e) => setYtImportUrl(e.target.value)}
                        placeholder="https://www.youtube.com/watch?v=..."
                        disabled={ytImporting}
                        className="studio-input min-w-0 flex-1 rounded-lg px-2.5 py-1.5 text-[11px]"
                      />
                      <button
                        type="button"
                        disabled={ytImporting || !ytImportUrl.trim()}
                        onClick={handleImportYouTubeMainVideo}
                        className="shrink-0 rounded-lg bg-rose-600 px-2.5 py-1.5 text-[11px] font-bold text-white hover:bg-rose-500 disabled:opacity-45"
                      >
                        {ytImporting ? `${ytImportPct}%` : 'Import'}
                      </button>
                    </div>
                    <label className="flex items-center gap-1.5 text-[10px] text-slate-400">
                      <input type="checkbox" checked={ytRightsOk} onChange={(e) => setYtRightsOk(e.target.checked)} />
                      I confirm I own or have permission to edit this 16:9 video.
                    </label>
                    {ytImporting && (
                      <div className="space-y-1">
                        <div className="flex justify-between text-[10px] text-pink-200">
                          <span className="truncate">{ytImportStage}</span>
                          <span>{ytImportPct}%</span>
                        </div>
                        <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                          <div className="h-full rounded-full bg-pink-500 transition-all duration-300" style={{ width: `${Math.max(5, ytImportPct)}%` }} />
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                <div className="studio-well space-y-2 rounded-lg p-3.5">
                  <span className="font-semibold text-slate-200">Reference Style Video (Optional)</span>
                  <select value={refVideoId} onChange={(e) => setRefVideoId(e.target.value)} className="studio-input w-full rounded-lg px-2.5 py-2">
                    <option value="">None</option>
                    {usableVideos.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.title} ({v.category})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {/* Additional clips multi-select + Smart Media assets uploaders */}
              <div className="studio-well space-y-2 rounded-lg p-3.5">
                <div className="font-semibold text-slate-200">Additional Project Assets (B-Roll, SFX, Images, Logos, Music)</div>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                  {[
                    { cat: 'broll', label: 'B-Roll Clips', accept: 'video/*', icon: Film },
                    { cat: 'sfx', label: 'Sound Effects', accept: 'audio/*', icon: Music },
                    { cat: 'pip_media', label: 'Images / PIP', accept: 'image/*,video/*', icon: Image },
                    { cat: 'logos', label: 'Logos', accept: 'image/*', icon: Sparkles },
                    { cat: 'bgm', label: 'Music Track', accept: 'audio/*', icon: Music },
                  ].map((item) => {
                    const Icon = item.icon;
                    return (
                      <label
                        key={item.cat}
                        className="flex cursor-pointer flex-col items-center justify-center gap-1 rounded-lg border border-white/10 bg-[#191F2B] p-2.5 text-center hover:border-blue-500/40"
                      >
                        <Icon className="h-4 w-4 text-blue-400" />
                        <span className="text-[11px] font-medium text-slate-200">{item.label}</span>
                        <input
                          type="file"
                          multiple
                          accept={item.accept}
                          className="hidden"
                          onChange={(e) => handleQueueMediaFiles(item.cat, e.target.files)}
                        />
                      </label>
                    );
                  })}
                </div>
                {queuedAssets.length > 0 && (
                  <div className="pt-1 text-[11px] text-emerald-300">
                    Queued {queuedAssets.reduce((s, x) => s + x.files.length, 0)} custom asset(s) to associate with this project.
                  </div>
                )}
                {usableVideos.length > 1 && (
                  <div className="pt-1">
                    <div className="mb-1 text-[11px] text-slate-400">Append Additional Library Videos (Optional):</div>
                    <div className="flex max-h-24 flex-wrap gap-1.5 overflow-y-auto">
                      {usableVideos
                        .filter((v) => v.id !== mainVideoId)
                        .map((v) => {
                          const checked = extraVideoIds.includes(v.id);
                          return (
                            <button
                              key={v.id}
                              type="button"
                              onClick={() =>
                                setExtraVideoIds((p) => (checked ? p.filter((x) => x !== v.id) : [...p, v.id]))
                              }
                              className={`rounded-md border px-2 py-1 text-[11px] ${
                                checked ? 'border-blue-500 bg-blue-500/20 text-blue-200' : 'border-white/10 bg-[#191F2B] text-slate-300'
                              }`}
                            >
                              {checked ? '✓ ' : '+ '}
                              {v.title}
                            </button>
                          );
                        })}
                    </div>
                  </div>
                )}
              </div>

              {/* Crisp Differentiation: 9:16 Vertical Shorts (15s/30s/40s/60s Max 60s) vs 16:9 Full Video */}
              {formatId === 'portrait' ? (
                <div className="rounded-xl border border-pink-500/35 bg-pink-950/20 p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-bold text-pink-200">Short / Reel Target Duration (Strict Max 60s)</div>
                      <div className="text-[11px] text-slate-300">
                        Unlike 16:9 full videos, AI picks and edits only the strongest highlight window up to your chosen Short length.
                      </div>
                    </div>
                    <span className="rounded-full bg-pink-500/20 px-2.5 py-0.5 text-[10px] font-bold text-pink-200">
                      9:16 SHORTS MODE
                    </span>
                  </div>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    {[
                      { sec: 15 as const, tag: 'Fast Hook' },
                      { sec: 30 as const, tag: 'Recommended' },
                      { sec: 40 as const, tag: 'Mid Story' },
                      { sec: 60 as const, tag: 'Max 60s Limit' },
                    ].map((opt) => (
                      <button
                        key={opt.sec}
                        type="button"
                        onClick={() => setShortDurationSec(opt.sec)}
                        className={`rounded-lg border px-3 py-2 text-left transition ${
                          shortDurationSec === opt.sec
                            ? 'border-pink-400 bg-pink-600/30 text-white shadow'
                            : 'border-white/10 bg-[#141925] text-slate-300 hover:border-pink-500/40'
                        }`}
                      >
                        <div className="text-sm font-extrabold">{opt.sec}s Short</div>
                        <div className="text-[10px] text-slate-400">{opt.tag}</div>
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="rounded-xl border border-indigo-500/25 bg-indigo-950/15 px-3.5 py-2.5 text-[11px] text-indigo-200">
                  <strong>Full-Length Edit Mode:</strong> AI analyzes and preserves your complete raw video timeline (switch to <strong>Portrait 9:16</strong> above for 15s / 30s / 40s / 60s Shorts).
                </div>
              )}
            </div>
          )}

          {step === 4 && (
            <div className="space-y-3">
              <h3 className="text-sm font-semibold text-white">4. Select Editing Mode</h3>
              <p className="text-slate-400">Choose how much control you want over cutting, effects and timelines.</p>
              <div className="grid gap-3 md:grid-cols-3">
                {[
                  {
                    id: 'auto_pilot' as const,
                    title: 'Auto Pilot',
                    tag: 'Fastest',
                    desc: 'AI analyzes footage, cuts pauses, adds zoom/captions/SFX, runs QC, and prepares your edit automatically.',
                  },
                  {
                    id: 'ai_assisted' as const,
                    title: 'AI Assisted',
                    tag: 'Recommended',
                    desc: 'Create an editable timeline and use the AI Assistant or 1-click AI Edit passes while reviewing every change.',
                  },
                  {
                    id: 'manual' as const,
                    title: 'Manual Editing',
                    tag: 'Pro NLE',
                    desc: 'Direct multi-track timeline control from scratch with drag-and-drop cuts, keyframes, LUTs and audio mixing.',
                  },
                ].map((m) => (
                  <button
                    key={m.id}
                    onClick={() => setEditMode(m.id)}
                    className={`flex flex-col items-start gap-2 rounded-lg border p-4 text-left transition ${
                      editMode === m.id ? 'border-blue-500 bg-blue-500/10' : 'border-white/10 bg-[#191F2B] hover:border-white/20'
                    }`}
                  >
                    <div className="flex w-full items-center justify-between">
                      <span className="font-semibold text-white">{m.title}</span>
                      <span className="rounded bg-white/10 px-2 py-0.5 text-[10px] font-medium text-blue-300">{m.tag}</span>
                    </div>
                    <p className="text-[11px] leading-relaxed text-slate-400">{m.desc}</p>
                  </button>
                ))}
              </div>
            </div>
          )}

          {step === 5 && (
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-white">5. Select Editing Style (Optional)</h3>
                  <p className="text-slate-400">Pick a curated preset or one of your analyzed Custom Reference Styles.</p>
                </div>
                <Palette className="h-4 w-4 text-blue-400" />
              </div>

              <div className="grid gap-2.5 sm:grid-cols-2">
                {BUILTIN_EDIT_STYLES.map((st) => (
                  <button
                    key={st.id}
                    onClick={() => setStyleChoice(st.id)}
                    className={`rounded-lg border p-3 text-left transition ${
                      styleChoice === st.id ? 'border-blue-500 bg-blue-500/10' : 'border-white/10 bg-[#191F2B] hover:border-white/20'
                    }`}
                  >
                    <div className="font-semibold text-white">{st.name}</div>
                    <div className="mt-0.5 text-[11px] text-slate-400">{st.desc}</div>
                  </button>
                ))}
                {refStyles.map((rs) => (
                  <button
                    key={rs.id}
                    onClick={() => setStyleChoice(rs.id)}
                    className={`rounded-lg border p-3 text-left transition ${
                      styleChoice === rs.id ? 'border-blue-500 bg-blue-500/10' : 'border-white/10 bg-[#191F2B] hover:border-white/20'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-white">{rs.name}</span>
                      <span className="rounded bg-blue-500/20 px-1.5 py-0.5 text-[10px] text-blue-300">Reference</span>
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-slate-400">{rs.description}</div>
                  </button>
                ))}
              </div>
            </div>
          )}

          {step === 6 && (
            <div className="space-y-4">
              <h3 className="text-sm font-semibold text-white">6. Review & Create Project</h3>
              <div className="studio-well grid gap-3 rounded-lg p-4 sm:grid-cols-2">
                <div>
                  <div className="text-[11px] text-slate-400">Project Name</div>
                  <div className="font-semibold text-white">{projectName}</div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Canvas Format &amp; Duration Mode</div>
                  <div className="font-semibold text-white">
                    {width}×{height} @ {fps} fps • {height > width && formatId === 'portrait' ? `9:16 Short (${shortDurationSec}s, max 60s)` : 'Full Video Duration'}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Main Source Media</div>
                  <div className="font-semibold text-white">
                    {usableVideos.find((v) => v.id === mainVideoId)?.title || 'Blank Timeline'}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Mode & Style</div>
                  <div className="font-semibold text-white">
                    {editMode.replace('_', ' ')} • {BUILTIN_EDIT_STYLES.find((s) => s.id === styleChoice)?.name || refStyles.find((s) => s.id === styleChoice)?.name || 'Custom'}
                  </div>
                </div>
              </div>
              {editMode === 'auto_pilot' && !mainVideoId && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-amber-200">
                  Note: Auto Pilot needs a main video; creating blank timeline first so you can import media anytime.
                </div>
              )}
            </div>
          )}
        </div>

        {/* Footer Controls */}
        <div className="flex items-center justify-between border-t border-white/[0.08] bg-[#0B0D12] px-6 py-3.5">
          <StudioButton
            variant="ghost"
            onClick={() => (step > 1 ? setStep(step - 1) : onClose())}
          >
            <ChevronLeft className="h-3.5 w-3.5" /> {step > 1 ? 'Back' : 'Cancel'}
          </StudioButton>

          <div className="flex items-center gap-2">
            {(step === 3 || step === 5) && (
              <StudioButton variant="secondary" onClick={() => setStep(step + 1)}>
                <SkipForward className="h-3.5 w-3.5" /> Skip Step
              </StudioButton>
            )}
            {step < 6 ? (
              <StudioButton variant="primary" onClick={() => setStep(step + 1)}>
                Continue <ChevronRight className="h-3.5 w-3.5" />
              </StudioButton>
            ) : (
              <StudioButton variant="primary" disabled={creating} onClick={handleCreate}>
                {editMode === 'auto_pilot' ? <Wand2 className="h-3.5 w-3.5" /> : <Check className="h-3.5 w-3.5" />}
                {creating ? 'Creating...' : editMode === 'auto_pilot' ? 'Create & Start Auto Pilot' : 'Create Project'}
              </StudioButton>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
