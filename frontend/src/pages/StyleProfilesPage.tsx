import React, { useEffect, useMemo, useState } from 'react';
import {
  Check,
  Edit3,
  FolderPlus,
  GitCompare,
  Link2,
  Scissors,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
} from 'lucide-react';
import { JobRecord, StyleProfile, VideoRecord } from '../types';
import { api, formatDuration, formatEta } from '../api/client';
import { JobProgressBanner } from '../components/JobProgressBanner';
import { StudioProcessModal } from '../components/StudioProcessModal';

interface StyleProfilesPageProps {
  videos: VideoRecord[];
  onRefresh: () => Promise<void> | void;
  onApplyToAiStudio: (styleId: string) => void;
  onApplyToShorts: (styleId: string) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const StyleProfilesPage: React.FC<StyleProfilesPageProps> = ({
  videos,
  onRefresh,
  onApplyToAiStudio,
  onApplyToShorts,
  onNotify,
}) => {
  const [styles, setStyles] = useState<StyleProfile[]>([]);
  const [selectedRefs, setSelectedRefs] = useState<string[]>([]);
  const [refUrlsText, setRefUrlsText] = useState('');
  const [rightsConfirmed, setRightsConfirmed] = useState(false);
  const [localPath, setLocalPath] = useState('');
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [importingRef, setImportingRef] = useState(false);

  const [styleName, setStyleName] = useState('');
  const [preferGemini, setPreferGemini] = useState(true);
  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);
  const [showProcessModal, setShowProcessModal] = useState(false);
  const [editingStyle, setEditingStyle] = useState<StyleProfile | null>(null);
  const [compareIds, setCompareIds] = useState<string[]>([]);

  const loadStyles = async () => {
    const res = await api.listStyles();
    setStyles(res.styles);
  };

  useEffect(() => {
    loadStyles();
  }, []);

  const parsedUrls = useMemo(
    () =>
      refUrlsText
        .split(/[\n,]+/)
        .map((s) => s.trim())
        .filter((s) => s.length > 0)
        .slice(0, 5),
    [refUrlsText]
  );

  const refVideos = videos.filter((v) => v.category === 'reference');
  const poolVideos = refVideos.length > 0 ? refVideos : videos;

  const totalRefsSelected = selectedRefs.length + parsedUrls.length;
  const estAnalyzeSeconds = Math.max(
    12,
    selectedRefs.length * 14 + parsedUrls.length * 24 + (preferGemini ? 5 : 2)
  );

  const toggleRef = (id: string) => {
    setSelectedRefs((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : prev.length < 5 ? [...prev, id] : prev
    );
  };

  const handleUploadReference = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setImportingRef(true);
    try {
      const addedIds: string[] = [];
      for (let i = 0; i < Math.min(files.length, 3); i++) {
        const f = files[i];
        setUploadPct(0);
        const rec = await api.importUpload(f, 'reference', undefined, (pct) => setUploadPct(pct));
        if (rec?.id) addedIds.push(rec.id);
      }
      await onRefresh();
      setSelectedRefs((prev) => Array.from(new Set([...prev, ...addedIds])).slice(0, 5));
      onNotify(`Uploaded ${addedIds.length} creator reference video(s).`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setUploadPct(null);
      setImportingRef(false);
    }
  };

  const handleImportRefPath = async () => {
    const p = localPath.trim();
    if (!p) return;
    setImportingRef(true);
    try {
      const rec = await api.importPath(p, 'reference', undefined, false);
      setLocalPath('');
      await onRefresh();
      if (rec?.id) {
        setSelectedRefs((prev) => Array.from(new Set([...prev, rec.id])).slice(0, 5));
      }
      onNotify(`Linked reference video: ${rec.title}`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setImportingRef(false);
    }
  };

  const handleAnalyze = async () => {
    if (selectedRefs.length === 0 && parsedUrls.length === 0) {
      return onNotify('Select 1–5 local reference videos OR paste 1–5 creator video URLs.', 'err');
    }
    if (parsedUrls.length > 0 && !rightsConfirmed) {
      return onNotify('Confirm rights/permission to analyze reference URLs.', 'err');
    }
    const name = styleName.trim() || `Creator Style ${styles.length + 1}`;
    try {
      const job = await api.analyzeStyle({
        name,
        reference_video_ids: selectedRefs,
        reference_urls: parsedUrls,
        rights_confirmed: rightsConfirmed,
        prefer_gemini: preferGemini,
      });
      setActiveJob(job);
      setShowProcessModal(true);
      let failCount = 0;
      const timer = setInterval(async () => {
        try {
          const j = await api.getJob(job.id);
          failCount = 0;
          setActiveJob(j);
          if (j.status === 'completed') {
            clearInterval(timer);
            setStyleName('');
            await loadStyles();
            await onRefresh();
            onNotify(`Creator style '${name}' cloned & ready for 16:9 Long Videos and 9:16 Shorts!`);
          } else if (j.status === 'failed' || j.status === 'cancelled') {
            clearInterval(timer);
            onNotify(j.error_text || 'Style analysis failed.', 'err');
          }
        } catch {
          failCount += 1;
          if (failCount >= 5) clearInterval(timer);
        }
      }, 350);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleSaveEdit = async () => {
    if (!editingStyle) return;
    await api.updateStyle(editingStyle.id, {
      name: editingStyle.name,
      description: editingStyle.description,
      ai_profile: editingStyle.ai_profile,
    });
    setEditingStyle(null);
    await loadStyles();
    onNotify('Updated style profile.');
  };

  const isRunning = Boolean(activeJob && (activeJob.status === 'queued' || activeJob.status === 'running'));
  const compared = styles.filter((s) => compareIds.includes(s.id)).slice(0, 2);

  return (
    <div className="space-y-6">
      <div className="studio-card rounded-2xl p-6 space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-amber-400/30 bg-amber-500/15 px-3 py-0.5 text-[10px] font-bold uppercase tracking-widest text-amber-200">
              <Sparkles className="h-3 w-3" /> Visual &amp; Pacing DNA Extractor
            </div>
            <h1 className="mt-2 text-2xl font-extrabold tracking-tight text-white">Creator Style Cloner (16:9 &amp; 9:16)</h1>
            <p className="mt-1 text-xs leading-relaxed text-slate-400">
              Supply 2–3 creator videos or paste creator YouTube / Shorts links to extract editing rhythm, cut frequency, color mood &amp; LUTs, zoom patterns, and caption design. Apply any cloned style to edit both 16:9 long videos and 9:16 Shorts.
            </p>
          </div>
          {totalRefsSelected > 0 && (
            <div className="rounded-xl border border-amber-400/30 bg-amber-500/15 px-3.5 py-2 text-xs text-amber-200 tabular-nums">
              Est. analysis time: <strong>~{formatEta(estAnalyzeSeconds)}</strong> ({totalRefsSelected} source{totalRefsSelected > 1 ? 's' : ''})
            </div>
          )}
        </div>

        {/* Direct URL links or local upload/path */}
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="studio-well rounded-2xl p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 font-bold text-slate-100">
                <Link2 className="h-4 w-4 text-amber-400" /> Paste 1–5 Creator Video or Shorts Links
              </span>
              <span className="font-mono text-[11px] text-slate-500">{parsedUrls.length}/5 URLs</span>
            </div>
            <textarea
              rows={3}
              value={refUrlsText}
              onChange={(e) => setRefUrlsText(e.target.value)}
              placeholder={"https://www.youtube.com/watch?v=...\nhttps://www.youtube.com/shorts/Q1_NmYn-7co"}
              className="studio-input w-full rounded-xl px-3.5 py-2.5 text-xs placeholder-slate-500"
            />
            <label className="flex items-center gap-2 text-[11px] text-slate-300">
              <input
                type="checkbox"
                checked={rightsConfirmed}
                onChange={(e) => setRightsConfirmed(e.target.checked)}
              />
              I confirm permission to download &amp; analyze editing rhythm from these links (non-destructive inspiration only).
            </label>
          </div>

          <div className="studio-well rounded-2xl p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 font-bold text-slate-100">
                <Upload className="h-4 w-4 text-indigo-400" /> Upload or Link Local Reference Videos
              </span>
              <label className="cursor-pointer rounded-xl border border-indigo-400/35 bg-indigo-500/20 px-3 py-1.5 text-[11px] font-semibold text-indigo-200 transition hover:bg-indigo-500/30">
                Upload Files (Max 3)
                <input
                  type="file"
                  accept="video/*"
                  multiple
                  disabled={importingRef}
                  className="hidden"
                  onChange={(e) => handleUploadReference(e.target.files)}
                />
              </label>
            </div>
            {uploadPct !== null && (
              <div className="space-y-1">
                <div className="flex justify-between text-[11px] text-indigo-300">
                  <span>Uploading creator reference video...</span>
                  <span className="font-mono">{uploadPct}%</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-slate-900">
                  <div className="h-full rounded-full bg-indigo-500 transition-all" style={{ width: `${uploadPct}%` }} />
                </div>
              </div>
            )}
            <div className="flex gap-2 pt-1">
              <input
                value={localPath}
                onChange={(e) => setLocalPath(e.target.value)}
                placeholder={'Paste Windows path e.g. "D:\\Refs\\creator_edit.mp4"'}
                className="studio-input flex-1 rounded-xl px-3.5 py-2 text-xs placeholder-slate-500"
              />
              <button
                onClick={handleImportRefPath}
                disabled={importingRef || !localPath.trim()}
                className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 font-semibold text-slate-200 transition hover:bg-white/10 disabled:opacity-50"
              >
                <FolderPlus className="h-3.5 w-3.5 text-amber-300" /> Add
              </button>
            </div>
            <div className="text-[11px] text-slate-500">
              Supports both 16:9 widescreen videos and 9:16 vertical Shorts as style references.
            </div>
          </div>
        </div>

        {/* Local Reference Pool */}
        <div>
          <div className="mb-2.5 flex items-center justify-between text-xs text-slate-400">
            <span>Local Reference Pool ({refVideos.length > 0 ? `${refVideos.length} reference videos` : 'all library videos'}): select 1–5</span>
            <span className="font-semibold text-amber-300">{selectedRefs.length} local selected</span>
          </div>
          <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {poolVideos.map((v) => {
              const active = selectedRefs.includes(v.id);
              const aspectBadge = v.height > v.width ? '9:16' : '16:9';
              return (
                <button
                  key={v.id}
                  onClick={() => toggleRef(v.id)}
                  className={`flex items-center gap-3 rounded-xl border p-3 text-left text-xs transition ${
                    active
                      ? 'border-amber-400/60 bg-amber-500/15 shadow-[0_0_20px_rgba(245,158,11,0.12)]'
                      : 'border-white/[0.08] bg-white/[0.02] hover:border-white/20 hover:bg-white/[0.04]'
                  }`}
                >
                  <div className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-md border ${active ? 'border-amber-400 bg-amber-500/30' : 'border-white/20 bg-slate-950'}`}>
                    {active && <Check className="h-3.5 w-3.5 text-amber-300" />}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-bold text-slate-100">{v.title}</div>
                    <div className="mt-0.5 text-[11px] text-slate-400 tabular-nums">
                      {aspectBadge} • {formatDuration(v.duration)} • {v.width}×{v.height}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 pt-1">
          <input
            value={styleName}
            onChange={(e) => setStyleName(e.target.value)}
            placeholder="Name cloned creator style (e.g. Fast Creator / Warikoo Warm)..."
            className="studio-input min-w-[260px] flex-1 rounded-xl px-3.5 py-2.5 text-xs placeholder-slate-500"
          />
          <label className="flex items-center gap-2 text-xs text-slate-300">
            <input type="checkbox" checked={preferGemini} onChange={(e) => setPreferGemini(e.target.checked)} />
            Use Gemini (Free Tier) + Local Fallback
          </label>
          <button
            onClick={handleAnalyze}
            disabled={isRunning || totalRefsSelected === 0}
            className="rounded-xl bg-gradient-to-r from-amber-500 via-orange-500 to-rose-500 px-5 py-2.5 text-xs font-bold text-white shadow-lg transition hover:brightness-110 disabled:opacity-50"
          >
            {isRunning
              ? `Cloning (${Math.round(activeJob?.progress || 0)}%)...`
              : `Clone Style (${totalRefsSelected} Source${totalRefsSelected === 1 ? '' : 's'})`}
          </button>
        </div>

        {activeJob && (
          <JobProgressBanner
            job={activeJob}
            fallbackEtaSec={estAnalyzeSeconds}
            accent="amber"
            onCancel={async () => {
              await api.cancelJob(activeJob.id);
              onNotify('Cancelled style analysis.');
            }}
          />
        )}
      </div>

      {/* Compare Panel */}
      {compared.length === 2 && (
        <div className="studio-card rounded-2xl border-indigo-400/35 p-5">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-bold text-indigo-300">
              <GitCompare className="h-4 w-4" /> Style Comparison
            </h2>
            <button onClick={() => setCompareIds([])} className="text-xs font-medium text-slate-400 hover:text-white">
              Clear Compare
            </button>
          </div>
          <div className="mt-3.5 grid gap-4 md:grid-cols-2 text-xs">
            {compared.map((s) => (
              <div key={s.id} className="studio-well rounded-xl p-4 space-y-1.5">
                <div className="font-bold text-white">{s.name}</div>
                <div className="text-slate-300">Cuts/min: {s.metrics.avg_cuts_per_minute} | Avg shot: {s.metrics.avg_shot_duration_sec}s</div>
                <div className="text-slate-300">Contrast: {s.metrics.avg_contrast} | Saturation: {s.metrics.avg_saturation}</div>
                <div className="text-slate-300">Color mood: {s.ai_profile.color_mood} | Zoom: {s.ai_profile.zoom_pattern}</div>
                <div className="text-slate-300">Subtitles: {s.ai_profile.subtitle_style} ({s.ai_profile.caption_animation})</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Saved Style Profiles */}
      <div className="grid gap-4 md:grid-cols-2">
        {styles.map((s) => (
          <div key={s.id} className="studio-card flex flex-col justify-between rounded-2xl p-5 text-xs">
            <div>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-base font-bold tracking-tight text-white">{s.name}</h3>
                  <p className="mt-1 text-slate-400 leading-relaxed">{s.description}</p>
                </div>
                <span className="shrink-0 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-2.5 py-0.5 text-[10px] font-bold uppercase text-indigo-200">
                  {s.metrics.ai_engine_used || 'cv'}
                </span>
              </div>

              <div className="studio-well mt-4 grid grid-cols-3 gap-2.5 rounded-xl p-3 text-[11px]">
                <div><span className="text-slate-500">Cuts/Min:</span> <strong className="text-slate-200">{s.metrics.avg_cuts_per_minute}</strong></div>
                <div><span className="text-slate-500">Avg Shot:</span> <strong className="text-slate-200">{s.metrics.avg_shot_duration_sec}s</strong></div>
                <div><span className="text-slate-500">Source:</span> <strong className="text-slate-200">{s.metrics.primary_aspect}</strong></div>
                <div><span className="text-slate-500">Grading:</span> <strong className="text-amber-200">{s.ai_profile.color_mood}</strong></div>
                <div><span className="text-slate-500">Zoom:</span> <strong className="text-slate-200">{s.ai_profile.zoom_pattern}</strong></div>
                <div><span className="text-slate-500">Captions:</span> <strong className="text-indigo-200">{s.ai_profile.subtitle_style}</strong></div>
              </div>
            </div>

            <div className="mt-4 flex flex-wrap gap-2 border-t border-white/[0.06] pt-3.5">
              <button
                onClick={() => onApplyToAiStudio(s.id)}
                className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 px-3.5 py-2 font-semibold text-white shadow transition hover:brightness-110"
              >
                <Wand2 className="h-3.5 w-3.5" /> Edit Long Video (16:9)
              </button>
              <button
                onClick={() => onApplyToShorts(s.id)}
                className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-pink-600 to-rose-600 px-3.5 py-2 font-semibold text-white shadow transition hover:brightness-110"
              >
                <Scissors className="h-3.5 w-3.5" /> Make Shorts (9:16)
              </button>
              <button
                onClick={() => setEditingStyle(JSON.parse(JSON.stringify(s)))}
                className="flex items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-slate-200 transition hover:bg-white/10"
              >
                <Edit3 className="h-3.5 w-3.5" /> Edit
              </button>
              <button
                onClick={() => setCompareIds((prev) => (prev.includes(s.id) ? prev.filter((x) => x !== s.id) : [...prev.slice(-1), s.id]))}
                className={`flex items-center gap-1 rounded-xl border px-3 py-2 transition ${
                  compareIds.includes(s.id)
                    ? 'border-indigo-400/50 bg-indigo-500/20 text-indigo-200'
                    : 'border-white/10 bg-white/5 text-slate-200 hover:bg-white/10'
                }`}
              >
                <GitCompare className="h-3.5 w-3.5" /> Compare
              </button>
              <button
                onClick={async () => {
                  await api.deleteStyle(s.id);
                  await loadStyles();
                }}
                className="ml-auto rounded-xl border border-rose-500/25 bg-rose-500/10 p-2 text-rose-300 transition hover:bg-rose-500/25"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        ))}
      </div>

      {editingStyle && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-md">
          <div className="studio-card w-full max-w-lg space-y-4 rounded-2xl p-6 text-xs shadow-2xl">
            <h3 className="text-base font-bold text-white">Edit Style Profile</h3>
            <label className="block space-y-1">
              <span className="text-slate-400">Name</span>
              <input
                value={editingStyle.name}
                onChange={(e) => setEditingStyle({ ...editingStyle, name: e.target.value })}
                className="studio-input w-full rounded-xl px-3 py-2 text-slate-100"
              />
            </label>
            <label className="block space-y-1">
              <span className="text-slate-400">Editing Rhythm Summary</span>
              <textarea
                rows={3}
                value={editingStyle.description}
                onChange={(e) => setEditingStyle({ ...editingStyle, description: e.target.value })}
                className="studio-input w-full rounded-xl px-3 py-2 text-slate-100"
              />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="space-y-1">
                <span className="text-slate-400">Color Mood</span>
                <select
                  value={editingStyle.ai_profile.color_mood || 'vibrant_creator'}
                  onChange={(e) =>
                    setEditingStyle({ ...editingStyle, ai_profile: { ...editingStyle.ai_profile, color_mood: e.target.value } })
                  }
                  className="studio-input w-full rounded-xl px-2.5 py-2 text-slate-100"
                >
                  <option value="none">Natural</option>
                  <option value="cinematic_warm">Cinematic Warm</option>
                  <option value="teal_orange">Teal &amp; Orange</option>
                  <option value="vibrant_creator">Vibrant Creator</option>
                  <option value="bw_dramatic">B&amp;W Dramatic</option>
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-slate-400">Zoom Pattern</span>
                <select
                  value={editingStyle.ai_profile.zoom_pattern || 'subtle'}
                  onChange={(e) =>
                    setEditingStyle({ ...editingStyle, ai_profile: { ...editingStyle.ai_profile, zoom_pattern: e.target.value } })
                  }
                  className="studio-input w-full rounded-xl px-2.5 py-2 text-slate-100"
                >
                  <option value="none">None</option>
                  <option value="subtle">Subtle</option>
                  <option value="punch_in">Punch In</option>
                  <option value="slow_push">Slow Push</option>
                </select>
              </label>
            </div>
            <div className="flex justify-end gap-2.5 pt-2">
              <button onClick={() => setEditingStyle(null)} className="rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-slate-200 hover:bg-white/10">
                Cancel
              </button>
              <button onClick={handleSaveEdit} className="rounded-xl bg-indigo-600 px-4 py-2 font-semibold text-white hover:bg-indigo-500">
                Save Changes
              </button>
            </div>
          </div>
        </div>
      )}

      <StudioProcessModal
        open={showProcessModal}
        title="Cloning Creator Editing Style DNA"
        subtitle="Measuring pacing, scene transitions, color LUT/contrast & caption style"
        job={activeJob}
        sourceVideo={
          videos.find((v) => v.id === (activeJob?.result?.reference_video_ids?.[0] || selectedRefs[0])) || null
        }
        aspectRatio={
          activeJob?.result?.metrics?.primary_aspect === '9:16'
            ? '9:16'
            : activeJob?.result?.metrics?.primary_aspect === '1:1'
              ? '1:1'
              : '16:9'
        }
        fallbackEtaSec={estAnalyzeSeconds}
        accent="amber"
        stages={[
          'Import Reference Media / Links',
          'PySceneDetect Cut Rhythm',
          'OpenCV Contrast, Saturation & Motion',
          'Compile JSON Style DNA',
        ]}
        specs={[
          { label: 'Target Profile', value: styleName || activeJob?.title || 'Creator Style', highlight: true },
          { label: 'Input Sources', value: `${totalRefsSelected || activeJob?.result?.metrics?.reference_count || 1} reference(s)` },
          { label: 'AI Engine', value: preferGemini ? 'Gemini Free + Local CV' : 'OpenCV Deterministic' },
          ...(activeJob?.status === 'completed' && activeJob.result?.ai_profile
            ? [
                { label: 'Color Mood', value: String(activeJob.result.ai_profile.color_mood || 'vibrant_creator'), highlight: true },
                { label: 'Cuts / Min', value: String(activeJob.result.metrics?.avg_cuts_per_minute ?? '--') },
                { label: 'Subtitle DNA', value: String(activeJob.result.ai_profile.subtitle_style || 'highlight') },
              ]
            : []),
        ]}
        onCancel={activeJob ? () => api.cancelJob(activeJob.id) : undefined}
        primaryDoneLabel="Make Shorts (9:16) in This Style"
        onPrimaryDone={(j) => {
          setShowProcessModal(false);
          if (j.result?.id) onApplyToShorts(j.result.id);
        }}
        onClose={() => setShowProcessModal(false)}
      />
    </div>
  );
};
