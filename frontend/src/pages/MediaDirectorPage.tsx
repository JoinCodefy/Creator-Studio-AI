import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  CheckCircle2,
  Clapperboard,
  Film,
  FolderKanban,
  Layers,
  Music,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Sticker,
  Trash2,
  Upload,
  Volume2,
  Wand2,
} from 'lucide-react';
import { api, formatBytes, formatDuration } from '../api/client';
import { JobProgressBanner } from '../components/JobProgressBanner';
import {
  CustomAssetRecord,
  DirectorAssetCategory,
  DirectorControls,
  DirectorMode,
  DirectorPlacement,
  DirectorPlanRecord,
  DirectorStorageMode,
  JobRecord,
  PageId,
  ProjectRecord,
  VideoRecord,
} from '../types';

interface MediaDirectorPageProps {
  videos: VideoRecord[];
  projects: ProjectRecord[];
  activeProjectId: string | null;
  jobs: JobRecord[];
  onSelectProject: (projectId: string) => void;
  onRefreshProjects: () => Promise<void>;
  onOpenPage: (page: PageId) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const CATEGORIES: Array<{
  id: DirectorAssetCategory;
  label: string;
  accept: string;
  formats: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  hint: string;
}> = [
  { id: 'sound_effect', label: 'Sound Effects', accept: '.wav,.mp3,.flac,.aac,.m4a,.ogg', formats: 'WAV, MP3, FLAC, M4A, OGG', icon: Volume2, hint: 'Whoosh, pop, impact, riser, typing, notification, click' },
  { id: 'broll_video', label: 'Custom B-Roll Videos', accept: '.mp4,.mov,.webm,.mkv,.avi', formats: 'MP4, MOV, WebM, MKV', icon: Film, hint: 'Matched to speech topics with highlight trimming' },
  { id: 'pip_media', label: 'PIP Images & Videos', accept: '.png,.jpg,.jpeg,.webp,.svg,.mp4,.mov,.webm', formats: 'PNG, JPG, WebP, SVG, MP4, MOV', icon: Layers, hint: 'Floating cards, screenshots, split screen, comparisons' },
  { id: 'overlay_sticker', label: 'Overlays & Stickers', accept: '.png,.webp,.svg,.mp4,.mov,.webm,.jpg', formats: 'Transparent PNG, SVG, WebP, MP4', icon: Sticker, hint: 'Arrows, circles, badges, icons & animated overlays' },
  { id: 'bgm', label: 'Background Music', accept: '.mp3,.wav,.flac,.aac,.m4a,.ogg', formats: 'MP3, WAV, FLAC, M4A, OGG', icon: Music, hint: 'Auto-ducked under dialogue with section crossfades' },
  { id: 'logo_brand', label: 'Logos & Brand Assets', accept: '.png,.svg,.webp,.jpg,.jpeg', formats: 'Transparent PNG, SVG, WebP, JPG', icon: Sparkles, hint: 'Corner watermark or intro/outro brand placement' },
  { id: 'reference_visual', label: 'Reference Visuals', accept: '.png,.jpg,.jpeg,.webp,.svg,.mp4,.mov', formats: 'PNG, JPG, WebP, SVG, MP4', icon: Clapperboard, hint: 'Mood boards & visual composition references' },
];

const DEFAULT_CONTROLS: DirectorControls = {
  mode: 'ai_assisted',
  effect_intensity: 0.65,
  broll_frequency: 0.6,
  sfx_frequency: 0.55,
  pip_size: 0.28,
  animation_speed: 1.0,
  transition_intensity: 0.6,
  music_volume: 0.16,
  subtitle_position: 'bottom',
  max_overlay_count: 12,
  prefer_gemini: true,
  whisper_model: 'base',
  transcript_language: 'auto',
};

export const MediaDirectorPage: React.FC<MediaDirectorPageProps> = ({
  videos,
  projects,
  activeProjectId,
  jobs,
  onSelectProject,
  onRefreshProjects,
  onOpenPage,
  onNotify,
}) => {
  const [selectedProjectId, setSelectedProjectId] = useState<string>(activeProjectId || projects[0]?.id || '');
  const activeProject = useMemo(
    () => projects.find((p) => p.id === selectedProjectId) || projects[0] || null,
    [projects, selectedProjectId]
  );

  const [selectedVideoId, setSelectedVideoId] = useState<string>(
    activeProject?.source_video_id || videos.find((v) => !v.missing)?.id || ''
  );
  const [activeCategory, setActiveCategory] = useState<DirectorAssetCategory>('sound_effect');
  const [uploadStorageMode, setUploadStorageMode] = useState<DirectorStorageMode>('temporary');
  const [storageFilter, setStorageFilter] = useState<'all' | 'temporary' | 'permanent'>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);

  const [assets, setAssets] = useState<CustomAssetRecord[]>([]);
  const [editingAssetId, setEditingAssetId] = useState<string | null>(null);
  const [editName, setEditName] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editTags, setEditTags] = useState('');

  const [controls, setControls] = useState<DirectorControls>(DEFAULT_CONTROLS);
  const [plan, setPlan] = useState<DirectorPlanRecord | null>(null);
  const [directorJobId, setDirectorJobId] = useState<string | null>(null);
  const [renderJobId, setRenderJobId] = useState<string | null>(null);
  const [manualStartTime, setManualStartTime] = useState<number>(2.0);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const replaceInputRef = useRef<HTMLInputElement | null>(null);
  const [replaceTargetId, setReplaceTargetId] = useState<string | null>(null);

  useEffect(() => {
    if (activeProjectId && activeProjectId !== selectedProjectId) {
      setSelectedProjectId(activeProjectId);
    }
  }, [activeProjectId]);

  useEffect(() => {
    if (activeProject?.source_video_id && !selectedVideoId) {
      setSelectedVideoId(activeProject.source_video_id);
    }
  }, [activeProject]);

  const loadAssetsAndPlan = async (pid: string) => {
    try {
      const res = await api.directorListAssets({
        project_id: pid || undefined,
        storage_mode: storageFilter === 'all' ? undefined : storageFilter,
        search: searchQuery.trim() || undefined,
      });
      setAssets(res.assets || []);
    } catch (e: any) {
      onNotify(e.message || 'Failed loading assets', 'err');
    }
    if (pid) {
      try {
        const pr = await api.directorGetPlan(pid);
        setPlan(pr.plan || null);
        if (pr.plan?.controls) {
          setControls({ ...DEFAULT_CONTROLS, ...pr.plan.controls });
        }
      } catch {
        setPlan(null);
      }
    }
  };

  useEffect(() => {
    loadAssetsAndPlan(selectedProjectId);
  }, [selectedProjectId, storageFilter]);

  useEffect(() => {
    const t = setTimeout(() => {
      loadAssetsAndPlan(selectedProjectId);
    }, 220);
    return () => clearTimeout(t);
  }, [searchQuery]);

  const activeDirectorJob = useMemo(
    () => jobs.find((j) => j.id === directorJobId) || null,
    [jobs, directorJobId]
  );

  const activeRenderJob = useMemo(
    () => jobs.find((j) => j.id === renderJobId) || null,
    [jobs, renderJobId]
  );

  useEffect(() => {
    if (activeDirectorJob?.status === 'completed') {
      loadAssetsAndPlan(selectedProjectId);
      onRefreshProjects();
      onNotify(
        controls.mode === 'full_auto'
          ? 'AI Smart Media Director finished & applied placements to timeline!'
          : 'AI Smart Media Director generated your placement plan!',
        'ok'
      );
      setDirectorJobId(null);
    } else if (activeDirectorJob?.status === 'failed') {
      onNotify(activeDirectorJob.error_text || 'Director job failed', 'err');
      setDirectorJobId(null);
    }
  }, [activeDirectorJob?.status]);

  useEffect(() => {
    if (activeRenderJob?.status === 'completed') {
      onNotify('Preview render finished! Open Timeline Editor or Export Center to watch.', 'ok');
      setRenderJobId(null);
    } else if (activeRenderJob?.status === 'failed') {
      onNotify(activeRenderJob.error_text || 'Render failed', 'err');
      setRenderJobId(null);
    }
  }, [activeRenderJob?.status]);

  const categoryCounts = useMemo(() => {
    const map: Record<string, number> = {};
    for (const a of assets) map[a.category] = (map[a.category] || 0) + 1;
    return map;
  }, [assets]);

  const visibleCategoryAssets = useMemo(
    () => assets.filter((a) => a.category === activeCategory),
    [assets, activeCategory]
  );

  const ensureProjectSelected = async (): Promise<string | null> => {
    if (selectedProjectId) return selectedProjectId;
    if (!selectedVideoId) {
      onNotify('Please select or import a source video first.', 'err');
      return null;
    }
    const vid = videos.find((v) => v.id === selectedVideoId);
    const created = await api.createProject({
      name: `${vid?.title || 'Media Director'} Project`,
      mode: 'ai_assisted',
      source_video_id: selectedVideoId,
    });
    await onRefreshProjects();
    setSelectedProjectId(created.id);
    onSelectProject(created.id);
    return created.id;
  };

  const handleUploadFiles = async (fileList: FileList | File[]) => {
    const arr = Array.from(fileList || []);
    if (!arr.length) return;
    const pid = await ensureProjectSelected();
    if (!pid && uploadStorageMode === 'temporary') return;

    setUploading(true);
    try {
      const res = await api.directorUploadAssets(arr, {
        category: activeCategory,
        storage_mode: uploadStorageMode,
        project_id: pid || undefined,
        prefer_gemini: controls.prefer_gemini,
      });
      await loadAssetsAndPlan(pid || selectedProjectId);
      const errCount = (res.errors || []).length;
      onNotify(
        `Uploaded ${(res.assets || []).length} asset(s) as ${uploadStorageMode.toUpperCase()}${errCount ? ` (${errCount} rejected)` : ''}.`,
        errCount ? 'err' : 'ok'
      );
    } catch (e: any) {
      onNotify(e.message || 'Upload failed', 'err');
    } finally {
      setUploading(false);
    }
  };

  const handleSaveAssetEdit = async (assetId: string) => {
    try {
      await api.directorUpdateAsset(assetId, {
        name: editName,
        description: editDesc,
        tags: editTags
          .split(',')
          .map((t) => t.trim())
          .filter(Boolean),
      });
      setEditingAssetId(null);
      await loadAssetsAndPlan(selectedProjectId);
      onNotify('Asset metadata updated', 'ok');
    } catch (e: any) {
      onNotify(e.message || 'Update failed', 'err');
    }
  };

  const handleToggleStorageMode = async (asset: CustomAssetRecord) => {
    const targetMode: DirectorStorageMode = asset.storage_mode === 'temporary' ? 'permanent' : 'temporary';
    try {
      await api.directorUpdateAsset(asset.id, { storage_mode: targetMode });
      await loadAssetsAndPlan(selectedProjectId);
      onNotify(
        targetMode === 'permanent' ? 'Saved permanently to Asset Library' : 'Moved to Temporary Project Assets',
        'ok'
      );
    } catch (e: any) {
      onNotify(e.message || 'Storage change failed', 'err');
    }
  };

  const handleCleanupTemporary = async () => {
    if (!selectedProjectId) return;
    try {
      const res = await api.directorCleanupTemp(selectedProjectId);
      await loadAssetsAndPlan(selectedProjectId);
      onNotify(
        `Cleaned ${res.removed_count} temporary project asset(s). Permanent library (${res.permanent_library_intact}) untouched!`,
        'ok'
      );
    } catch (e: any) {
      onNotify(e.message || 'Cleanup failed', 'err');
    }
  };

  const handleStartAnalyzeAndPlan = async () => {
    const pid = await ensureProjectSelected();
    if (!pid || !selectedVideoId) {
      onNotify('Choose both a Main Video and a Project first.', 'err');
      return;
    }
    try {
      const res = await api.directorStartPlan({
        project_id: pid,
        video_id: selectedVideoId,
        controls,
      });
      setDirectorJobId(res.job.id);
      onNotify(`AI Smart Media Director started (${controls.mode.toUpperCase()})...`, 'ok');
    } catch (e: any) {
      onNotify(e.message || 'Failed starting Media Director', 'err');
    }
  };

  const handlePatchPlacement = async (plcId: string, patch: Record<string, any>) => {
    if (!plan) return;
    try {
      const res = await api.directorPatchPlacement(plan.id, plcId, patch);
      setPlan(res.plan);
    } catch (e: any) {
      onNotify(e.message || 'Failed updating placement', 'err');
    }
  };

  const handleManualAdd = async (asset: CustomAssetRecord) => {
    if (!plan) {
      onNotify('Run "Analyze Video & Plan" once first (or create a plan) so manual placements sync with Smart QC.', 'err');
      return;
    }
    try {
      const res = await api.directorAddManualPlacement(plan.id, {
        project_id: selectedProjectId,
        asset_id: asset.id,
        start_time: Math.max(0, manualStartTime),
      });
      setPlan(res.plan);
      setManualStartTime((prev) => Number((prev + 3.0).toFixed(1)));
      onNotify(`Placed '${asset.name}' at ${res.placement.start_time.toFixed(1)}s`, 'ok');
    } catch (e: any) {
      onNotify(e.message || 'Manual placement failed', 'err');
    }
  };

  const handleApplyPlan = async (triggerRender = false) => {
    if (!plan || !selectedProjectId) return;
    try {
      const res = await api.directorApplyPlan(plan.id, {
        project_id: selectedProjectId,
        apply_approved_only: true,
        trigger_preview_render: triggerRender,
      });
      await onRefreshProjects();
      await loadAssetsAndPlan(selectedProjectId);
      if (res.render_job?.id) {
        setRenderJobId(res.render_job.id);
      }
      onNotify(
        `Applied ${res.applied_clips_count} AI Director clip(s) to multi-track Timeline!${triggerRender ? ' Preview render started.' : ''}`,
        'ok'
      );
    } catch (e: any) {
      onNotify(e.message || 'Failed applying plan', 'err');
    }
  };

  const handleUndoDirector = async () => {
    if (!selectedProjectId) return;
    try {
      await api.directorUndo(selectedProjectId, plan?.id);
      await onRefreshProjects();
      await loadAssetsAndPlan(selectedProjectId);
      onNotify('Reverted AI Director placements & restored previous timeline cleanly.', 'ok');
    } catch (e: any) {
      onNotify(e.message || 'Undo failed', 'err');
    }
  };

  const currentCatMeta = CATEGORIES.find((c) => c.id === activeCategory)!;
  const tempCount = assets.filter((a) => a.storage_mode === 'temporary').length;
  const permCount = assets.filter((a) => a.storage_mode === 'permanent').length;
  const approvedCount = (plan?.placements || []).filter((p) => p.approved).length;

  return (
    <div className="space-y-6">
      {/* Hero Header */}
      <div className="rounded-2xl border border-amber-500/25 bg-gradient-to-br from-slate-900 via-slate-900 to-amber-950/30 p-5 shadow-xl">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full bg-amber-500/15 px-3 py-1 text-xs font-semibold text-amber-300 border border-amber-500/30">
              <Sparkles size={13} />
              AI SMART MEDIA DIRECTOR
            </div>
            <h1 className="mt-2 text-2xl font-bold text-white tracking-tight">
              Custom Asset Intelligence & Automated Multi-Track Direction
            </h1>
            <p className="mt-1 text-sm text-slate-300 max-w-3xl">
              Upload temporary project SFX, B-Roll, PIP cards, logos, stickers, or music — AI analyzes your speech, scenes, faces, and sound levels to generate a transparent, editable timeline placement plan.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={handleCleanupTemporary}
              disabled={!selectedProjectId || tempCount === 0}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-500/20 disabled:opacity-40"
              title="Delete only temporary project assets. Permanent library stays untouched."
            >
              <Trash2 size={14} /> Cleanup Temp Assets ({tempCount})
            </button>
            <button
              onClick={() => onOpenPage('editor')}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700"
            >
              <Layers size={14} /> Open Timeline Editor
            </button>
          </div>
        </div>

        {/* Step 1: Main Video & Project Selector */}
        <div className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-3">
          <div>
            <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
              Target Project
            </label>
            <div className="flex gap-2">
              <select
                value={selectedProjectId}
                onChange={(e) => {
                  setSelectedProjectId(e.target.value);
                  onSelectProject(e.target.value);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
              >
                <option value="">-- Select or auto-create project --</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.id.slice(0, 10)})
                  </option>
                ))}
              </select>
              <button
                onClick={async () => {
                  const vid = videos.find((v) => v.id === selectedVideoId);
                  if (!vid) {
                    onNotify('Select a Main Video first', 'err');
                    return;
                  }
                  const created = await api.createProject({
                    name: `${vid.title} Director`,
                    mode: 'ai_assisted',
                    source_video_id: vid.id,
                  });
                  await onRefreshProjects();
                  setSelectedProjectId(created.id);
                  onSelectProject(created.id);
                  onNotify(`Created project '${created.name}'`, 'ok');
                }}
                className="rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 whitespace-nowrap"
              >
                <Plus size={14} className="inline mr-1" /> New
              </button>
            </div>
          </div>

          <div>
            <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
              Main Video to Direct
            </label>
            <select
              value={selectedVideoId}
              onChange={(e) => setSelectedVideoId(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            >
              <option value="">-- Choose video from Library --</option>
              {videos.filter((v) => !v.missing).map((v) => (
                <option key={v.id} value={v.id}>
                  {v.title} ({formatDuration(v.duration)} • {v.width}×{v.height})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400 mb-1">
              Upload Storage Mode & Filter
            </label>
            <div className="flex gap-2">
              <button
                onClick={() => setUploadStorageMode('temporary')}
                className={`flex-1 rounded-lg px-2.5 py-2 text-xs font-semibold border transition ${
                  uploadStorageMode === 'temporary'
                    ? 'border-amber-500 bg-amber-500/20 text-amber-200'
                    : 'border-slate-700 bg-slate-900 text-slate-400'
                }`}
              >
                Temporary (Project)
              </button>
              <button
                onClick={() => setUploadStorageMode('permanent')}
                className={`flex-1 rounded-lg px-2.5 py-2 text-xs font-semibold border transition ${
                  uploadStorageMode === 'permanent'
                    ? 'border-emerald-500 bg-emerald-500/20 text-emerald-200'
                    : 'border-slate-700 bg-slate-900 text-slate-400'
                }`}
              >
                Permanent Library
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Main 2-Column Workspace: Left = 7 Categories + Assets, Right = Controls + Placement Plan */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        {/* LEFT COLUMN (7 cols): Asset Manager */}
        <div className="xl:col-span-7 space-y-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4">
            {/* Category Strip */}
            <div className="flex flex-wrap gap-1.5">
              {CATEGORIES.map((cat) => {
                const Icon = cat.icon;
                const active = activeCategory === cat.id;
                const cnt = categoryCounts[cat.id] || 0;
                return (
                  <button
                    key={cat.id}
                    onClick={() => setActiveCategory(cat.id)}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium transition ${
                      active
                        ? 'bg-amber-500 text-slate-950 font-semibold shadow'
                        : 'bg-slate-800/80 text-slate-300 hover:bg-slate-800'
                    }`}
                  >
                    <Icon size={14} />
                    {cat.label}
                    <span className={`ml-0.5 rounded-full px-1.5 py-0.2 text-[10px] ${active ? 'bg-slate-950/20 text-slate-950' : 'bg-slate-700 text-slate-300'}`}>
                      {cnt}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Drag & Drop Upload Box */}
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(false);
                if (e.dataTransfer.files?.length) handleUploadFiles(e.dataTransfer.files);
              }}
              onClick={() => fileInputRef.current?.click()}
              className={`mt-4 cursor-pointer rounded-xl border-2 border-dashed p-5 text-center transition ${
                dragOver
                  ? 'border-amber-400 bg-amber-500/10'
                  : 'border-slate-700 bg-slate-950/60 hover:border-amber-500/50 hover:bg-slate-900'
              }`}
            >
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept={currentCatMeta.accept}
                className="hidden"
                onChange={(e) => {
                  if (e.target.files?.length) handleUploadFiles(e.target.files);
                  e.target.value = '';
                }}
              />
              <Upload className="mx-auto text-amber-400 mb-2" size={24} />
              <div className="text-sm font-semibold text-white">
                {uploading ? 'Analyzing & importing custom assets...' : `Drop ${currentCatMeta.label} here or click to select multiple files`}
              </div>
              <div className="mt-1 text-xs text-slate-400">
                {currentCatMeta.hint} • Formats: <span className="text-slate-300">{currentCatMeta.formats}</span>
              </div>
              <div className="mt-2 inline-flex items-center gap-2 rounded-full bg-slate-800 px-3 py-1 text-[11px]">
                <FolderKanban size={12} className={uploadStorageMode === 'temporary' ? 'text-amber-400' : 'text-emerald-400'} />
                Uploading as{' '}
                <strong className={uploadStorageMode === 'temporary' ? 'text-amber-300' : 'text-emerald-300'}>
                  {uploadStorageMode === 'temporary' ? 'Temporary Project Asset' : 'Permanent Library Asset'}
                </strong>
              </div>
            </div>

            {/* Search & Storage Filter Bar */}
            <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
              <div className="relative flex-1 min-w-[200px]">
                <Search size={14} className="absolute left-3 top-2.5 text-slate-400" />
                <input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder={`Search ${currentCatMeta.label.toLowerCase()} by name or tags...`}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 pl-9 pr-3 py-1.5 text-xs text-white"
                />
              </div>
              <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
                {(['all', 'temporary', 'permanent'] as const).map((m) => (
                  <button
                    key={m}
                    onClick={() => setStorageFilter(m)}
                    className={`rounded px-2.5 py-1 capitalize ${
                      storageFilter === m ? 'bg-slate-800 text-white font-semibold' : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {m} {m === 'temporary' ? `(${tempCount})` : m === 'permanent' ? `(${permCount})` : `(${assets.length})`}
                  </button>
                ))}
              </div>
            </div>

            {/* Uploaded Assets Grid for Active Category */}
            <input
              ref={replaceInputRef}
              type="file"
              accept={currentCatMeta.accept}
              className="hidden"
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (file && replaceTargetId) {
                  try {
                    await api.directorReplaceAsset(replaceTargetId, file);
                    await loadAssetsAndPlan(selectedProjectId);
                    onNotify('Asset file replaced & re-analyzed', 'ok');
                  } catch (err: any) {
                    onNotify(err.message || 'Replace failed', 'err');
                  }
                }
                setReplaceTargetId(null);
                e.target.value = '';
              }}
            />

            <div className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-3 max-h-[540px] overflow-y-auto pr-1">
              {visibleCategoryAssets.length === 0 ? (
                <div className="col-span-2 rounded-xl border border-slate-800 bg-slate-950/50 py-10 text-center text-xs text-slate-400">
                  No assets in <strong className="text-slate-200">{currentCatMeta.label}</strong> yet. Drop files above to analyze!
                </div>
              ) : (
                visibleCategoryAssets.map((a) => {
                  const isEditing = editingAssetId === a.id;
                  const kind = a.analysis?.kind || 'image';
                  return (
                    <div
                      key={a.id}
                      className="rounded-xl border border-slate-800 bg-slate-950/90 p-3 flex flex-col justify-between gap-2"
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="text-sm font-semibold text-white truncate" title={a.name}>
                              {a.name}
                            </div>
                            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10px]">
                              <span
                                className={`rounded px-1.5 py-0.5 font-semibold ${
                                  a.storage_mode === 'temporary'
                                    ? 'bg-amber-500/20 text-amber-300 border border-amber-500/30'
                                    : 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                                }`}
                              >
                                {a.storage_mode === 'temporary' ? 'TEMP' : 'PERMANENT'}
                              </span>
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">{a.asset_format}</span>
                              {a.duration > 0 && (
                                <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">{a.duration.toFixed(1)}s</span>
                              )}
                              {a.width > 0 && (
                                <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                                  {a.width}×{a.height}
                                </span>
                              )}
                              {a.has_alpha && (
                                <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-cyan-300">Alpha</span>
                              )}
                              <span className="text-slate-500">{formatBytes(a.file_size)}</span>
                            </div>
                          </div>
                        </div>

                        {/* Inline Real Preview */}
                        <div className="mt-2 rounded-lg overflow-hidden border border-slate-800 bg-slate-900">
                          {kind === 'audio' ? (
                            <div className="p-2">
                              <audio controls preload="none" src={api.directorAssetFileUrl(a.id)} className="w-full h-8" />
                              <div className="mt-1 text-[10px] text-slate-400 flex justify-between">
                                <span>
                                  {a.analysis?.sfx_purpose
                                    ? `Purpose: ${a.analysis.sfx_purpose}`
                                    : a.analysis?.mood
                                    ? `Mood: ${a.analysis.mood} (~${Math.round(a.analysis.bpm_estimate || 100)} BPM)`
                                    : 'Audio'}
                                </span>
                                {a.analysis?.peak_db !== undefined && <span>Peak: {a.analysis.peak_db} dB</span>}
                              </div>
                            </div>
                          ) : kind === 'video' ? (
                            <video
                              controls
                              muted
                              preload="metadata"
                              poster={a.preview_path ? api.directorAssetPreviewUrl(a.id) : undefined}
                              src={api.directorAssetFileUrl(a.id)}
                              className="w-full h-28 object-cover bg-black"
                            />
                          ) : (
                            <div
                              className="w-full h-28 flex items-center justify-center p-1"
                              style={{
                                backgroundImage:
                                  'linear-gradient(45deg, #0f172a 25%, #1e293b 25%, #1e293b 50%, #0f172a 50%, #0f172a 75%, #1e293b 75%)',
                                backgroundSize: '16px 16px',
                              }}
                            >
                              <img
                                src={api.directorAssetPreviewUrl(a.id)}
                                alt={a.name}
                                className="max-h-full max-w-full object-contain"
                              />
                            </div>
                          )}
                        </div>

                        {isEditing ? (
                          <div className="mt-2 space-y-1.5 text-xs">
                            <input
                              value={editName}
                              onChange={(e) => setEditName(e.target.value)}
                              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                              placeholder="Asset name"
                            />
                            <input
                              value={editDesc}
                              onChange={(e) => setEditDesc(e.target.value)}
                              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-200"
                              placeholder="Description"
                            />
                            <input
                              value={editTags}
                              onChange={(e) => setEditTags(e.target.value)}
                              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-300"
                              placeholder="comma-separated tags"
                            />
                            <div className="flex gap-1.5">
                              <button
                                onClick={() => handleSaveAssetEdit(a.id)}
                                className="rounded bg-amber-500 px-2.5 py-1 text-xs font-semibold text-slate-950"
                              >
                                Save
                              </button>
                              <button
                                onClick={() => setEditingAssetId(null)}
                                className="rounded bg-slate-800 px-2.5 py-1 text-xs text-slate-300"
                              >
                                Cancel
                              </button>
                            </div>
                          </div>
                        ) : (
                          <>
                            <p className="mt-1.5 text-[11px] text-slate-300 line-clamp-2">{a.description}</p>
                            <div className="mt-1 flex flex-wrap gap-1">
                              {(a.tags || []).slice(0, 6).map((t) => (
                                <span key={t} className="rounded bg-slate-800/90 px-1.5 py-0.5 text-[10px] text-slate-400">
                                  #{t}
                                </span>
                              ))}
                            </div>
                          </>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-1 pt-2 border-t border-slate-800/80 text-[11px]">
                        <div className="flex items-center gap-1">
                          <button
                            onClick={() => {
                              setEditingAssetId(a.id);
                              setEditName(a.name);
                              setEditDesc(a.description);
                              setEditTags((a.tags || []).join(', '));
                            }}
                            className="rounded bg-slate-800 px-2 py-1 text-slate-200 hover:bg-slate-700"
                          >
                            Edit
                          </button>
                          <button
                            onClick={() => {
                              setReplaceTargetId(a.id);
                              replaceInputRef.current?.click();
                            }}
                            className="rounded bg-slate-800 px-2 py-1 text-slate-200 hover:bg-slate-700"
                          >
                            Replace
                          </button>
                          <button
                            onClick={() => handleToggleStorageMode(a)}
                            className="rounded bg-slate-800 px-2 py-1 text-cyan-300 hover:bg-slate-700"
                          >
                            {a.storage_mode === 'temporary' ? 'Save Perm' : 'Make Temp'}
                          </button>
                        </div>
                        <div className="flex items-center gap-1">
                          {plan && (
                            <button
                              onClick={() => handleManualAdd(a)}
                              className="rounded bg-amber-500/20 px-2 py-1 text-amber-200 hover:bg-amber-500/35"
                              title={`Place at ${manualStartTime}s`}
                            >
                              + Place @{manualStartTime}s
                            </button>
                          )}
                          <button
                            onClick={async () => {
                              await api.directorDeleteAsset(a.id);
                              await loadAssetsAndPlan(selectedProjectId);
                              onNotify('Asset removed', 'ok');
                            }}
                            className="rounded bg-rose-500/15 px-2 py-1 text-rose-300 hover:bg-rose-500/30"
                          >
                            Remove
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>

        {/* RIGHT COLUMN (5 cols): AI Operating Modes, Controls & Placement Plan */}
        <div className="xl:col-span-5 space-y-4">
          {/* Operating Mode + Director Controls */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-white uppercase tracking-wider flex items-center gap-1.5">
                <Wand2 size={15} className="text-amber-400" />
                Director Controls & Mode
              </h2>
              <span className="text-[11px] text-slate-400">Free Gemini + Local Ollama/OpenCV</span>
            </div>

            {/* 3 Operating Modes */}
            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  { id: 'full_auto', label: 'FULL AUTO', sub: 'Plan + Auto-Apply' },
                  { id: 'ai_assisted', label: 'AI ASSISTED', sub: 'Review & Approve' },
                  { id: 'manual', label: 'MANUAL', sub: 'Custom Placement' },
                ] as Array<{ id: DirectorMode; label: string; sub: string }>
              ).map((m) => (
                <button
                  key={m.id}
                  onClick={() => setControls((c) => ({ ...c, mode: m.id }))}
                  className={`rounded-lg border p-2 text-left transition ${
                    controls.mode === m.id
                      ? 'border-amber-500 bg-amber-500/15 text-white'
                      : 'border-slate-800 bg-slate-950 text-slate-400 hover:border-slate-700'
                  }`}
                >
                  <div className="text-xs font-bold">{m.label}</div>
                  <div className="text-[10px] opacity-80">{m.sub}</div>
                </button>
              ))}
            </div>

            {/* Pro Control Sliders */}
            <div className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-xs">
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>Effect Intensity</span>
                  <span>{Math.round(controls.effect_intensity * 100)}%</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={controls.effect_intensity}
                  onChange={(e) => setControls((c) => ({ ...c, effect_intensity: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>B-Roll Frequency</span>
                  <span>{Math.round(controls.broll_frequency * 100)}%</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={controls.broll_frequency}
                  onChange={(e) => setControls((c) => ({ ...c, broll_frequency: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>SFX Frequency</span>
                  <span>{Math.round(controls.sfx_frequency * 100)}%</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={controls.sfx_frequency}
                  onChange={(e) => setControls((c) => ({ ...c, sfx_frequency: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>PIP Size</span>
                  <span>{Math.round(controls.pip_size * 100)}%</span>
                </div>
                <input
                  type="range"
                  min={0.14}
                  max={0.5}
                  step={0.02}
                  value={controls.pip_size}
                  onChange={(e) => setControls((c) => ({ ...c, pip_size: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>Animation Speed</span>
                  <span>{controls.animation_speed.toFixed(1)}×</span>
                </div>
                <input
                  type="range"
                  min={0.5}
                  max={2.0}
                  step={0.1}
                  value={controls.animation_speed}
                  onChange={(e) => setControls((c) => ({ ...c, animation_speed: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>Music Duck Level</span>
                  <span>{Math.round(controls.music_volume * 100)}%</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={0.45}
                  step={0.02}
                  value={controls.music_volume}
                  onChange={(e) => setControls((c) => ({ ...c, music_volume: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>Transition Strength</span>
                  <span>{Math.round(controls.transition_intensity * 100)}%</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={controls.transition_intensity}
                  onChange={(e) => setControls((c) => ({ ...c, transition_intensity: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
              <div>
                <div className="flex justify-between text-slate-300">
                  <span>Max Overlays</span>
                  <span>{controls.max_overlay_count}</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={30}
                  step={1}
                  value={controls.max_overlay_count}
                  onChange={(e) => setControls((c) => ({ ...c, max_overlay_count: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </div>
            </div>

            <div className="grid grid-cols-3 gap-2 text-xs">
              <div>
                <label className="block text-[10px] text-slate-400 mb-1">Subtitle Safe Zone</label>
                <select
                  value={controls.subtitle_position}
                  onChange={(e) => setControls((c) => ({ ...c, subtitle_position: e.target.value as any }))}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white"
                >
                  <option value="bottom">Bottom</option>
                  <option value="center">Center</option>
                  <option value="top">Top</option>
                </select>
              </div>
              <div>
                <label className="block text-[10px] text-slate-400 mb-1">Whisper ASR</label>
                <select
                  value={controls.whisper_model}
                  onChange={(e) => setControls((c) => ({ ...c, whisper_model: e.target.value }))}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white"
                >
                  <option value="tiny">tiny (fastest)</option>
                  <option value="base">base</option>
                  <option value="small">small (high acc)</option>
                </select>
              </div>
              <div>
                <label className="block text-[10px] text-slate-400 mb-1">Language</label>
                <select
                  value={controls.transcript_language}
                  onChange={(e) => setControls((c) => ({ ...c, transcript_language: e.target.value as any }))}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white"
                >
                  <option value="auto">Auto</option>
                  <option value="hinglish">Hinglish</option>
                  <option value="en">English</option>
                  <option value="hi">Hindi</option>
                </select>
              </div>
            </div>

            <button
              onClick={handleStartAnalyzeAndPlan}
              disabled={Boolean(activeDirectorJob)}
              className="w-full rounded-xl bg-amber-500 hover:bg-amber-400 disabled:opacity-50 py-3 px-4 text-sm font-bold text-slate-950 flex items-center justify-center gap-2 shadow-lg transition"
            >
              <Sparkles size={16} />
              {activeDirectorJob
                ? `${activeDirectorJob.stage} (${Math.round(activeDirectorJob.progress)}%)`
                : 'Analyze Video & Generate AI Placement Plan'}
            </button>

            {activeDirectorJob && (
              <JobProgressBanner
                job={activeDirectorJob}
                accent="amber"
                onCancel={() => api.cancelJob(activeDirectorJob.id)}
              />
            )}
            {activeRenderJob && (
              <JobProgressBanner
                job={activeRenderJob}
                accent="emerald"
                onCancel={() => api.cancelJob(activeRenderJob.id)}
              />
            )}
          </div>

          {/* Placement Plan + QC Report */}
          {plan && (
            <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold text-white">
                    AI Placement Plan ({plan.placements.length} item{plan.placements.length === 1 ? '' : 's'})
                  </h3>
                  <div className="text-[11px] text-slate-400">
                    Approved: {approvedCount}/{plan.placements.length} • Tone: {plan.video_analysis?.overall_tone || 'n/a'} • Reasoner:{' '}
                    {plan.video_analysis?.ai_reasoner || 'local_cv'}
                  </div>
                </div>
                <div className="flex flex-wrap gap-1.5 text-xs">
                  <button
                    onClick={async () => {
                      const res = await api.directorApproveAll(plan.id, true);
                      setPlan(res.plan);
                    }}
                    className="rounded bg-emerald-500/20 px-2.5 py-1 text-emerald-200 hover:bg-emerald-500/30"
                  >
                    Approve All
                  </button>
                  <button
                    onClick={handleUndoDirector}
                    className="inline-flex items-center gap-1 rounded bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700"
                  >
                    <RotateCcw size={12} /> Global Undo
                  </button>
                </div>
              </div>

              {/* Smart QC Banner */}
              <div
                className={`rounded-lg border p-2.5 text-xs ${
                  plan.qc_report?.passed
                    ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200'
                    : 'border-amber-500/30 bg-amber-500/10 text-amber-200'
                }`}
              >
                <div className="flex items-center justify-between font-semibold">
                  <span className="inline-flex items-center gap-1.5">
                    {plan.qc_report?.passed ? <ShieldCheck size={14} /> : <ShieldAlert size={14} />}
                    {plan.qc_report?.summary || 'Smart QC Ready'}
                  </span>
                  <button
                    onClick={async () => {
                      const r = await api.directorRerunQc(plan.id);
                      setPlan(r.plan);
                    }}
                    className="inline-flex items-center gap-1 rounded bg-slate-950/50 px-2 py-0.5 text-[10px] hover:bg-slate-950"
                  >
                    <RefreshCw size={10} /> Re-Check
                  </button>
                </div>
                {(plan.qc_report?.issues || []).slice(0, 3).map((iss, idx) => (
                  <div key={idx} className="mt-1 text-[11px] opacity-90">
                    • [{iss.code}] {iss.message}
                  </div>
                ))}
              </div>

              {/* Placement Items */}
              <div className="space-y-2 max-h-[340px] overflow-y-auto pr-1">
                {plan.placements.map((p: DirectorPlacement) => (
                  <div
                    key={p.id}
                    className={`rounded-lg border p-2.5 text-xs transition ${
                      p.approved
                        ? 'border-emerald-500/35 bg-slate-950'
                        : 'border-slate-800 bg-slate-950/60 opacity-85'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <input
                            type="checkbox"
                            checked={p.approved}
                            onChange={(e) => handlePatchPlacement(p.id, { approved: e.target.checked })}
                            className="accent-emerald-500"
                          />
                          <span className="font-semibold text-white truncate">{p.asset_name}</span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-amber-300">{p.track_id}</span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">{p.placement_type}</span>
                          <span
                            className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] text-cyan-300"
                            title={`Signals: ${JSON.stringify(p.signal_breakdown)}`}
                          >
                            {Math.round(p.confidence * 100)}% conf
                          </span>
                        </div>
                        <div className="mt-1 text-[11px] text-slate-300">{p.reason}</div>
                      </div>
                      <button
                        onClick={async () => {
                          const r = await api.directorDeletePlacement(plan.id, p.id);
                          setPlan(r.plan);
                        }}
                        className="text-rose-400 hover:text-rose-300 text-[11px]"
                      >
                        Drop
                      </button>
                    </div>

                    {/* Editable Parameters */}
                    <div className="mt-2 grid grid-cols-4 gap-1.5 text-[11px]">
                      <label className="text-slate-400">
                        Start (s)
                        <input
                          type="number"
                          step={0.1}
                          min={0}
                          value={p.start_time}
                          onChange={(e) => handlePatchPlacement(p.id, { start_time: Number(e.target.value) })}
                          className="mt-0.5 w-full rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-white"
                        />
                      </label>
                      <label className="text-slate-400">
                        End (s)
                        <input
                          type="number"
                          step={0.1}
                          min={0.1}
                          value={p.end_time}
                          onChange={(e) => handlePatchPlacement(p.id, { end_time: Number(e.target.value) })}
                          className="mt-0.5 w-full rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-white"
                        />
                      </label>
                      {p.track_type === 'audio' ? (
                        <>
                          <label className="text-slate-400">
                            Volume
                            <input
                              type="number"
                              step={0.05}
                              min={0}
                              max={2}
                              value={p.volume}
                              onChange={(e) => handlePatchPlacement(p.id, { volume: Number(e.target.value) })}
                              className="mt-0.5 w-full rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-white"
                            />
                          </label>
                          <label className="text-slate-400">
                            Fade Out
                            <input
                              type="number"
                              step={0.05}
                              min={0}
                              max={4}
                              value={p.fade_out}
                              onChange={(e) => handlePatchPlacement(p.id, { fade_out: Number(e.target.value) })}
                              className="mt-0.5 w-full rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-white"
                            />
                          </label>
                        </>
                      ) : (
                        <>
                          <label className="text-slate-400">
                            Layout
                            <select
                              value={p.pip_layout}
                              onChange={(e) => handlePatchPlacement(p.id, { pip_layout: e.target.value })}
                              className="mt-0.5 w-full rounded border border-slate-800 bg-slate-900 px-1 py-0.5 text-white"
                            >
                              <option value="pip">PIP</option>
                              <option value="card">Card</option>
                              <option value="corner">Corner</option>
                              <option value="before_after">Before/After</option>
                              <option value="split_screen">Split Screen</option>
                              <option value="fullscreen">Fullscreen</option>
                            </select>
                          </label>
                          <label className="text-slate-400">
                            Scale
                            <input
                              type="number"
                              step={0.05}
                              min={0.1}
                              max={1.5}
                              value={p.scale}
                              onChange={(e) => handlePatchPlacement(p.id, { scale: Number(e.target.value) })}
                              className="mt-0.5 w-full rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-white"
                            />
                          </label>
                        </>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              {/* Apply + Preview Render */}
              <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-800">
                <button
                  onClick={() => handleApplyPlan(false)}
                  disabled={approvedCount === 0}
                  className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 disabled:opacity-40 py-2.5 px-3 text-xs font-bold text-slate-950"
                >
                  <CheckCircle2 size={15} /> Apply to Multi-Track Timeline ({approvedCount})
                </button>
                <button
                  onClick={() => handleApplyPlan(true)}
                  disabled={approvedCount === 0 || Boolean(activeRenderJob)}
                  className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-amber-500/40 bg-amber-500/15 hover:bg-amber-500/25 disabled:opacity-40 py-2.5 px-3 text-xs font-bold text-amber-200"
                >
                  <Play size={14} /> Apply & Render Preview
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
