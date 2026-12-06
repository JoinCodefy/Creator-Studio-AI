import React, { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  Bot,
  CheckCircle2,
  Cpu,
  Layers,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  Wrench,
  XCircle,
} from 'lucide-react';
import {
  AgentProfileRecord,
  AgentWorkflowRecord,
  OrchestratorMode,
  PageId,
  SpecialistAgentMeta,
  VideoRecord,
  WorkflowNodeRecord,
} from '../types';
import { api, formatDuration } from '../api/client';
import { useSmoothProgress } from '../hooks/useSmoothProgress';

interface AgentControlCenterPageProps {
  videos: VideoRecord[];
  hardware: any;
  onOpenTimeline: (projectId: string) => void;
  onOpenPage: (page: PageId) => void;
  onRefreshLibrary: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const MODE_META: Array<{ id: OrchestratorMode; title: string; badge: string; desc: string }> = [
  {
    id: 'auto_pilot',
    title: 'Mode A: Auto Pilot',
    badge: 'Hands-Free DAG',
    desc: 'Auto-inspects hardware, picks best installed tools & free Gemini/Ollama models, edits, QCs, and renders automatically.',
  },
  {
    id: 'manual_control',
    title: 'Mode B: Manual Control',
    badge: 'Full Operator Control',
    desc: 'Individually enable/disable all 16 specialist agents, pin AI models, override processing tools, and tune resource caps.',
  },
  {
    id: 'hybrid',
    title: 'Mode C: Hybrid Mode',
    badge: 'Approve Before Render',
    desc: 'AI recommends the optimal plan & tools and pauses at approval checkpoints so you sign off before rendering.',
  },
];

const STATUS_BADGE: Record<string, string> = {
  waiting: 'border-slate-600/50 bg-slate-800/70 text-slate-300',
  running: 'border-sky-500/50 bg-sky-500/20 text-sky-300 animate-pulse',
  completed: 'border-emerald-500/50 bg-emerald-500/20 text-emerald-300',
  failed: 'border-rose-500/50 bg-rose-500/20 text-rose-300',
  paused: 'border-amber-500/50 bg-amber-500/20 text-amber-300',
  waiting_for_approval: 'border-violet-500/60 bg-violet-500/25 text-violet-200',
  skipped: 'border-white/10 bg-white/5 text-slate-500',
};

const NODE_WAVES: Array<{ title: string; ids: string[] }> = [
  { title: '1. Blueprint', ids: ['ai_project_manager'] },
  { title: '2. Deep Analysis (Parallel)', ids: ['video_analyst', 'transcription_agent', 'storytelling_agent'] },
  { title: '3. Core Pacing & Cuts', ids: ['smart_cutting_agent'] },
  {
    title: '4. Parallel Enhancements',
    ids: ['broll_agent', 'sound_designer_agent', 'motion_graphics_agent', 'camera_director_agent', 'colorist_agent', 'audio_engineer_agent'],
  },
  { title: '5. Packaging & QC', ids: ['thumbnail_agent', 'shorts_creator_agent', 'quality_inspector_agent'] },
  { title: '6. Render & Safe Publish', ids: ['rendering_agent', 'youtube_publisher_agent'] },
];

export const AgentControlCenterPage: React.FC<AgentControlCenterPageProps> = ({
  videos,
  hardware,
  onOpenTimeline,
  onOpenPage,
  onRefreshLibrary,
  onNotify,
}) => {
  const usableVideos = useMemo(() => videos.filter((v) => !v.missing), [videos]);
  const [selectedVideoId, setSelectedVideoId] = useState<string>('');
  const [mode, setMode] = useState<OrchestratorMode>('auto_pilot');
  const [prompt, setPrompt] = useState(
    'Make a crisp, high-retention professional YouTube edit with clean dialogue cuts, zoom rhythm, glowing captions, SFX transitions, and full QC.'
  );
  const [resolution, setResolution] = useState<'1080p' | '2k' | 'shorts_1080p' | 'shorts_2k'>('1080p');
  const [shortDurationSec, setShortDurationSec] = useState<15 | 30 | 40 | 60>(30);
  const [burnSubtitles, setBurnSubtitles] = useState(true);
  const [preferGpu, setPreferGpu] = useState(true);
  const [maxConcurrent, setMaxConcurrent] = useState(2);

  const [agentsMeta, setAgentsMeta] = useState<SpecialistAgentMeta[]>([]);
  const [profiles, setProfiles] = useState<AgentProfileRecord[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState('prof_yt_pro');
  const [enabledAgents, setEnabledAgents] = useState<string[]>([]);
  const [modelsCat, setModelsCat] = useState<any>(null);
  const [toolsSnap, setToolsSnap] = useState<any>(null);
  const [selectedTools, setSelectedTools] = useState<Record<string, string>>({});
  const [selectedWhisperModel, setSelectedWhisperModel] = useState('auto');
  const [selectedGeminiModel, setSelectedGeminiModel] = useState('');
  const [selectedOllamaModel, setSelectedOllamaModel] = useState('');

  const [workflows, setWorkflows] = useState<AgentWorkflowRecord[]>([]);
  const [activeWf, setActiveWf] = useState<AgentWorkflowRecord | null>(null);
  const [busy, setBusy] = useState(false);

  const [newProfileName, setNewProfileName] = useState('');
  const [showNewProfile, setShowNewProfile] = useState(false);

  const loadBootstrap = async () => {
    try {
      const [agRes, prRes, modRes, tlRes, wfRes] = await Promise.all([
        api.controlAgents(),
        api.controlProfiles(),
        api.controlModels(),
        api.controlTools(),
        api.controlWorkflows(25),
      ]);
      setAgentsMeta(agRes.agents || []);
      setProfiles(prRes.profiles || []);
      setModelsCat(modRes);
      setToolsSnap(tlRes);
      setWorkflows(wfRes.workflows || []);
      if (!selectedVideoId && usableVideos.length > 0) {
        setSelectedVideoId(usableVideos[0].id);
      }
      if (!activeWf && (wfRes.workflows || []).length > 0) {
        setActiveWf(wfRes.workflows[0]);
      }
      const defProf = (prRes.profiles || []).find((p: AgentProfileRecord) => p.id === selectedProfileId) || prRes.profiles?.[0];
      if (defProf && enabledAgents.length === 0) {
        setEnabledAgents(defProf.enabled_agents || []);
      }
      if (modRes?.gemini?.selected_model && !selectedGeminiModel) {
        setSelectedGeminiModel(modRes.gemini.selected_model);
      }
      if (modRes?.ollama?.selected_model && !selectedOllamaModel) {
        setSelectedOllamaModel(modRes.ollama.selected_model);
      }
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  useEffect(() => {
    loadBootstrap();
  }, [usableVideos.length]);

  useEffect(() => {
    if (!activeWf || !['running', 'planned'].includes(activeWf.status)) return;
    const timer = setInterval(async () => {
      try {
        const res = await api.controlWorkflow(activeWf.id);
        setActiveWf(res.workflow);
        setWorkflows((prev) => prev.map((w) => (w.id === res.workflow.id ? res.workflow : w)));
        if (res.workflow.status === 'completed') {
          onRefreshLibrary();
        }
      } catch {
        // ignore transient poll hiccups
      }
    }, 750);
    return () => clearInterval(timer);
  }, [activeWf?.id, activeWf?.status]);

  const wfIsRunning = activeWf?.status === 'running' || activeWf?.status === 'planned';
  const wfIsDone = activeWf?.status === 'completed';
  const { displayPct: smoothWfPct, elapsedSec: wfElapsedSec } = useSmoothProgress(
    activeWf?.progress || 0,
    Boolean(wfIsRunning),
    Boolean(wfIsDone),
    activeWf?.id || null
  );

  const applyProfile = (profileId: string) => {
    setSelectedProfileId(profileId);
    const prof = profiles.find((p) => p.id === profileId);
    if (!prof) return;
    setEnabledAgents(prof.enabled_agents || []);
    const resPref = String(prof.render_prefs?.resolution || '').toLowerCase();
    if (resPref === '2k' || resPref === 'shorts_1080p' || resPref === '1080p') {
      setResolution(resPref as '1080p' | '2k' | 'shorts_1080p');
    }
    if (typeof prof.render_prefs?.burn_subtitles === 'boolean') {
      setBurnSubtitles(prof.render_prefs.burn_subtitles);
    }
    onNotify(`Loaded agent profile: ${prof.name}`);
  };

  const toggleAgent = (agentId: string) => {
    setEnabledAgents((prev) =>
      prev.includes(agentId) ? prev.filter((id) => id !== agentId) : [...prev, agentId]
    );
  };

  const handlePlanOrRun = async (autoStart: boolean) => {
    if (!selectedVideoId) return onNotify('Select a source video first.', 'err');
    setBusy(true);
    try {
      const isShortMode = resolution.startsWith('shorts_');
      const res = await api.controlPlanWorkflow({
        video_id: selectedVideoId,
        mode,
        prompt,
        profile_id: selectedProfileId || null,
        enabled_agents: mode === 'manual_control' ? enabledAgents : undefined,
        selected_tools: mode === 'manual_control' ? selectedTools : undefined,
        selected_models:
          mode === 'manual_control'
            ? {
                whisper_model: selectedWhisperModel,
                gemini_model: selectedGeminiModel,
                ollama_model: selectedOllamaModel,
              }
            : undefined,
        editing_prefs: {
          aspect: isShortMode ? '9:16' : '16:9',
          ...(isShortMode ? { target_duration_sec: shortDurationSec } : {}),
        },
        render_prefs: {
          resolution,
          burn_subtitles: burnSubtitles,
          use_hardware_accel: preferGpu,
        },
        resource_limits: {
          max_concurrent_tasks: maxConcurrent,
          prefer_gpu: preferGpu,
          max_retries: 1,
          task_timeout_sec: 600,
        },
        auto_start: autoStart,
      });
      setActiveWf(res.workflow);
      setWorkflows((prev) => [res.workflow, ...prev.filter((w) => w.id !== res.workflow.id)]);
      onNotify(
        autoStart
          ? `Launched ${mode.replace('_', ' ')} DAG workflow!`
          : 'Execution plan ready — review nodes and click Approve / Start.'
      );
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setBusy(false);
    }
  };

  const runWfAction = async (
    action: 'start' | 'pause' | 'resume' | 'cancel' | 'approve',
    wfId: string
  ) => {
    try {
      let res: { workflow: AgentWorkflowRecord };
      if (action === 'start') res = await api.controlStartWorkflow(wfId);
      else if (action === 'pause') res = await api.controlPauseWorkflow(wfId);
      else if (action === 'resume') res = await api.controlResumeWorkflow(wfId);
      else if (action === 'cancel') res = await api.controlCancelWorkflow(wfId);
      else res = await api.controlApproveWorkflow(wfId, { auto_render: true });
      setActiveWf(res.workflow);
      setWorkflows((prev) => prev.map((w) => (w.id === res.workflow.id ? res.workflow : w)));
      onNotify(`Workflow ${action} triggered.`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleRetryNode = async (wfId: string, nodeId: string) => {
    try {
      const res = await api.controlRetryNode(wfId, nodeId);
      setActiveWf(res.workflow);
      onNotify(`Retrying node ${nodeId}...`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleSaveCustomProfile = async () => {
    if (!newProfileName.trim()) return onNotify('Enter a custom profile name.', 'err');
    try {
      const res = await api.controlSaveProfile({
        name: newProfileName.trim(),
        description: `Custom profile (${enabledAgents.length} agents, ${resolution})`,
        enabled_agents: enabledAgents,
        preferred_models: { whisper: selectedWhisperModel },
        enabled_tools: Object.values(selectedTools).filter(Boolean),
        editing_prefs: {
          aspect: resolution.startsWith('shorts_') ? '9:16' : '16:9',
          ...(resolution.startsWith('shorts_') ? { target_duration_sec: shortDurationSec } : {}),
        },
        render_prefs: { resolution, burn_subtitles: burnSubtitles, use_hardware_accel: preferGpu },
        qc_prefs: { strict: true },
      });
      setProfiles((prev) => [...prev.filter((p) => p.id !== res.profile.id), res.profile]);
      setSelectedProfileId(res.profile.id);
      setNewProfileName('');
      setShowNewProfile(false);
      onNotify(`Saved custom agent profile "${res.profile.name}".`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleDeleteCustomProfile = async (id: string) => {
    try {
      await api.controlDeleteProfile(id);
      setProfiles((prev) => prev.filter((p) => p.id !== id));
      if (selectedProfileId === id) setSelectedProfileId('prof_yt_pro');
      onNotify('Custom profile deleted.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const nodesById = useMemo(() => {
    const map: Record<string, WorkflowNodeRecord> = {};
    for (const n of activeWf?.nodes || []) map[n.id] = n;
    return map;
  }, [activeWf]);

  const installedToolsList = useMemo(
    () => (toolsSnap?.tools || []).filter((t: any) => t.installed),
    [toolsSnap]
  );

  return (
    <div className="space-y-5">
      {/* Header Banner */}
      <div className="studio-card rounded-2xl p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-3xl">
            <div className="inline-flex items-center gap-2 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-1 text-[11px] font-bold uppercase tracking-wider text-indigo-300">
              <Bot className="h-3.5 w-3.5" /> Master Agent Orchestrator & DAG Pipeline
            </div>
            <h2 className="mt-2 text-2xl font-extrabold text-white">AI Agent Control Center</h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-400">
              Orchestrate 16 specialist video agents with automatic hardware detection, smart local/free-tier AI tool routing
              (Gemini Free Tier + Ollama local fallback — never auto-enables paid APIs), bounded concurrency, and live DAG controls.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => onOpenPage('tools_agents')}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-white/10"
            >
              <Wrench className="h-3.5 w-3.5 text-amber-400" /> Tools & Models ({toolsSnap?.installed_count ?? '--'}/{toolsSnap?.total ?? '--'})
            </button>
            <button
              onClick={loadBootstrap}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-xs font-semibold text-slate-200 hover:bg-white/10"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh State
            </button>
          </div>
        </div>

        {/* Live Hardware & Reasoning Engine Telemetry */}
        <div className="mt-4 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Compute & Threads</div>
            <div className="mt-1 font-bold text-slate-100">
              {hardware?.cpu?.physical_cores || '--'}C / {hardware?.ram?.total_gb || '--'} GB RAM
            </div>
            <div className="text-[11px] text-slate-400">Mode: {hardware?.recommended_compute_mode?.toUpperCase() || 'CPU'}</div>
          </div>
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Encoder & Proxy</div>
            <div className="mt-1 font-bold text-slate-100">
              {hardware?.recommendations?.render_settings?.encoder || 'libx264'}
            </div>
            <div className="text-[11px] text-slate-400">
              CUDA: {hardware?.cuda_available ? 'Yes' : 'CPU Fallback'} • Proxy {hardware?.recommendations?.proxy_resolution || '480p'}
            </div>
          </div>
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Reasoning Engine</div>
            <div className="mt-1 font-bold text-emerald-300">
              {modelsCat?.active_reasoning_engine === 'gemini_free_tier'
                ? 'Gemini (Free Tier)'
                : modelsCat?.active_reasoning_engine === 'ollama_local'
                ? 'Ollama (100% Local)'
                : 'Local Rule Engine'}
            </div>
            <div className="text-[11px] text-slate-400">
              {modelsCat?.gemini?.quota_exhausted ? 'Gemini quota exhausted -> Local fallback' : 'Zero paid billing enabled'}
            </div>
          </div>
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Speech ASR Engine</div>
            <div className="mt-1 font-bold text-slate-100">
              Faster-Whisper ({hardware?.recommendations?.whisper_model || 'small'})
            </div>
            <div className="text-[11px] text-slate-400">Auto Hinglish / English support</div>
          </div>
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Disk Safety</div>
            <div className={`mt-1 font-bold ${hardware?.disk?.low_disk_warning ? 'text-rose-400' : 'text-slate-100'}`}>
              {hardware?.disk?.free_gb ?? '--'} GB Free
            </div>
            <div className="text-[11px] text-slate-400">
              Rec Max Concurrency: {hardware?.recommendations?.max_concurrent_agents ?? 2} agents
            </div>
          </div>
        </div>
      </div>

      {/* Mode Cards */}
      <div className="grid gap-3 md:grid-cols-3">
        {MODE_META.map((m) => {
          const active = mode === m.id;
          return (
            <button
              key={m.id}
              onClick={() => setMode(m.id)}
              className={`rounded-2xl border p-4 text-left transition-all ${
                active
                  ? 'border-indigo-500/70 bg-indigo-500/15 shadow-lg shadow-indigo-950/30'
                  : 'border-white/10 bg-zinc-900/60 hover:border-white/20 hover:bg-zinc-900'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-bold text-white">{m.title}</span>
                <span className="rounded-full bg-white/10 px-2 py-0.5 text-[10px] font-semibold text-indigo-300">
                  {m.badge}
                </span>
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-400">{m.desc}</p>
            </button>
          );
        })}
      </div>

      {/* Setup + Profile + Manual Control */}
      <div className="grid gap-5 lg:grid-cols-12">
        <div className="studio-card space-y-4 rounded-2xl p-5 lg:col-span-5">
          <h3 className="flex items-center gap-2 text-sm font-bold text-white">
            <Sliders className="h-4 w-4 text-indigo-400" /> Project & Production Brief
          </h3>

          <label className="block space-y-1 text-xs">
            <span className="font-semibold text-slate-300">Source Video</span>
            <select
              value={selectedVideoId}
              onChange={(e) => setSelectedVideoId(e.target.value)}
              className="studio-input w-full rounded-xl px-3 py-2"
            >
              <option value="">Choose video from library...</option>
              {usableVideos.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.title} ({v.category}, {Math.round(v.duration)}s, {v.width}×{v.height})
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1 text-xs">
            <span className="font-semibold text-slate-300">Agent Workflow Profile ({profiles.length} available)</span>
            <div className="flex gap-2">
              <select
                value={selectedProfileId}
                onChange={(e) => applyProfile(e.target.value)}
                className="studio-input flex-1 rounded-xl px-3 py-2"
              >
                {profiles.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} {p.is_builtin ? '' : '(Custom)'}
                  </option>
                ))}
              </select>
              <button
                onClick={() => setShowNewProfile((v) => !v)}
                className="rounded-xl border border-white/10 bg-white/5 px-2.5 text-xs font-semibold text-slate-200 hover:bg-white/10"
                title="Save custom profile"
              >
                <Plus className="h-4 w-4" />
              </button>
              {profiles.find((p) => p.id === selectedProfileId && !p.is_builtin) && (
                <button
                  onClick={() => handleDeleteCustomProfile(selectedProfileId)}
                  className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-2.5 text-rose-300 hover:bg-rose-500/20"
                  title="Delete custom profile"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              )}
            </div>
          </label>

          {showNewProfile && (
            <div className="studio-well flex gap-2 rounded-xl p-2.5">
              <input
                value={newProfileName}
                onChange={(e) => setNewProfileName(e.target.value)}
                placeholder="New profile name..."
                className="studio-input flex-1 rounded-lg px-2.5 py-1.5 text-xs"
              />
              <button onClick={handleSaveCustomProfile} className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white">
                Save
              </button>
            </div>
          )}

          <label className="block space-y-1 text-xs">
            <span className="font-semibold text-slate-300">Editing Instructions (Natural Language Brief)</span>
            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              className="studio-input w-full rounded-xl p-2.5 text-xs"
            />
          </label>

          <div className="grid grid-cols-2 gap-3 text-xs">
            <label className="space-y-1">
              <span className="font-semibold text-slate-300">Format &amp; Export Resolution</span>
              <select value={resolution} onChange={(e) => setResolution(e.target.value as any)} className="studio-input w-full rounded-xl px-2.5 py-2">
                <option value="1080p">1080p Full HD (16:9 Full Video)</option>
                <option value="2k">2K QHD Sharp (16:9 Full Video)</option>
                <option value="shorts_1080p">Vertical Shorts 1080p (9:16 • Max 60s)</option>
                <option value="shorts_2k">Vertical Shorts 2K (9:16 • Max 60s)</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className="font-semibold text-slate-300">Max Concurrent Agents</span>
              <input
                type="number"
                min={1}
                max={6}
                value={maxConcurrent}
                onChange={(e) => setMaxConcurrent(Math.max(1, Math.min(6, Number(e.target.value) || 2)))}
                className="studio-input w-full rounded-xl px-2.5 py-2"
              />
            </label>
          </div>

          {resolution.startsWith('shorts_') && (
            <div className="rounded-xl border border-pink-500/30 bg-pink-950/20 p-3 text-xs space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-bold text-pink-200">9:16 Short Highlight Length (Max 60s)</span>
                <span className="text-[10px] text-slate-300">AI focuses only on best highlight</span>
              </div>
              <div className="grid grid-cols-4 gap-2">
                {([15, 30, 40, 60] as const).map((sec) => (
                  <button
                    key={sec}
                    type="button"
                    onClick={() => setShortDurationSec(sec)}
                    className={`rounded-lg border px-2 py-1.5 font-bold transition ${
                      shortDurationSec === sec
                        ? 'border-pink-400 bg-pink-600/30 text-white'
                        : 'border-white/10 bg-[#141923] text-slate-300'
                    }`}
                  >
                    {sec}s{sec === 60 ? ' Max' : ''}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="flex flex-wrap gap-4 text-xs text-slate-300">
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={burnSubtitles} onChange={(e) => setBurnSubtitles(e.target.checked)} />
              Burn Synchronized Subtitles
            </label>
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={preferGpu} onChange={(e) => setPreferGpu(e.target.checked)} />
              Prefer GPU Encoder (auto CPU fallback)
            </label>
          </div>

          {mode === 'manual_control' && (
            <div className="studio-well space-y-3 rounded-xl p-3.5 text-xs">
              <div className="font-bold text-indigo-300">Manual Tool & Model Pinning</div>
              <div className="grid grid-cols-2 gap-2.5">
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">Whisper Model</span>
                  <select value={selectedWhisperModel} onChange={(e) => setSelectedWhisperModel(e.target.value)} className="studio-input w-full rounded-lg px-2 py-1.5">
                    <option value="auto">Auto ({hardware?.recommendations?.whisper_model || 'small'})</option>
                    <option value="tiny">tiny</option>
                    <option value="base">base</option>
                    <option value="small">small</option>
                    <option value="medium">medium</option>
                    <option value="large-v3-turbo">large-v3-turbo</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">Scene Detection Tool</span>
                  <select
                    value={selectedTools.scene_detection || ''}
                    onChange={(e) => setSelectedTools((p) => ({ ...p, scene_detection: e.target.value }))}
                    className="studio-input w-full rounded-lg px-2 py-1.5"
                  >
                    <option value="">Auto Select</option>
                    {installedToolsList
                      .filter((t: any) => ['scenedetect', 'opencv', 'ffmpeg'].includes(t.id))
                      .map((t: any) => (
                        <option key={t.id} value={t.id}>{t.name}</option>
                      ))}
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">Gemini Free Model</span>
                  <select value={selectedGeminiModel} onChange={(e) => setSelectedGeminiModel(e.target.value)} className="studio-input w-full rounded-lg px-2 py-1.5">
                    {(modelsCat?.gemini?.models || []).map((m: any) => (
                      <option key={m.id} value={m.id}>{m.id}</option>
                    ))}
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] text-slate-400">Ollama Local Model</span>
                  <select value={selectedOllamaModel} onChange={(e) => setSelectedOllamaModel(e.target.value)} className="studio-input w-full rounded-lg px-2 py-1.5">
                    <option value="">Auto Local</option>
                    {(modelsCat?.ollama?.installed_models || []).map((m: any) => (
                      <option key={m.name} value={m.name}>{m.name} ({m.size_gb}GB)</option>
                    ))}
                  </select>
                </label>
              </div>
              <div>
                <div className="mb-1.5 font-semibold text-slate-300">Specialist Agents ({enabledAgents.length}/16 enabled)</div>
                <div className="grid max-h-44 grid-cols-2 gap-1.5 overflow-y-auto pr-1">
                  {agentsMeta.map((ag) => (
                    <label
                      key={ag.id}
                      className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/10 bg-zinc-950/60 px-2 py-1.5 text-[11px]"
                    >
                      <input
                        type="checkbox"
                        checked={enabledAgents.includes(ag.id)}
                        onChange={() => toggleAgent(ag.id)}
                      />
                      <span className="truncate text-slate-200">{ag.name.replace(' Agent', '')}</span>
                    </label>
                  ))}
                </div>
              </div>
            </div>
          )}

          <div className="flex flex-wrap gap-2 pt-1">
            {mode === 'auto_pilot' ? (
              <button
                disabled={busy}
                onClick={() => handlePlanOrRun(true)}
                className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-bold text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                <Sparkles className="h-4 w-4" /> Start Auto Pilot Production
              </button>
            ) : (
              <>
                <button
                  disabled={busy}
                  onClick={() => handlePlanOrRun(false)}
                  className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl border border-indigo-500/40 bg-indigo-500/20 px-4 py-2.5 text-xs font-bold text-indigo-200 hover:bg-indigo-500/30 disabled:opacity-50"
                >
                  <Cpu className="h-4 w-4" /> Build & Review DAG Plan
                </button>
                <button
                  disabled={busy}
                  onClick={() => handlePlanOrRun(true)}
                  className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  <Play className="h-4 w-4" /> Plan & Execute Now
                </button>
              </>
            )}
          </div>
        </div>

        {/* Right: Live DAG Workflow Graph + Logs */}
        <div className="studio-card space-y-4 rounded-2xl p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-bold text-white">
                <Activity className="h-4 w-4 text-emerald-400" /> Live DAG Workflow Visualizer
              </h3>
              <p className="text-[11px] text-slate-400">
                {activeWf
                  ? `${activeWf.id} • Mode: ${activeWf.mode} • Status: ${activeWf.status.toUpperCase()} (${Math.round(wfIsRunning ? smoothWfPct : activeWf.progress)}%)${wfIsRunning ? ` • Elapsed ${formatDuration(wfElapsedSec)}` : ''}`
                  : 'Create or select a workflow on the left to inspect dependency waves and live agent state.'}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {workflows.length > 0 && (
                <select
                  value={activeWf?.id || ''}
                  onChange={(e) => {
                    const found = workflows.find((w) => w.id === e.target.value);
                    if (found) setActiveWf(found);
                  }}
                  className="studio-input rounded-lg px-2 py-1 text-[11px]"
                >
                  {workflows.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.id} ({w.status}, {w.progress}%)
                    </option>
                  ))}
                </select>
              )}
              {activeWf?.status === 'planned' && (
                <button onClick={() => runWfAction('start', activeWf.id)} className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-bold text-white">
                  <Play className="h-3 w-3" /> Start
                </button>
              )}
              {activeWf?.status === 'waiting_for_approval' && (
                <button onClick={() => runWfAction('approve', activeWf.id)} className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1.5 text-[11px] font-bold text-white">
                  <ShieldCheck className="h-3 w-3" /> Approve & Continue
                </button>
              )}
              {activeWf?.status === 'running' && (
                <button onClick={() => runWfAction('pause', activeWf.id)} className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1.5 text-[11px] font-bold text-white">
                  <Pause className="h-3 w-3" /> Pause
                </button>
              )}
              {activeWf?.status === 'paused' && (
                <button onClick={() => runWfAction('resume', activeWf.id)} className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-[11px] font-bold text-white">
                  <Play className="h-3 w-3" /> Resume
                </button>
              )}
              {activeWf && !['completed', 'cancelled', 'failed'].includes(activeWf.status) && (
                <button onClick={() => runWfAction('cancel', activeWf.id)} className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1.5 text-[11px] font-semibold text-rose-300">
                  <Square className="h-3 w-3" /> Cancel
                </button>
              )}
              {activeWf?.project_id && (
                <button
                  onClick={() => onOpenTimeline(activeWf.project_id)}
                  className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-[11px] font-semibold text-slate-200 hover:bg-white/10"
                >
                  <Layers className="h-3 w-3 text-indigo-300" /> Open Timeline
                </button>
              )}
            </div>
          </div>

          {activeWf && (
            <>
              <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-900">
                <div
                  className={`h-full bg-gradient-to-r transition-all duration-300 ${
                    wfIsDone
                      ? 'from-emerald-500 to-teal-400'
                      : 'studio-progress-flow from-indigo-500 via-sky-400 to-emerald-400'
                  }`}
                  style={{ width: `${wfIsRunning ? smoothWfPct : activeWf.progress}%` }}
                />
              </div>

              <div className="max-h-[420px] space-y-3 overflow-y-auto pr-1">
                {NODE_WAVES.map((wave) => {
                  const waveNodes = wave.ids.map((id) => nodesById[id]).filter(Boolean);
                  if (waveNodes.length === 0) return null;
                  return (
                    <div key={wave.title} className="studio-well rounded-xl p-3">
                      <div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-slate-400">
                        {wave.title}
                      </div>
                      <div className="grid gap-2 sm:grid-cols-2">
                        {waveNodes.map((node) => (
                          <div key={node.id} className="rounded-xl border border-white/10 bg-zinc-950/75 p-2.5 text-xs">
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="truncate font-bold text-slate-100">{node.name}</div>
                                <div className="truncate text-[10px] text-slate-400">
                                  Tool: <span className="text-slate-300">{node.tool_used}</span>
                                  {node.model_used ? ` • ${node.model_used}` : ''}
                                </div>
                              </div>
                              <span
                                className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                                  STATUS_BADGE[node.status] || STATUS_BADGE.waiting
                                }`}
                              >
                                {node.status.replace(/_/g, ' ')}
                              </span>
                            </div>
                            <p className="mt-1.5 line-clamp-2 text-[11px] text-slate-300">{node.message}</p>
                            {node.error && (
                              <div className="mt-1 flex items-center gap-1 text-[10px] text-rose-400">
                                <XCircle className="h-3 w-3 shrink-0" /> {node.error}
                              </div>
                            )}
                            <div className="mt-2 flex items-center justify-between gap-2 text-[10px] text-slate-500">
                              <span>
                                {node.depends_on?.length ? `← ${node.depends_on.join(', ')}` : 'Root Node'}
                              </span>
                              {(node.status === 'failed' || node.status === 'completed') && (
                                <button
                                  onClick={() => handleRetryNode(activeWf.id, node.id)}
                                  className="inline-flex items-center gap-1 rounded bg-white/5 px-1.5 py-0.5 text-slate-300 hover:bg-white/10"
                                >
                                  <RotateCcw className="h-2.5 w-2.5" /> Retry
                                </button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="studio-well rounded-xl p-3">
                <div className="mb-1.5 flex items-center justify-between text-[10px] font-bold uppercase text-slate-400">
                  <span>Live Execution Log</span>
                  {nodesById.rendering_agent?.outputs?.output_path && (
                    <span className="inline-flex items-center gap-1 text-emerald-300">
                      <CheckCircle2 className="h-3 w-3" /> Ready in Export Center / Edited Videos
                    </span>
                  )}
                </div>
                <div className="max-h-36 space-y-1 overflow-y-auto font-mono text-[11px] text-slate-300">
                  {(activeWf.logs || []).slice().reverse().map((line, idx) => (
                    <div key={idx} className="break-words">{line}</div>
                  ))}
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
