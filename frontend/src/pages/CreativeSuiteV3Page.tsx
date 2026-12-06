import React, { useEffect, useMemo, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  BarChart3,
  Camera,
  CheckCircle2,
  Clapperboard,
  Cpu,
  Download,
  GitBranch,
  Globe,
  Layers,
  Mic,
  Palette,
  Play,
  Plus,
  RefreshCw,
  Scissors,
  ShieldCheck,
  Sparkles,
  UserCheck,
  Wand2,
} from 'lucide-react';
import { api, apiUrl, formatBytes, formatDuration } from '../api/client';
import { JobProgressBanner } from '../components/JobProgressBanner';
import { JobRecord, PageId, ProjectRecord, VideoRecord } from '../types';

type V3Tab =
  | 'director'
  | 'storyboard'
  | 'multicam'
  | 'speech'
  | 'voice'
  | 'graphics'
  | 'portrait_match'
  | 'multilingual'
  | 'versions_brands'
  | 'export_batch_qc';

interface CreativeSuiteV3Props {
  videos: VideoRecord[];
  projects: ProjectRecord[];
  activeProjectId: string | null;
  jobs: JobRecord[];
  onSelectProject: (projectId: string) => void;
  onRefreshProjects: () => Promise<void>;
  onOpenPage: (page: PageId) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const DEFAULT_PROFILE = {
  target_audience: 'YouTube & Reels Viewers',
  content_category: 'Educational / Explainer',
  pacing: 'balanced',
  tone: 'Engaging & Clear',
  color_intent: 'vibrant_creator',
  caption_style: 'fintalks_glow',
  enable_broll: true,
  enable_sfx: true,
  enable_zoom_effects: true,
  enable_graphics: true,
  enable_voice_polish: true,
  enable_face_tracking: false,
  background_blur: 0.0,
  music_volume: 0.16,
  style_profile_id: null as string | null,
  brand_kit_id: null as string | null,
};

export const CreativeSuiteV3Page: React.FC<CreativeSuiteV3Props> = ({
  videos,
  projects,
  activeProjectId,
  jobs,
  onSelectProject,
  onRefreshProjects,
  onOpenPage,
  onNotify,
}) => {
  const [tab, setTab] = useState<V3Tab>('director');
  const [selectedProjectId, setSelectedProjectId] = useState<string>(activeProjectId || projects[0]?.id || '');
  const activeProject = useMemo(
    () => projects.find((p) => p.id === selectedProjectId) || projects[0] || null,
    [projects, selectedProjectId]
  );
  const [selectedVideoId, setSelectedVideoId] = useState<string>(
    activeProject?.source_video_id || videos.find((v) => !v.missing)?.id || ''
  );

  // Module 1: Creative Director
  const [prompt, setPrompt] = useState(
    'Make this a professional cinematic YouTube video using my reference style. Add relevant B-roll, dynamic captions, sound design, zoom effects, animated graphics and clean vocal polish.'
  );
  const [profile, setProfile] = useState(DEFAULT_PROFILE);
  const [autoApplyDir, setAutoApplyDir] = useState(false);
  const [cdData, setCdData] = useState<any>(null);
  const [cdJobId, setCdJobId] = useState<string | null>(null);

  // Module 2: Storyboard
  const [storyboard, setStoryboard] = useState<any>(null);
  const [sbBusy, setSbBusy] = useState(false);

  // Module 3: Multi-Cam
  const [camVideoIds, setCamVideoIds] = useState<string[]>([]);
  const [minSwitchSec, setMinSwitchSec] = useState(4.5);
  const [multicamData, setMulticamData] = useState<any>(null);
  const [manualOffsets, setManualOffsets] = useState<Record<string, number>>({});

  // Module 4: Speech & Silence
  const [minPauseSec, setMinPauseSec] = useState(0.75);
  const [cutSens, setCutSens] = useState(0.55);
  const [removeFillers, setRemoveFillers] = useState(true);
  const [removeReps, setRemoveReps] = useState(true);
  const [speechAnalysis, setSpeechAnalysis] = useState<any>(null);
  const [approvedCutIds, setApprovedCutIds] = useState<string[]>([]);

  // Module 6: Voice Studio
  const [voicePresets, setVoicePresets] = useState<Record<string, any>>({});
  const [voiceFx, setVoiceFx] = useState<any>({
    enabled: true,
    preset: 'studio_podcast',
    noise_reduction: 0.65,
    echo_reduction: 0.4,
    highpass_hz: 85,
    eq_warmth_db: 2.2,
    eq_presence_db: 2.6,
    de_ess_strength: 0.45,
    compression_ratio: 3.2,
    limiter_db: -1.2,
    breath_gate: 0.25,
    loudness_lufs: -14.0,
  });
  const [abPreview, setAbPreview] = useState<any>(null);
  const [voStartSec, setVoStartSec] = useState(0);

  // Module 7: Explainer Graphics
  const [gfxSuggestions, setGfxSuggestions] = useState<any[]>([]);
  const [gfxForm, setGfxForm] = useState({
    template: 'bar_chart',
    title: 'Growth Comparison',
    subtitle: 'Verified Data',
    accent_color: '#F59E0B',
    start_time: 2.0,
    duration: 4.0,
    itemsJson: '[{"label":"2024","value":40,"sublabel":""},{"label":"2026","value":85,"sublabel":""}]',
  });
  const [gfxPreviewUrl, setGfxPreviewUrl] = useState<string>('');

  // Module 5 & 8: Portrait & Shot Matching
  const [bgBlur, setBgBlur] = useState(0.0);
  const [faceTrackEnabled, setFaceTrackEnabled] = useState(true);
  const [trackedLabel, setTrackedLabel] = useState('');
  const [trajInfo, setTrajInfo] = useState<any>(null);
  const [shotRefVideoId, setShotRefVideoId] = useState<string>(videos.find((v) => v.category === 'reference')?.id || videos[0]?.id || '');
  const [shotStrength, setShotStrength] = useState(0.65);
  const [protectSkin, setProtectSkin] = useState(true);
  const [shotResult, setShotResult] = useState<any>(null);

  // Module 9: Multilingual Captions
  const [transLang, setTransLang] = useState<'en' | 'hi' | 'hinglish' | 'es' | 'fr'>('en');
  const [transSegments, setTransSegments] = useState<any[]>([]);
  const [dubLangLabel, setDubLangLabel] = useState('Hindi Dub');
  const [voiceOwnerConsent, setVoiceOwnerConsent] = useState(false);

  // Module 11 & 14: Versions & Brand Kits
  const [versions, setVersions] = useState<any[]>([]);
  const [snapLabel, setSnapLabel] = useState('Checkpoint');
  const [compareA, setCompareA] = useState('');
  const [compareB, setCompareB] = useState('');
  const [diffResult, setDiffResult] = useState<any>(null);
  const [brandKits, setBrandKits] = useState<any[]>([]);
  const [newKit, setNewKit] = useState({
    name: 'My Creator Brand',
    channel_handle: '@CreatorStudio',
    primary_color: '#6366F1',
    secondary_color: '#F59E0B',
    subtitle_template: 'fintalks_glow',
    cta_text: 'Subscribe for weekly episodes!',
    watermark_enabled: true,
    is_default: true,
  });

  // Module 10, 12, 13, 15, 16: Proxies, Adaptation, Final QC, Batch, Creative Review
  const [adaptPlatforms, setAdaptPlatforms] = useState<string[]>(['youtube_landscape_16_9', 'youtube_shorts_9_16', 'instagram_feed_4_5']);
  const [adaptResult, setAdaptResult] = useState<any>(null);
  const [proxyRes, setProxyRes] = useState<'360p' | '480p' | '720p'>('480p');
  const [proxyOverview, setProxyOverview] = useState<{ proxies: any[]; resources: any }>({ proxies: [], resources: {} });
  const [batches, setBatches] = useState<any[]>([]);
  const [batchAction, setBatchAction] = useState<'render' | 'auto_edit' | 'shorts' | 'subtitles' | 'thumbnail_seo'>('render');
  const [reviewReport, setReviewReport] = useState<any>(null);
  const [approvedFixIds, setApprovedFixIds] = useState<string[]>([]);

  useEffect(() => {
    if (activeProjectId && activeProjectId !== selectedProjectId) setSelectedProjectId(activeProjectId);
  }, [activeProjectId]);

  useEffect(() => {
    if (activeProject?.source_video_id && !selectedVideoId) setSelectedVideoId(activeProject.source_video_id);
  }, [activeProject]);

  const loadWorkspaceData = async (pid: string) => {
    try {
      const [bkRes, vpRes, pxRes, btRes] = await Promise.all([
        api.studioListBrandKits().catch(() => ({ brand_kits: [] })),
        api.studioVoicePresets().catch(() => ({ presets: {} })),
        api.studioListProxies().catch(() => ({ proxies: [], resources: {} })),
        api.studioListBatches().catch(() => ({ batches: [] })),
      ]);
      setBrandKits(bkRes.brand_kits || []);
      setVoicePresets(vpRes.presets || {});
      setProxyOverview(pxRes);
      setBatches(btRes.batches || []);
      if (pid) {
        const [cdRes, verRes] = await Promise.all([
          api.studioGetCreativeDirector(pid).catch(() => ({ creative_direction: null })),
          api.studioListSnapshots(pid).catch(() => ({ versions: [] })),
        ]);
        if (cdRes.creative_direction) {
          setCdData(cdRes.creative_direction);
          if (cdRes.creative_direction.profile && Object.keys(cdRes.creative_direction.profile).length) {
            setProfile({ ...DEFAULT_PROFILE, ...cdRes.creative_direction.profile });
          }
          if (cdRes.creative_direction.storyboard) setStoryboard(cdRes.creative_direction.storyboard);
          if (cdRes.creative_direction.multicam) setMulticamData(cdRes.creative_direction.multicam);
          if (cdRes.creative_direction.review) setReviewReport(cdRes.creative_direction.review);
        }
        setVersions(verRes.versions || []);
      }
    } catch {
      // keep responsive
    }
  };

  useEffect(() => {
    loadWorkspaceData(selectedProjectId);
  }, [selectedProjectId]);

  const activeCdJob = useMemo(() => jobs.find((j) => j.id === cdJobId) || null, [jobs, cdJobId]);
  useEffect(() => {
    if (activeCdJob?.status === 'completed') {
      loadWorkspaceData(selectedProjectId);
      onRefreshProjects();
      onNotify('AI Creative Director finished blueprint & review!', 'ok');
      setCdJobId(null);
    } else if (activeCdJob?.status === 'failed') {
      onNotify(activeCdJob.error_text || 'Creative Director job failed', 'err');
      setCdJobId(null);
    }
  }, [activeCdJob?.status]);

  const ensureProject = async (): Promise<string | null> => {
    if (selectedProjectId) return selectedProjectId;
    if (!selectedVideoId) {
      onNotify('Select a Source Video first.', 'err');
      return null;
    }
    const v = videos.find((x) => x.id === selectedVideoId);
    const created = await api.createProject({ name: `${v?.title || 'V3 Studio'} Edit`, mode: 'ai_assisted', source_video_id: selectedVideoId });
    await onRefreshProjects();
    setSelectedProjectId(created.id);
    onSelectProject(created.id);
    return created.id;
  };

  const TABS: Array<{ id: V3Tab; label: string; icon: React.ComponentType<{ size?: number }> }> = [
    { id: 'director', label: '1. Creative Director', icon: Wand2 },
    { id: 'storyboard', label: '2. Storyboard', icon: Clapperboard },
    { id: 'multicam', label: '3. Multi-Cam Sync', icon: Camera },
    { id: 'speech', label: '4. Speech & Silence', icon: Scissors },
    { id: 'voice', label: '5. Voice Studio', icon: Mic },
    { id: 'graphics', label: '6. Explainer GFX', icon: BarChart3 },
    { id: 'portrait_match', label: '7. Portrait & Shot Match', icon: UserCheck },
    { id: 'multilingual', label: '8. Multilingual', icon: Globe },
    { id: 'versions_brands', label: '9. Versions & Brand Kits', icon: GitBranch },
    { id: 'export_batch_qc', label: '10. Adapt, Batch, QC & Review', icon: ShieldCheck },
  ];

  return (
    <div className="space-y-5">
      {/* Studio V3 Header */}
      <div className="rounded-2xl border border-indigo-500/30 bg-gradient-to-br from-slate-900 via-slate-900 to-indigo-950/35 p-5 shadow-xl">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full bg-indigo-500/20 px-3 py-1 text-[11px] font-bold text-indigo-300 border border-indigo-500/30">
              <Sparkles size={13} /> CREATOR STUDIO V3 — PRODUCTION & FINISHING SUITE
            </div>
            <h1 className="mt-2 text-2xl font-bold text-white tracking-tight">Unified Creative Direction, Story, Voice, Multi-Cam & QC</h1>
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => onOpenPage('ai_studio')}
              className="rounded-lg border border-amber-500/35 bg-amber-500/15 px-3 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-500/25"
            >
              Custom Asset Director
            </button>
            <button
              onClick={() => onOpenPage('editor')}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-700"
            >
              <Layers size={14} className="inline mr-1" /> Open Timeline Editor
            </button>
          </div>
        </div>

        {/* Project & Source Video Picker */}
        <div className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
          <div>
            <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-400 mb-1">Active Project</label>
            <div className="flex gap-2">
              <select
                value={selectedProjectId}
                onChange={(e) => {
                  setSelectedProjectId(e.target.value);
                  onSelectProject(e.target.value);
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
              >
                <option value="">-- Select or click New --</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.id.slice(0, 10)})
                  </option>
                ))}
              </select>
              <button
                onClick={async () => {
                  const vid = videos.find((x) => x.id === selectedVideoId);
                  if (!vid) return onNotify('Choose a source video first', 'err');
                  const c = await api.createProject({ name: `${vid.title} Pro Edit`, mode: 'ai_assisted', source_video_id: vid.id });
                  await onRefreshProjects();
                  setSelectedProjectId(c.id);
                  onSelectProject(c.id);
                  onNotify(`Project '${c.name}' created`, 'ok');
                }}
                className="rounded-lg bg-indigo-600 px-3 py-2 font-semibold text-white whitespace-nowrap hover:bg-indigo-500"
              >
                <Plus size={14} className="inline mr-1" /> New
              </button>
            </div>
          </div>
          <div>
            <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-400 mb-1">Source Video</label>
            <select
              value={selectedVideoId}
              onChange={(e) => setSelectedVideoId(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
            >
              <option value="">-- Choose video --</option>
              {videos.filter((v) => !v.missing).map((v) => (
                <option key={v.id} value={v.id}>
                  {v.title} ({formatDuration(v.duration)} • {v.width}×{v.height})
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Navigation Strip */}
        <div className="mt-4 flex flex-wrap gap-1.5">
          {TABS.map((t) => {
            const Icon = t.icon;
            return (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium transition ${
                  tab === t.id ? 'bg-indigo-500 text-white font-semibold shadow' : 'bg-slate-800/80 text-slate-300 hover:bg-slate-800'
                }`}
              >
                <Icon size={14} /> {t.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* TAB 1: AI CREATIVE DIRECTOR */}
      {tab === 'director' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <h2 className="text-sm font-bold text-white uppercase tracking-wider">Natural-Language Creative Direction Brief</h2>
            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 p-3 text-sm text-white"
              placeholder="Describe your desired video style, pacing, graphics, and sound design..."
            />
            <div className="grid grid-cols-2 gap-3 text-xs">
              <label className="text-slate-300">
                Audience
                <input value={profile.target_audience} onChange={(e) => setProfile({ ...profile, target_audience: e.target.value })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-white" />
              </label>
              <label className="text-slate-300">
                Content Category
                <input value={profile.content_category} onChange={(e) => setProfile({ ...profile, content_category: e.target.value })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-white" />
              </label>
              <label className="text-slate-300">
                Pacing
                <select value={profile.pacing} onChange={(e) => setProfile({ ...profile, pacing: e.target.value })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white">
                  <option value="fast">Fast / Viral</option>
                  <option value="balanced">Balanced</option>
                  <option value="cinematic_slow">Cinematic Slow</option>
                </select>
              </label>
              <label className="text-slate-300">
                Color Intent
                <select value={profile.color_intent} onChange={(e) => setProfile({ ...profile, color_intent: e.target.value })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white">
                  <option value="vibrant_creator">Vibrant Creator</option>
                  <option value="teal_orange">Teal &amp; Orange Cinema</option>
                  <option value="cinematic_warm">Warm Studio</option>
                  <option value="bw_dramatic">B&amp;W Dramatic</option>
                </select>
              </label>
            </div>
            <div className="flex flex-wrap gap-3 text-xs text-slate-300">
              {[
                ['enable_broll', 'B-Roll'],
                ['enable_sfx', 'Sound Design'],
                ['enable_zoom_effects', 'Zoom Rhythm'],
                ['enable_graphics', 'Explainer GFX'],
                ['enable_voice_polish', 'Voice Studio Polish'],
                ['enable_face_tracking', 'Face Tracking'],
              ].map(([k, lbl]) => (
                <label key={k} className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={Boolean((profile as any)[k])} onChange={(e) => setProfile({ ...profile, [k]: e.target.checked })} className="accent-indigo-500" />
                  {lbl}
                </label>
              ))}
            </div>
            <label className="flex items-center gap-2 text-xs text-amber-300">
              <input type="checkbox" checked={autoApplyDir} onChange={(e) => setAutoApplyDir(e.target.checked)} className="accent-amber-500" />
              Auto-apply blueprint &amp; create safety snapshot immediately
            </label>
            <div className="flex gap-2">
              <button
                onClick={async () => {
                  const pid = await ensureProject();
                  if (!pid || !selectedVideoId) return;
                  const res = await api.studioRunCreativeDirector({
                    project_id: pid,
                    video_id: selectedVideoId,
                    prompt,
                    profile_override: profile,
                    auto_apply: autoApplyDir,
                    prefer_gemini: true,
                  });
                  setCdJobId(res.job.id);
                  onNotify('Creative Director coordinating agents...', 'ok');
                }}
                disabled={Boolean(activeCdJob)}
                className="flex-1 rounded-xl bg-indigo-600 hover:bg-indigo-500 py-2.5 text-xs font-bold text-white"
              >
                {activeCdJob ? `${activeCdJob.stage} (${Math.round(activeCdJob.progress)}%)` : 'Run AI Creative Director'}
              </button>
              <button
                onClick={async () => {
                  const pid = await ensureProject();
                  if (!pid) return;
                  await api.studioApplyCreativeProfile(pid, profile, cdData?.blueprint?.recommended_graphics || []);
                  await onRefreshProjects();
                  onNotify('Creative Direction Profile applied (with pre-AI snapshot saved)!', 'ok');
                }}
                className="rounded-xl bg-emerald-600 hover:bg-emerald-500 px-4 py-2.5 text-xs font-bold text-white"
              >
                Apply Profile
              </button>
            </div>
            {activeCdJob && <JobProgressBanner job={activeCdJob} accent="indigo" onCancel={() => api.cancelJob(activeCdJob.id)} />}
          </div>

          <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <h2 className="text-sm font-bold text-white uppercase tracking-wider">Blueprint &amp; Agent Coordination</h2>
            {!cdData?.blueprint ? (
              <div className="rounded-lg border border-slate-800 bg-slate-950 p-6 text-xs text-slate-400 text-center">
                Describe your vision and click <strong>Run AI Creative Director</strong> to generate an editable blueprint, agent coordination plan, storyboard, and creative review.
              </div>
            ) : (
              <div className="space-y-3 text-xs">
                <div className="rounded-lg bg-slate-950 p-3 border border-slate-800">
                  <div className="font-semibold text-indigo-300 mb-1">Editorial Decisions Explained</div>
                  {(cdData.blueprint.decisions_explained || []).map((d: string, i: number) => (
                    <div key={i} className="text-slate-300">• {d}</div>
                  ))}
                </div>
                <div className="space-y-1.5">
                  {(cdData.blueprint.coordinated_agents || []).map((a: any, i: number) => (
                    <div key={i} className="flex justify-between rounded-lg bg-slate-950 px-3 py-2 border border-slate-800">
                      <span className="font-semibold text-white">{a.agent}</span>
                      <span className="text-slate-300 text-right">{a.action}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: STORYBOARD & STORY FLOW */}
      {tab === 'storyboard' && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-white">AI Storyboard &amp; Non-Destructive Scene Reordering</h2>
              <p className="text-xs text-slate-400">Scene thumbnails, transcript mapping, hook/CTA detection, and safe manual scene order compiler.</p>
            </div>
            <div className="flex gap-2">
              <button
                onClick={async () => {
                  const pid = await ensureProject();
                  if (!pid || !selectedVideoId) return;
                  setSbBusy(true);
                  try {
                    const r = await api.studioBuildStoryboard(pid, selectedVideoId);
                    setStoryboard(r.storyboard);
                    onNotify(`Generated ${r.storyboard.scene_count} storyboard scenes`, 'ok');
                  } catch (e: any) {
                    onNotify(e.message, 'err');
                  } finally {
                    setSbBusy(false);
                  }
                }}
                disabled={sbBusy}
                className="rounded-lg bg-indigo-600 px-3 py-2 text-xs font-bold text-white"
              >
                {sbBusy ? 'Analyzing...' : 'Generate Storyboard'}
              </button>
              {storyboard?.scenes?.length > 0 && (
                <button
                  onClick={async () => {
                    const res = await api.studioReorderStoryboard(
                      selectedProjectId,
                      storyboard.scenes.map((s: any) => s.scene_id),
                      true
                    );
                    setStoryboard(res.storyboard);
                    await onRefreshProjects();
                    onNotify('Storyboard scene order applied to Timeline!', 'ok');
                  }}
                  className="rounded-lg bg-emerald-600 px-3 py-2 text-xs font-bold text-white"
                >
                  Apply Scene Order to Timeline
                </button>
              )}
            </div>
          </div>

          {storyboard?.scenes && (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {storyboard.scenes.map((sc: any, idx: number) => (
                <div key={sc.scene_id} className="rounded-xl border border-slate-800 bg-slate-950 p-3 text-xs space-y-2">
                  {sc.thumbnail_url && <img src={sc.thumbnail_url} alt={sc.scene_id} className="w-full h-32 object-cover rounded-lg bg-black" />}
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-white">#{idx + 1} • {sc.scene_id}</span>
                    <span className="rounded bg-indigo-500/20 px-2 py-0.5 text-[10px] font-semibold uppercase text-indigo-300">{sc.role}</span>
                  </div>
                  <div className="text-[11px] text-slate-400">
                    {sc.start}s – {sc.end}s ({sc.duration}s){sc.repeated_content ? ' • ⚠ Repeated phrase' : ''}
                  </div>
                  <p className="text-slate-300 line-clamp-2">{sc.transcript || '[Visual segment / no dialogue]'}</p>
                  <div className="flex justify-between pt-1">
                    <span className="text-[10px] text-amber-300">B-Roll: {(sc.broll_suggestions || []).join(', ') || 'none'}</span>
                    <div className="flex gap-1">
                      <button
                        disabled={idx === 0}
                        onClick={() => {
                          const next = [...storyboard.scenes];
                          [next[idx - 1], next[idx]] = [next[idx], next[idx - 1]];
                          setStoryboard({ ...storyboard, scenes: next });
                        }}
                        className="rounded bg-slate-800 p-1 text-slate-300 disabled:opacity-30"
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        disabled={idx === storyboard.scenes.length - 1}
                        onClick={() => {
                          const next = [...storyboard.scenes];
                          [next[idx + 1], next[idx]] = [next[idx], next[idx + 1]];
                          setStoryboard({ ...storyboard, scenes: next });
                        }}
                        className="rounded bg-slate-800 p-1 text-slate-300 disabled:opacity-30"
                      >
                        <ArrowDown size={12} />
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 3: MULTI-CAMERA INTELLIGENCE */}
      {tab === 'multicam' && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4 text-xs">
          <h2 className="text-sm font-bold text-white">Multi-Camera Audio FFT Synchronization &amp; Angle Switcher</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <div className="text-slate-300 font-semibold mb-2">Select 2–4 Camera Recordings (Cam 1 = Master)</div>
              <div className="space-y-1.5 max-h-56 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
                {videos.filter((v) => !v.missing).map((v) => (
                  <label key={v.id} className="flex items-center gap-2 p-1.5 rounded hover:bg-slate-900 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={camVideoIds.includes(v.id)}
                      onChange={(e) => {
                        if (e.target.checked && camVideoIds.length < 4) setCamVideoIds([...camVideoIds, v.id]);
                        else setCamVideoIds(camVideoIds.filter((id) => id !== v.id));
                      }}
                    />
                    <span className="text-white truncate">{v.title}</span>
                    <span className="text-slate-500 ml-auto">{formatDuration(v.duration)}</span>
                  </label>
                ))}
              </div>
              <div className="mt-3 flex items-center gap-3">
                <label className="text-slate-300">
                  Min Cut Hold (s):
                  <input type="number" step={0.5} min={2} max={15} value={minSwitchSec} onChange={(e) => setMinSwitchSec(Number(e.target.value))} className="ml-2 w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white" />
                </label>
                <button
                  onClick={async () => {
                    const pid = await ensureProject();
                    if (!pid || camVideoIds.length < 2) return onNotify('Select at least 2 camera videos', 'err');
                    const r = await api.studioAnalyzeMulticam({ project_id: pid, camera_video_ids: camVideoIds, min_switch_sec: minSwitchSec });
                    setMulticamData(r.multicam);
                    const offs: Record<string, number> = {};
                    r.multicam.cameras.forEach((c: any) => { offs[c.video_id] = c.offset_sec; });
                    setManualOffsets(offs);
                    onNotify('Audio FFT sync & speaker angle analysis complete!', 'ok');
                  }}
                  className="rounded-lg bg-indigo-600 px-3 py-2 font-bold text-white"
                >
                  Sync Cameras via Audio Waveform
                </button>
              </div>
            </div>

            {multicamData && (
              <div className="space-y-3">
                <div className="font-semibold text-slate-300">Synced Camera Tracks &amp; Manual Lag Adjustment</div>
                {multicamData.cameras.map((c: any) => (
                  <div key={c.video_id} className="flex items-center justify-between rounded-lg bg-slate-950 p-2.5 border border-slate-800">
                    <div>
                      <div className="font-semibold text-white">{c.cam_label}: {c.title}</div>
                      <div className="text-[11px] text-emerald-300">Sync Confidence: {Math.round(c.sync_confidence * 100)}%</div>
                    </div>
                    <label className="text-slate-400">
                      Offset (s)
                      <input
                        type="number"
                        step={0.05}
                        value={manualOffsets[c.video_id] ?? c.offset_sec}
                        onChange={(e) => setManualOffsets({ ...manualOffsets, [c.video_id]: Number(e.target.value) })}
                        className="ml-2 w-20 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                      />
                    </label>
                  </div>
                ))}
                <button
                  onClick={async () => {
                    const r = await api.studioApplyMulticam({ project_id: selectedProjectId, manual_offsets_sec: manualOffsets });
                    await onRefreshProjects();
                    onNotify(`Applied ${r.cuts_applied} multi-cam angle cuts to Timeline!`, 'ok');
                  }}
                  className="w-full rounded-lg bg-emerald-600 py-2 font-bold text-white"
                >
                  Apply Multi-Cam Cuts to Timeline ({multicamData.switches?.length || 0} angles)
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 4: SMART SILENCE & SPEECH EDITOR */}
      {tab === 'speech' && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold text-white">Word-Level Silence, Pause, Filler &amp; Repetition Cutter</h2>
              <p className="text-slate-400">Preview every pause &amp; filler cut safely with breathing margins + instant Undo snapshot.</p>
            </div>
            <button
              onClick={async () => {
                const pid = await ensureProject();
                if (!pid || !selectedVideoId) return;
                const r = await api.studioAnalyzeSpeech({
                  project_id: pid,
                  video_id: selectedVideoId,
                  min_pause_sec: minPauseSec,
                  cut_sensitivity: cutSens,
                  remove_fillers: removeFillers,
                  remove_repetitions: removeReps,
                });
                setSpeechAnalysis(r);
                setApprovedCutIds((r.cuts || []).filter((c: any) => c.approved).map((c: any) => c.id));
                onNotify(`Found ${r.cuts?.length || 0} editable pauses/fillers (~${r.time_saved_sec}s trimmable)`, 'ok');
              }}
              className="rounded-lg bg-indigo-600 px-3 py-2 font-bold text-white"
            >
              Analyze Speech &amp; Fillers
            </button>
          </div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <label className="text-slate-300">
              Min Pause ({minPauseSec}s)
              <input type="range" min={0.3} max={2.5} step={0.05} value={minPauseSec} onChange={(e) => setMinPauseSec(Number(e.target.value))} className="w-full accent-indigo-500" />
            </label>
            <label className="text-slate-300">
              Sensitivity ({Math.round(cutSens * 100)}%)
              <input type="range" min={0.1} max={1} step={0.05} value={cutSens} onChange={(e) => setCutSens(Number(e.target.value))} className="w-full accent-indigo-500" />
            </label>
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={removeFillers} onChange={(e) => setRemoveFillers(e.target.checked)} /> Detect Fillers (um/uh/like)
            </label>
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={removeReps} onChange={(e) => setRemoveReps(e.target.checked)} /> Detect Repeated Phrases
            </label>
          </div>

          {speechAnalysis && (
            <div className="space-y-3">
              <div className="rounded-lg bg-slate-950 p-2.5 border border-slate-800 flex justify-between">
                <span>Original: <strong>{speechAnalysis.original_duration}s</strong> → Estimated Final: <strong className="text-emerald-300">{speechAnalysis.estimated_final_duration}s</strong></span>
                <button
                  onClick={async () => {
                    const res = await api.studioApplySpeech({
                      project_id: selectedProjectId,
                      cuts: speechAnalysis.cuts,
                      approved_cut_ids: approvedCutIds,
                      add_jump_cut_zoom: true,
                    });
                    await onRefreshProjects();
                    onNotify(`Applied dialogue cuts cleanly (${res.v1_clips_count} segments kept, Undo saved)`, 'ok');
                  }}
                  className="rounded bg-emerald-600 px-3 py-1 font-bold text-white"
                >
                  Apply Approved Cuts ({approvedCutIds.length})
                </button>
              </div>
              <div className="max-h-64 overflow-y-auto space-y-1.5">
                {(speechAnalysis.cuts || []).map((c: any) => (
                  <label key={c.id} className="flex items-center gap-2 rounded-lg bg-slate-950 px-3 py-2 border border-slate-800 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={approvedCutIds.includes(c.id)}
                      onChange={(e) => {
                        if (e.target.checked) setApprovedCutIds([...approvedCutIds, c.id]);
                        else setApprovedCutIds(approvedCutIds.filter((x) => x !== c.id));
                      }}
                    />
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-amber-300">{c.kind}</span>
                    <span className="font-mono text-slate-400">{c.start}s–{c.end}s</span>
                    <span className="text-white truncate">{c.text}</span>
                    <span className="text-slate-400 ml-auto hidden md:inline">{c.reason}</span>
                  </label>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* TAB 5: AI VOICE STUDIO */}
      {tab === 'voice' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 text-xs">
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <h2 className="text-sm font-bold text-white">Studio Vocal Chain &amp; A/B Listening</h2>
            <div className="flex flex-wrap gap-1.5">
              {Object.keys(voicePresets).map((k) => (
                <button
                  key={k}
                  onClick={() => setVoiceFx({ ...voicePresets[k] })}
                  className={`rounded-lg px-2.5 py-1.5 font-semibold ${voiceFx.preset === k ? 'bg-indigo-600 text-white' : 'bg-slate-800 text-slate-300'}`}
                >
                  {k.replace('_', ' ')}
                </button>
              ))}
            </div>
            <div className="grid grid-cols-2 gap-3">
              {[
                ['noise_reduction', 'Noise Reduction', 0, 1, 0.05],
                ['echo_reduction', 'Echo / Dereverb', 0, 1, 0.05],
                ['eq_warmth_db', 'EQ Warmth (dB)', -6, 6, 0.2],
                ['eq_presence_db', 'EQ Clarity (dB)', -6, 8, 0.2],
                ['de_ess_strength', 'De-Essing', 0, 1, 0.05],
                ['compression_ratio', 'Compressor Ratio', 1, 6, 0.2],
                ['breath_gate', 'Breath Gate', 0, 1, 0.05],
                ['loudness_lufs', 'Loudness Target LUFS', -20, -11, 0.5],
              ].map(([k, lbl, minV, maxV, st]: any) => (
                <label key={k} className="text-slate-300">
                  <div className="flex justify-between"><span>{lbl}</span><span>{voiceFx[k]}</span></div>
                  <input type="range" min={minV} max={maxV} step={st} value={voiceFx[k]} onChange={(e) => setVoiceFx({ ...voiceFx, preset: 'custom', [k]: Number(e.target.value) })} className="w-full accent-indigo-500" />
                </label>
              ))}
            </div>
            <div className="flex gap-2">
              <button
                onClick={async () => {
                  if (!selectedVideoId) return onNotify('Select a source video first', 'err');
                  const r = await api.studioVoiceAbPreview({ video_id: selectedVideoId, settings: voiceFx, start_sec: 0, duration_sec: 8 });
                  setAbPreview(r);
                  onNotify('Generated genuine Before & After WAV samples!', 'ok');
                }}
                className="flex-1 rounded-lg border border-amber-500/40 bg-amber-500/15 py-2 font-bold text-amber-200"
              >
                <Play size={13} className="inline mr-1" /> Render A/B Preview
              </button>
              <button
                onClick={async () => {
                  const pid = await ensureProject();
                  if (!pid) return;
                  await api.studioVoiceApply(pid, voiceFx);
                  await onRefreshProjects();
                  onNotify('Voice Studio chain attached to Project export pipeline!', 'ok');
                }}
                className="flex-1 rounded-lg bg-emerald-600 py-2 font-bold text-white"
              >
                Apply Voice FX to Project
              </button>
            </div>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4">
            <h2 className="text-sm font-bold text-white">Before / After Audio Comparison &amp; Voiceover Track</h2>
            {abPreview ? (
              <div className="space-y-3 rounded-lg bg-slate-950 p-3 border border-slate-800">
                <div>
                  <div className="text-slate-400 mb-1">Before (Original Raw Dialogue Audio)</div>
                  <audio controls src={abPreview.before_url} className="w-full" />
                </div>
                <div>
                  <div className="text-emerald-300 font-semibold mb-1">After (FFmpeg Studio Vocal Chain)</div>
                  <audio controls src={abPreview.after_url} className="w-full" />
                </div>
              </div>
            ) : (
              <div className="rounded-lg border border-slate-800 bg-slate-950 p-5 text-slate-400">
                Click <strong>Render A/B Preview</strong> to compare raw vs processed voice cleanly before applying.
              </div>
            )}

            <div className="border-t border-slate-800 pt-3 space-y-2">
              <div className="font-semibold text-white">Attach Synchronized Voiceover (`a4_vo`)</div>
              <div className="flex items-center gap-2">
                <label className="text-slate-400">
                  Timestamp (s):
                  <input type="number" step={0.5} min={0} value={voStartSec} onChange={(e) => setVoStartSec(Number(e.target.value))} className="ml-2 w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white" />
                </label>
                <input
                  type="file"
                  accept=".wav,.mp3,.m4a,.flac,.ogg"
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    const pid = await ensureProject();
                    if (f && pid) {
                      await api.studioUploadVoiceover(pid, f, voStartSec);
                      await onRefreshProjects();
                      onNotify(`Voiceover attached to a4_vo @ ${voStartSec}s`, 'ok');
                    }
                    e.target.value = '';
                  }}
                  className="text-slate-300"
                />
              </div>
            </div>
          </div>
        </div>
      )}

      {/* TAB 6: AI EXPLAINER GRAPHICS */}
      {tab === 'graphics' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 text-xs">
          <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <div className="flex justify-between items-center">
              <h2 className="text-sm font-bold text-white">Editable Explainer Graphic Builder</h2>
              <button
                onClick={async () => {
                  if (!selectedVideoId) return;
                  const r = await api.studioSuggestGraphics(selectedVideoId);
                  setGfxSuggestions(r.suggestions || []);
                  onNotify(`Scanned transcript: ${r.suggestions.length} grounded graphic card(s) suggested`, 'ok');
                }}
                className="rounded bg-indigo-600 px-2.5 py-1.5 font-semibold text-white"
              >
                Suggest from Transcript
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <label className="text-slate-300">
                Template
                <select value={gfxForm.template} onChange={(e) => setGfxForm({ ...gfxForm, template: e.target.value })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white">
                  {['bar_chart', 'pie_chart', 'timeline_steps', 'location_route_map', 'process_diagram', 'number_counter', 'comparison_card', 'stat_highlight_card'].map((tpl) => (
                    <option key={tpl} value={tpl}>{tpl}</option>
                  ))}
                </select>
              </label>
              <label className="text-slate-300">
                Start Time (s)
                <input type="number" step={0.5} value={gfxForm.start_time} onChange={(e) => setGfxForm({ ...gfxForm, start_time: Number(e.target.value) })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white" />
              </label>
              <label className="col-span-2 text-slate-300">
                Card Title
                <input value={gfxForm.title} onChange={(e) => setGfxForm({ ...gfxForm, title: e.target.value })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-white" />
              </label>
              <label className="col-span-2 text-slate-300">
                Data Items JSON (never invented automatically)
                <textarea rows={3} value={gfxForm.itemsJson} onChange={(e) => setGfxForm({ ...gfxForm, itemsJson: e.target.value })} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 p-2 font-mono text-[11px] text-white" />
              </label>
            </div>
            <button
              onClick={async () => {
                const pid = await ensureProject();
                let parsed = [];
                try { parsed = JSON.parse(gfxForm.itemsJson); } catch { return onNotify('Invalid JSON in items', 'err'); }
                const r = await api.studioRenderGraphic({
                  ...gfxForm,
                  items: parsed,
                  project_id: pid,
                });
                setGfxPreviewUrl(r.preview_url);
                await onRefreshProjects();
                onNotify('Rendered transparent RGBA graphic & placed on Timeline track v4_gfx!', 'ok');
              }}
              className="w-full rounded-lg bg-emerald-600 py-2 font-bold text-white"
            >
              Render Graphic &amp; Add to Timeline
            </button>
          </div>

          <div className="lg:col-span-6 rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <h2 className="text-sm font-bold text-white">Graphic Preview &amp; Transcript Suggestions</h2>
            {gfxPreviewUrl && <img src={gfxPreviewUrl} alt="Explainer graphic" className="w-full rounded-lg border border-slate-700 bg-slate-950" />}
            {gfxSuggestions.map((s, idx) => (
              <div key={idx} className="flex justify-between items-center rounded-lg bg-slate-950 p-2.5 border border-slate-800">
                <div>
                  <div className="font-semibold text-white">{s.template}: {s.title}</div>
                  <div className="text-slate-400">{s.subtitle}</div>
                </div>
                <button
                  onClick={() => setGfxForm({ ...gfxForm, template: s.template, title: s.title, subtitle: s.subtitle, start_time: s.start_time, itemsJson: JSON.stringify(s.items) })}
                  className="rounded bg-slate-800 px-2.5 py-1 text-amber-300"
                >
                  Load into Editor
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* TAB 7: PORTRAIT TRACKING & SHOT MATCHING */}
      {tab === 'portrait_match' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 text-xs">
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <h2 className="text-sm font-bold text-white">AI Portrait, Face Tracking &amp; Subtle Background Blur</h2>
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={faceTrackEnabled} onChange={(e) => setFaceTrackEnabled(e.target.checked)} /> Enable continuous YuNet face &amp; subject tracking
            </label>
            <label className="block text-slate-300">
              Subtle Edge Depth Blur ({Math.round(bgBlur * 100)}%)
              <input type="range" min={0} max={1} step={0.05} value={bgBlur} onChange={(e) => setBgBlur(Number(e.target.value))} className="w-full accent-indigo-500" />
            </label>
            <label className="block text-slate-300">
              Tracked Subject Callout Label (Optional)
              <input value={trackedLabel} onChange={(e) => setTrackedLabel(e.target.value)} placeholder="e.g. Nitin • Host" className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-white" />
            </label>
            <button
              onClick={async () => {
                const pid = await ensureProject();
                if (!pid || !selectedVideoId) return;
                const r = await api.studioTrackPortrait({
                  project_id: pid,
                  video_id: selectedVideoId,
                  background_blur: bgBlur,
                  face_tracking_enabled: faceTrackEnabled,
                  tracked_label: trackedLabel,
                  apply_to_timeline: true,
                });
                setTrajInfo(r.trajectory);
                await onRefreshProjects();
                onNotify(`Tracked ${r.trajectory.faces_found} face anchors cleanly`, 'ok');
              }}
              className="w-full rounded-lg bg-indigo-600 py-2 font-bold text-white"
            >
              Track Subject &amp; Apply Portrait Profile
            </button>
            {trajInfo && (
              <div className="rounded-lg bg-slate-950 p-2.5 border border-slate-800 text-slate-300">
                Tracked anchors: <strong>{trajInfo.faces_found}</strong> • Median Focus Box: cx={trajInfo.median_box.cx}, cy={trajInfo.median_box.cy}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <h2 className="text-sm font-bold text-white">Reference Shot Matching (Color, Exposure &amp; Skin-Tone Safe)</h2>
            <label className="block text-slate-300">
              Reference Clip
              <select value={shotRefVideoId} onChange={(e) => setShotRefVideoId(e.target.value)} className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-white">
                {videos.filter((v) => !v.missing).map((v) => (
                  <option key={v.id} value={v.id}>{v.title} ({v.category})</option>
                ))}
              </select>
            </label>
            <label className="block text-slate-300">
              Shot Match Strength ({Math.round(shotStrength * 100)}%)
              <input type="range" min={0} max={1} step={0.05} value={shotStrength} onChange={(e) => setShotStrength(Number(e.target.value))} className="w-full accent-amber-500" />
            </label>
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={protectSkin} onChange={(e) => setProtectSkin(e.target.checked)} /> Protect natural skin tones against aggressive grading
            </label>
            <button
              onClick={async () => {
                const pid = await ensureProject();
                if (!pid || !shotRefVideoId) return;
                const r = await api.studioShotMatch({ project_id: pid, reference_video_id: shotRefVideoId, match_strength: shotStrength, protect_skin_tones: protectSkin, apply_to_timeline: true });
                setShotResult(r.comparison);
                await onRefreshProjects();
                onNotify('Reference shot color matching applied cleanly!', 'ok');
              }}
              className="w-full rounded-lg bg-amber-500 py-2 font-bold text-slate-950"
            >
              Compare &amp; Apply Shot Match
            </button>
            {shotResult && (
              <div className="rounded-lg bg-slate-950 p-2.5 border border-slate-800 text-slate-300 space-y-1">
                <div>Exposure Delta: {shotResult.adjustments.brightness} • Contrast: {shotResult.adjustments.contrast}× • Sat: {shotResult.adjustments.saturation}×</div>
                <div>Source Temp: {shotResult.source_metrics.color_temp_k}K vs Ref: {shotResult.reference_metrics.color_temp_k}K (Skin Guard: {String(shotResult.adjustments.skin_protected)})</div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 8: MULTILINGUAL VIDEO STUDIO */}
      {tab === 'multilingual' && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-4 text-xs">
          <h2 className="text-sm font-bold text-white">Multilingual Captions, SRT/VTT Import-Export &amp; Consented Dubbing</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="rounded-lg bg-slate-950 p-3 border border-slate-800 space-y-2">
              <div className="font-semibold text-white">Translate Captions</div>
              <select value={transLang} onChange={(e) => setTransLang(e.target.value as any)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-white">
                <option value="en">English (en)</option>
                <option value="hi">Hindi Devanagari (hi)</option>
                <option value="hinglish">Hinglish Roman (hinglish)</option>
                <option value="es">Spanish (es)</option>
                <option value="fr">French (fr)</option>
              </select>
              <button
                onClick={async () => {
                  if (!selectedVideoId) return;
                  const r = await api.studioTranslateSubtitles({ video_id: selectedVideoId, target_language: transLang });
                  setTransSegments(r.segments || []);
                  onNotify(`Translated ${r.segments.length} cues via ${r.engine}`, 'ok');
                }}
                className="w-full rounded bg-indigo-600 py-1.5 font-bold text-white"
              >
                Translate Transcript
              </button>
              <div className="flex gap-2">
                <a href={apiUrl(`/api/studio/subtitles/export/${selectedVideoId}?fmt=srt`)} className="flex-1 text-center rounded bg-slate-800 py-1.5 text-slate-200"><Download size={11} className="inline mr-1" />.SRT</a>
                <a href={apiUrl(`/api/studio/subtitles/export/${selectedVideoId}?fmt=vtt`)} className="flex-1 text-center rounded bg-slate-800 py-1.5 text-slate-200"><Download size={11} className="inline mr-1" />.VTT</a>
              </div>
            </div>

            <div className="rounded-lg bg-slate-950 p-3 border border-slate-800 space-y-2">
              <div className="font-semibold text-white">Import Existing .SRT / .VTT</div>
              <input
                type="file"
                accept=".srt,.vtt"
                onChange={async (e) => {
                  const f = e.target.files?.[0];
                  if (f && selectedVideoId) {
                    const r = await api.studioImportSubtitles(selectedVideoId, f, transLang);
                    setTransSegments(r.segments || []);
                    onNotify(`Imported ${r.segments.length} caption cues cleanly`, 'ok');
                  }
                  e.target.value = '';
                }}
                className="text-slate-300 w-full"
              />
            </div>

            <div className="rounded-lg bg-slate-950 p-3 border border-slate-800 space-y-2">
              <div className="font-semibold text-white">Dubbed Audio Track (`a4_vo`)</div>
              <input value={dubLangLabel} onChange={(e) => setDubLangLabel(e.target.value)} className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-white" />
              <label className="flex items-start gap-2 text-amber-300">
                <input type="checkbox" checked={voiceOwnerConsent} onChange={(e) => setVoiceOwnerConsent(e.target.checked)} className="mt-0.5" />
                <span>I confirm explicit permission from the voice owner for this dubbed/synthetic audio.</span>
              </label>
              <input
                type="file"
                accept=".wav,.mp3,.m4a,.flac"
                disabled={!voiceOwnerConsent}
                onChange={async (e) => {
                  const f = e.target.files?.[0];
                  const pid = await ensureProject();
                  if (f && pid) {
                    await api.studioAttachDub(pid, f, dubLangLabel, voiceOwnerConsent);
                    await onRefreshProjects();
                    onNotify('Dubbed audio track mounted onto Timeline!', 'ok');
                  }
                  e.target.value = '';
                }}
                className="text-slate-300 w-full disabled:opacity-40"
              />
            </div>
          </div>
          {transSegments.length > 0 && (
            <div className="max-h-48 overflow-y-auto space-y-1">
              {transSegments.slice(0, 20).map((s: any, idx: number) => (
                <div key={idx} className="rounded bg-slate-950 px-3 py-1.5 border border-slate-800 flex gap-3">
                  <span className="font-mono text-slate-400">{s.start.toFixed(1)}s</span>
                  <span className="text-white">{s.text}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 9: VERSIONS & BRAND KITS */}
      {tab === 'versions_brands' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 text-xs">
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <div className="flex justify-between items-center">
              <h2 className="text-sm font-bold text-white">Project Version Control &amp; Portable Backups</h2>
              {selectedProjectId && (
                <a href={apiUrl(`/api/studio/versions/export/${selectedProjectId}`)} download={`${selectedProjectId}.csproj.json`} className="rounded bg-slate-800 px-2.5 py-1 text-slate-200">
                  Export .csproj JSON
                </a>
              )}
            </div>
            <div className="flex gap-2">
              <input value={snapLabel} onChange={(e) => setSnapLabel(e.target.value)} className="flex-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-white" placeholder="Snapshot label" />
              <button
                onClick={async () => {
                  const pid = await ensureProject();
                  if (!pid) return;
                  await api.studioCreateSnapshot(pid, snapLabel);
                  await loadWorkspaceData(pid);
                  onNotify('Project snapshot saved!', 'ok');
                }}
                className="rounded bg-indigo-600 px-3 py-1.5 font-bold text-white"
              >
                Save Snapshot
              </button>
            </div>
            <div className="max-h-56 overflow-y-auto space-y-1.5">
              {versions.map((v) => (
                <div key={v.id} className="flex items-center justify-between rounded-lg bg-slate-950 px-3 py-2 border border-slate-800">
                  <div>
                    <div className="font-semibold text-white">{v.label}</div>
                    <div className="text-[10px] text-slate-400">{v.trigger_type} • {v.snapshot?.timeline?.clips?.length || 0} clips</div>
                  </div>
                  <div className="flex gap-1.5">
                    <button onClick={() => setCompareA(v.id)} className={`rounded px-2 py-0.5 ${compareA === v.id ? 'bg-amber-500 text-slate-950' : 'bg-slate-800 text-slate-300'}`}>A</button>
                    <button onClick={() => setCompareB(v.id)} className={`rounded px-2 py-0.5 ${compareB === v.id ? 'bg-cyan-500 text-slate-950' : 'bg-slate-800 text-slate-300'}`}>B</button>
                    <button
                      onClick={async () => {
                        await api.studioRestoreSnapshot(selectedProjectId, v.id);
                        await onRefreshProjects();
                        await loadWorkspaceData(selectedProjectId);
                        onNotify(`Restored snapshot '${v.label}' (auto-backup created)`, 'ok');
                      }}
                      className="rounded bg-emerald-600/25 px-2 py-0.5 text-emerald-200"
                    >
                      Restore
                    </button>
                  </div>
                </div>
              ))}
            </div>
            {compareA && compareB && (
              <button
                onClick={async () => setDiffResult(await api.studioCompareSnapshots(compareA, compareB))}
                className="w-full rounded bg-slate-800 py-1.5 font-semibold text-amber-300"
              >
                Compare Selected Snapshots A vs B
              </button>
            )}
            {diffResult && (
              <div className="rounded bg-slate-950 p-2.5 border border-slate-800 text-slate-300">
                +{diffResult.added_clips.length} added • -{diffResult.removed_clips.length} removed • ~{diffResult.modified_clips.length} modified
              </div>
            )}
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <h2 className="text-sm font-bold text-white">Multi-Profile Brand Kit Manager</h2>
            <div className="grid grid-cols-2 gap-2">
              <input value={newKit.name} onChange={(e) => setNewKit({ ...newKit, name: e.target.value })} placeholder="Brand Kit Name" className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white" />
              <input value={newKit.channel_handle} onChange={(e) => setNewKit({ ...newKit, channel_handle: e.target.value })} placeholder="@ChannelHandle" className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white" />
              <input value={newKit.cta_text} onChange={(e) => setNewKit({ ...newKit, cta_text: e.target.value })} placeholder="CTA text" className="col-span-2 rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white" />
            </div>
            <button
              onClick={async () => {
                await api.studioSaveBrandKit(newKit);
                await loadWorkspaceData(selectedProjectId);
                onNotify('Saved Brand Kit profile!', 'ok');
              }}
              className="w-full rounded bg-indigo-600 py-1.5 font-bold text-white"
            >
              <Palette size={12} className="inline mr-1" /> Save New Brand Kit Profile
            </button>
            <div className="space-y-1.5 max-h-48 overflow-y-auto">
              {brandKits.map((bk) => (
                <div key={bk.id} className="flex items-center justify-between rounded bg-slate-950 px-3 py-2 border border-slate-800">
                  <div>
                    <div className="font-semibold text-white">{bk.name} ({bk.channel_handle})</div>
                    <div className="text-[10px] text-slate-400">Subtitle: {bk.subtitle_template}</div>
                  </div>
                  <div className="flex gap-1.5">
                    <button
                      onClick={async () => {
                        const pid = await ensureProject();
                        if (!pid) return;
                        await api.studioApplyBrandKit(bk.id, pid);
                        await onRefreshProjects();
                        onNotify(`Applied Brand Kit '${bk.name}' to project!`, 'ok');
                      }}
                      className="rounded bg-emerald-600 px-2.5 py-1 text-white font-semibold"
                    >
                      Apply
                    </button>
                    <button
                      onClick={async () => {
                        await api.studioDeleteBrandKit(bk.id);
                        await loadWorkspaceData(selectedProjectId);
                      }}
                      className="rounded bg-rose-500/20 px-2 py-1 text-rose-300"
                    >
                      Del
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 10: ADAPT, BATCH, PROXY, QUALITY INSPECTOR & CREATIVE REVIEW */}
      {tab === 'export_batch_qc' && (
        <div className="space-y-4 text-xs">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Multi-Platform Adapter */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
              <h2 className="text-sm font-bold text-white">Multi-Platform Adaptation (16:9, Shorts, Reels, 4:5, 1:1)</h2>
              <div className="flex flex-wrap gap-2">
                {[
                  ['youtube_landscape_16_9', 'YouTube 16:9'],
                  ['youtube_shorts_9_16', 'Shorts 9:16'],
                  ['instagram_reels_9_16', 'Reels 9:16'],
                  ['instagram_feed_4_5', 'IG Feed 4:5'],
                  ['square_1_1', 'Square 1:1'],
                ].map(([id, lbl]) => (
                  <label key={id} className="inline-flex items-center gap-1.5 rounded bg-slate-950 px-2.5 py-1.5 border border-slate-800 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={adaptPlatforms.includes(id)}
                      onChange={(e) => {
                        if (e.target.checked) setAdaptPlatforms([...adaptPlatforms, id]);
                        else setAdaptPlatforms(adaptPlatforms.filter((x) => x !== id));
                      }}
                    />
                    {lbl}
                  </label>
                ))}
              </div>
              <button
                onClick={async () => {
                  const pid = await ensureProject();
                  if (!pid || !adaptPlatforms.length) return;
                  const r = await api.studioAdaptPlatforms({ project_id: pid, platforms: adaptPlatforms, create_child_projects: true, render_exports: false });
                  setAdaptResult(r);
                  await onRefreshProjects();
                  onNotify(`Adapted into ${r.adaptations.length} platform projects!`, 'ok');
                }}
                className="w-full rounded-lg bg-indigo-600 py-2 font-bold text-white"
              >
                Create Adapted Platform Projects
              </button>
              {adaptResult && (
                <div className="space-y-1">
                  {adaptResult.adaptations.map((a: any) => (
                    <div key={a.platform} className="flex justify-between rounded bg-slate-950 px-2.5 py-1.5 border border-slate-800">
                      <span className="text-white">{a.label} ({a.dimensions})</span>
                      <span className="text-emerald-300">{a.child_project_id}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Smart Proxies & Resources + Batch Production */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
              <h2 className="text-sm font-bold text-white flex items-center gap-1.5"><Cpu size={14} /> Smart Proxy Engine &amp; Batch Production Queue</h2>
              <div className="flex flex-wrap items-center gap-2 rounded bg-slate-950 p-2.5 border border-slate-800">
                <span>Disk Free: <strong>{proxyOverview.resources?.disk_free_gb ?? '--'} GB</strong></span>
                {proxyOverview.resources?.ram_available_gb && <span>• Free RAM: <strong>{proxyOverview.resources.ram_available_gb} GB</strong></span>}
                {proxyOverview.resources?.low_disk_warning && <span className="text-rose-400 font-bold">⚠ Low Disk Space!</span>}
              </div>
              <div className="flex gap-2">
                <select value={proxyRes} onChange={(e) => setProxyRes(e.target.value as any)} className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white">
                  <option value="360p">360p Fast Proxy</option>
                  <option value="480p">480p Balanced Proxy</option>
                  <option value="720p">720p Crisp Proxy</option>
                </select>
                <button
                  onClick={async () => {
                    if (!selectedVideoId) return;
                    const r = await api.studioGenerateProxy(selectedVideoId, proxyRes);
                    await loadWorkspaceData(selectedProjectId);
                    onNotify(`Generated ${proxyRes} MP4 proxy (${formatBytes(r.size_bytes)})`, 'ok');
                  }}
                  className="flex-1 rounded bg-slate-800 hover:bg-slate-700 py-1.5 font-semibold text-white"
                >
                  Generate Editing Proxy (Original Kept for Final Render)
                </button>
              </div>
              <div className="border-t border-slate-800 pt-2 flex gap-2">
                <select value={batchAction} onChange={(e) => setBatchAction(e.target.value as any)} className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-white">
                  <option value="render">Batch Render</option>
                  <option value="auto_edit">Batch Auto-Edit</option>
                  <option value="shorts">Batch Shorts</option>
                  <option value="subtitles">Batch Subtitles</option>
                  <option value="thumbnail_seo">Batch SEO</option>
                </select>
                <button
                  onClick={async () => {
                    const items = batchAction === 'render'
                      ? projects.slice(0, 5).map((p) => ({ project_id: p.id, params: { resolution: '1080p', quality: 'balanced' } }))
                      : videos.filter((v) => !v.missing).slice(0, 5).map((v) => ({ video_id: v.id }));
                    if (!items.length) return onNotify('No projects/videos to queue', 'err');
                    await api.studioCreateBatch({ title: `Batch ${batchAction}`, action_type: batchAction, items });
                    await loadWorkspaceData(selectedProjectId);
                    onNotify(`Started batch queue (${items.length} items)`, 'ok');
                  }}
                  className="flex-1 rounded bg-amber-500 py-1.5 font-bold text-slate-950"
                >
                  Launch Batch Queue ({batchAction === 'render' ? `${projects.length} proj` : `${videos.filter((v) => !v.missing).length} vids`})
                </button>
              </div>
              {batches.slice(0, 3).map((b) => (
                <div key={b.id} className="flex items-center justify-between rounded bg-slate-950 px-2.5 py-1.5 border border-slate-800">
                  <span>{b.title}: <strong>{b.status}</strong> ({Math.round(b.progress)}%)</span>
                  <div className="flex gap-1">
                    <button onClick={() => api.studioRetryBatch(b.id).then(() => loadWorkspaceData(selectedProjectId))} className="text-amber-300">Retry</button>
                    <button onClick={() => api.studioCancelBatch(b.id).then(() => loadWorkspaceData(selectedProjectId))} className="text-rose-300">Cancel</button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Independent Final Quality Inspector + Final Creative Review */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold text-white">14-Point Final Quality Inspector &amp; Final Creative Review</h2>
                <p className="text-slate-400">Objective technical metrics separated cleanly from timestamped editorial recommendations + approved one-click fixes.</p>
              </div>
              <button
                onClick={async () => {
                  const pid = await ensureProject();
                  if (!pid || !selectedVideoId) return;
                  const r = await api.studioRunCreativeReview(pid, selectedVideoId);
                  setReviewReport(r.review);
                  setApprovedFixIds((r.review.timestamped_recommendations || []).map((x: any) => x.id));
                  onNotify(`Inspection complete — Technical Score: ${r.review.technical_metrics.technical_score}/100`, 'ok');
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 font-bold text-white"
              >
                <RefreshCw size={13} /> Run Final Review &amp; QC
              </button>
            </div>
            {reviewReport && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div className="rounded-lg bg-slate-950 p-3 border border-slate-800 space-y-1.5">
                  <div className="font-bold text-white">
                    Measurable Technical Score: <span className="text-emerald-300">{reviewReport.technical_metrics?.technical_score}/100</span>
                  </div>
                  <div className="text-slate-300">
                    Cuts/min: {reviewReport.technical_metrics?.cuts_per_minute} • Overlays: {reviewReport.technical_metrics?.visual_overlays_count} • Audio Layers: {reviewReport.technical_metrics?.sfx_and_bgm_count}
                  </div>
                  <div className="text-slate-400">
                    {reviewReport.editorial_assessment?.rhythm_note} • {reviewReport.editorial_assessment?.sound_design_note}
                  </div>
                </div>
                <div className="rounded-lg bg-slate-950 p-3 border border-slate-800 space-y-2">
                  <div className="flex justify-between items-center">
                    <span className="font-bold text-amber-300">Proposed Fixes &amp; Timestamps</span>
                    {approvedFixIds.length > 0 && (
                      <button
                        onClick={async () => {
                          await api.studioApplyReviewFixes(selectedProjectId, approvedFixIds);
                          await onRefreshProjects();
                          onNotify('Applied approved fixes cleanly (snapshot saved)!', 'ok');
                        }}
                        className="rounded bg-emerald-600 px-2.5 py-1 font-bold text-white"
                      >
                        <CheckCircle2 size={11} className="inline mr-1" /> Apply Approved ({approvedFixIds.length})
                      </button>
                    )}
                  </div>
                  {(reviewReport.timestamped_recommendations || []).map((rec: any) => (
                    <label key={rec.id} className="flex items-center gap-2 text-slate-200 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={approvedFixIds.includes(rec.id)}
                        onChange={(e) => {
                          if (e.target.checked) setApprovedFixIds([...approvedFixIds, rec.id]);
                          else setApprovedFixIds(approvedFixIds.filter((x) => x !== rec.id));
                        }}
                      />
                      <span className="font-mono text-slate-400">@{rec.time}s</span>
                      <span>{rec.observation}</span>
                    </label>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
