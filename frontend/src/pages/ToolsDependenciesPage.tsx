import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  Film,
  HardDrive,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Wrench,
  XCircle,
} from 'lucide-react';
import { ToolRegistryEntry } from '../types';
import { api } from '../api/client';

interface ToolsDependenciesPageProps {
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

interface InstallTask {
  task_id: string;
  kind: 'tool' | 'whisper_model' | 'ollama_model' | 'vision_model';
  target_id: string;
  name: string;
  action: string;
  status: 'running' | 'completed' | 'failed' | 'cancelled';
  progress: number;
  stage: string;
  downloaded_mb: number;
  total_mb: number;
  elapsed_sec: number;
  logs?: string[];
  error_text?: string;
}

const CATEGORY_LABELS: Record<string, string> = {
  all: 'All Tools',
  video_processing: 'Video Processing',
  audio_speech: 'Audio & Speech',
  motion_graphics: 'Motion Graphics',
  vision_tracking: 'Vision & Tracking',
  ai_engine: 'AI Engines',
  publishing: 'Publishing & Acquisition',
};

const OLLAMA_CATALOG = [
  { id: 'qwen2.5:3b', name: 'Qwen 2.5 3B', size_mb: 1950, note: 'Fast local editing & Hindi/English planning' },
  { id: 'gemma3:4b', name: 'Gemma 3 4B', size_mb: 3300, note: 'Balanced storytelling, SEO & B-roll cues' },
  { id: 'llama3.2:3b', name: 'Llama 3.2 3B', size_mb: 2050, note: 'Lightweight fast offline reasoning' },
  { id: 'qwen2.5:7b', name: 'Qwen 2.5 7B', size_mb: 4700, note: 'High-depth offline AI studio model (8+ GB VRAM/16 GB RAM)' },
];

const AppStoreProgressRing: React.FC<{
  progress: number;
  onCancel?: () => void;
  title?: string;
}> = ({ progress, onCancel, title = 'Cancel install' }) => {
  const clamped = Math.max(0, Math.min(100, Math.round(progress)));
  const r = 14;
  const circ = 2 * Math.PI * r;
  const dashOffset = circ - (clamped / 100) * circ;

  return (
    <button
      type="button"
      onClick={onCancel}
      title={`${title} (${clamped}%)`}
      className="group relative inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-indigo-500/15 transition hover:bg-rose-500/20"
    >
      <svg className="h-9 w-9 -rotate-90" viewBox="0 0 36 36">
        <circle cx="18" cy="18" r={r} fill="none" stroke="rgba(255,255,255,0.12)" strokeWidth="3" />
        <circle
          cx="18"
          cy="18"
          r={r}
          fill="none"
          stroke="url(#appstoreRingGrad)"
          strokeWidth="3"
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={dashOffset}
          className="transition-all duration-300"
        />
        <defs>
          <linearGradient id="appstoreRingGrad" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#60a5fa" />
            <stop offset="100%" stopColor="#818cf8" />
          </linearGradient>
        </defs>
      </svg>
      <span className="absolute text-[9px] font-extrabold text-sky-200 group-hover:hidden">{clamped}%</span>
      <Square className="absolute hidden h-3 w-3 fill-rose-400 text-rose-400 group-hover:block" />
    </button>
  );
};

export const ToolsDependenciesPage: React.FC<ToolsDependenciesPageProps> = ({ onNotify }) => {
  const [toolsSnap, setToolsSnap] = useState<any>(null);
  const [modelsCat, setModelsCat] = useState<any>(null);
  const [codecsSnap, setCodecsSnap] = useState<any>(null);
  const [hardware, setHardware] = useState<any>(null);
  const [category, setCategory] = useState<string>('all');
  const [busyTool, setBusyTool] = useState<string>('');
  const [tasks, setTasks] = useState<InstallTask[]>([]);
  const [confirmModal, setConfirmModal] = useState<{
    kind: 'tool' | 'whisper_model' | 'ollama_model' | 'vision_model';
    target_id: string;
    name: string;
    license?: string;
    methodLabel: string;
    detail?: string;
    action: 'install' | 'update' | 'repair' | 'uninstall';
  } | null>(null);

  const loadAll = async (refresh = false) => {
    await Promise.all([
      api.controlTools(refresh).then(setToolsSnap).catch((e: any) => onNotify(e.message, 'err')),
      api.controlHardware(refresh).then(setHardware).catch((e: any) => onNotify(e.message, 'err')),
      api.controlModels(refresh).then(setModelsCat).catch(() => {}),
      api.controlCodecs(refresh).then(setCodecsSnap).catch(() => {}),
      api.controlInstallTasks().then((r) => setTasks(r.tasks || [])).catch(() => {}),
    ]);
  };

  useEffect(() => {
    loadAll(false);
  }, []);

  const hasActiveTasks = useMemo(() => tasks.some((t) => t.status === 'running'), [tasks]);

  useEffect(() => {
    if (!hasActiveTasks) return;
    const prevRunning = new Set(tasks.filter((t) => t.status === 'running').map((t) => t.task_id));
    const timer = window.setInterval(async () => {
      try {
        const res = await api.controlInstallTasks();
        const nextList: InstallTask[] = res.tasks || [];
        setTasks(nextList);

        let finishedAny = false;
        for (const t of nextList) {
          if (prevRunning.has(t.task_id) && t.status !== 'running') {
            finishedAny = true;
            if (t.status === 'completed') onNotify(`${t.name}: ${t.stage || 'Installed cleanly!'}`);
            else if (t.status === 'failed') onNotify(`${t.name} failed: ${t.error_text || t.stage}`, 'err');
          }
        }
        if (finishedAny) {
          loadAll(true);
        }
      } catch {
        // ignore transient polling errors
      }
    }, 500);
    return () => window.clearInterval(timer);
  }, [hasActiveTasks, tasks.length]);

  const filteredTools: ToolRegistryEntry[] = useMemo(() => {
    const list: ToolRegistryEntry[] = toolsSnap?.tools || [];
    if (category === 'all') return list;
    return list.filter((t) => t.category === category);
  }, [toolsSnap, category]);

  const taskFor = (kind: InstallTask['kind'], targetId: string): InstallTask | undefined =>
    tasks.find((t) => t.kind === kind && t.target_id === targetId);

  const handleVerifyTool = async (tool: ToolRegistryEntry) => {
    setBusyTool(tool.id);
    try {
      const res = await api.controlToolAction(tool.id, 'verify', false);
      onNotify(res.message);
      await loadAll(false);
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setBusyTool('');
    }
  };

  const handleExecuteConfirmedAction = async () => {
    if (!confirmModal) return;
    const req = confirmModal;
    setConfirmModal(null);
    try {
      const task = await api.controlInstallStart({
        kind: req.kind,
        target_id: req.target_id,
        action: req.action,
        explicit_confirm: true,
      });
      setTasks((prev) => [task, ...prev.filter((x) => x.task_id !== task.task_id)]);
      onNotify(`Started ${req.action} for ${req.name}...`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleCancelTask = async (taskId: string) => {
    try {
      await api.controlInstallCancel(taskId);
      const res = await api.controlInstallTasks();
      setTasks(res.tasks || []);
      onNotify('Installation cancelled.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const activeRunningTasks = tasks.filter((t) => t.status === 'running');
  const installedOllamaNames = new Set((modelsCat?.ollama?.installed_models || []).map((m: any) => String(m.name)));
  const installedWhisperCount = (modelsCat?.whisper?.models || []).filter((m: any) => m.installed).length;

  return (
    <div className="space-y-5">
      {/* Header & Summary */}
      <div className="studio-card rounded-2xl p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-3xl">
            <div className="inline-flex items-center gap-2 rounded-full border border-amber-400/30 bg-amber-500/15 px-3 py-1 text-[11px] font-bold uppercase tracking-wider text-amber-300">
              <Wrench className="h-3.5 w-3.5" /> App-Store Package, Codec &amp; AI Model Manager
            </div>
            <h2 className="mt-2 text-2xl font-extrabold text-white">Tools, Codecs &amp; AI Models</h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-400">
              Install tools, GPU/CPU video codecs, Whisper speech models, and local Ollama AI models with real live progress (% &amp; MB downloaded).
              Sabhi downloads aapki confirmation ke baad background mein cleanly chalte hain.
            </p>
          </div>
          <button
            onClick={() => loadAll(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-xs font-semibold text-slate-200 hover:bg-white/10"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Re-Probe Environment
          </button>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-4">
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Tracked Tools</div>
            <div className="mt-1 text-xl font-extrabold text-white">{toolsSnap?.total ?? '--'}</div>
          </div>
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Installed Tools</div>
            <div className="mt-1 text-xl font-extrabold text-emerald-300">{toolsSnap?.installed_count ?? '--'}</div>
          </div>
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">Ready Codecs</div>
            <div className="mt-1 text-xl font-extrabold text-sky-300">
              {codecsSnap ? `${codecsSnap.ready_count}/${codecsSnap.total}` : '--'}
            </div>
          </div>
          <div className="studio-well rounded-xl p-3 text-xs">
            <div className="text-[10px] font-bold uppercase text-slate-500">AI Models Ready</div>
            <div className="mt-1 text-xl font-extrabold text-indigo-300">
              {installedWhisperCount + installedOllamaNames.size}
            </div>
          </div>
        </div>
      </div>

      {/* Live App-Store Active Downloads Queue */}
      {activeRunningTasks.length > 0 && (
        <div className="studio-card space-y-3 rounded-2xl border border-indigo-500/35 bg-[#111625] p-5 text-xs">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
              Active Installations ({activeRunningTasks.length})
            </div>
            <span className="text-[11px] text-slate-400">App Store background installer</span>
          </div>
          <div className="space-y-2.5">
            {activeRunningTasks.map((t) => (
              <div key={t.task_id} className="studio-well rounded-xl border border-white/10 p-3.5">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-3">
                    <AppStoreProgressRing progress={t.progress} onCancel={() => handleCancelTask(t.task_id)} />
                    <div className="min-w-0">
                      <div className="truncate text-xs font-bold text-white">{t.name}</div>
                      <div className="truncate text-[11px] text-sky-300">{t.stage}</div>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-3">
                    <div className="text-right font-mono text-[11px] text-slate-300">
                      <div className="font-bold text-white">{Math.round(t.progress)}%</div>
                      <div className="text-[10px] text-slate-400">
                        {t.total_mb > 0
                          ? `${t.downloaded_mb.toFixed(1)} / ${t.total_mb.toFixed(0)} MB`
                          : t.downloaded_mb > 0
                            ? `${t.downloaded_mb.toFixed(1)} MB`
                            : `${Math.round(t.elapsed_sec)}s`}
                      </div>
                    </div>
                    <button
                      onClick={() => handleCancelTask(t.task_id)}
                      className="rounded-lg border border-rose-500/30 bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/25"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
                <div className="mt-2 h-2 overflow-hidden rounded-full bg-white/10">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-sky-400 via-blue-500 to-indigo-500 transition-all duration-300"
                    style={{ width: `${Math.max(4, Math.min(100, t.progress))}%` }}
                  />
                </div>
                {t.logs && t.logs.length > 0 && (
                  <div className="mt-1.5 truncate font-mono text-[10px] text-slate-500">{t.logs[t.logs.length - 1]}</div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Video & Audio Codecs Readiness */}
      <div className="studio-card space-y-3 rounded-2xl p-5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-2 text-sm font-bold text-white">
            <Film className="h-4 w-4 text-sky-400" /> Video &amp; Audio Codecs Engine
          </h3>
          {!codecsSnap?.ffmpeg_ready && (
            <button
              onClick={() =>
                setConfirmModal({
                  kind: 'tool',
                  target_id: 'ffmpeg',
                  name: 'FFmpeg Codec Suite',
                  methodLabel: 'winget',
                  detail: 'Installs H.264, HEVC, AV1, VP9, ProRes & AAC codecs',
                  action: 'install',
                })
              }
              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3 py-1.5 text-[11px] font-bold text-white hover:bg-indigo-500"
            >
              <Download className="h-3.5 w-3.5" /> Install Codec Suite
            </button>
          )}
        </div>
        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {(codecsSnap?.codecs || []).map((c: any) => (
            <div key={c.id} className="studio-well flex flex-col justify-between gap-2 rounded-xl p-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-bold text-slate-100">{c.name}</div>
                  <div className="text-[10px] text-slate-400">{c.recommended_usage}</div>
                </div>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                    c.ready ? 'bg-emerald-500/20 text-emerald-300' : 'bg-rose-500/20 text-rose-300'
                  }`}
                >
                  {c.ready ? (c.hardware_accelerated ? 'HW + SW Ready' : 'Ready') : 'Missing'}
                </span>
              </div>
              <div className="flex flex-wrap gap-1">
                {(c.encoders || []).map((enc: string) => (
                  <span key={enc} className="rounded bg-black/35 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    {enc}
                  </span>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Hardware & AI Models Store */}
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="studio-card space-y-3 rounded-2xl p-5 text-xs">
          <h3 className="flex items-center gap-2 text-sm font-bold text-white">
            <Cpu className="h-4 w-4 text-sky-400" /> Hardware Detection &amp; Whisper STT Models
          </h3>
          <div className="studio-well grid grid-cols-2 gap-3 rounded-xl p-3.5">
            <div>
              <span className="text-slate-400">CPU &amp; Encoder</span>
              <div className="truncate font-bold text-slate-100">{hardware?.cpu?.name || '--'}</div>
              <div className="text-[11px] text-emerald-300">
                {hardware?.recommendations?.proxy_resolution} • {hardware?.recommendations?.render_settings?.encoder}
              </div>
            </div>
            <div>
              <span className="text-slate-400">RAM &amp; Free Disk</span>
              <div className="font-bold text-slate-100">
                {hardware?.ram?.available_gb} / {hardware?.ram?.total_gb} GB RAM
              </div>
              <div className="flex items-center gap-1 text-[11px] text-slate-400">
                <HardDrive className="h-3 w-3" /> {hardware?.disk?.free_gb} GB free
              </div>
            </div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between text-[11px] font-bold uppercase tracking-wide text-slate-400">
              <span>Faster-Whisper Speech-to-Text Models</span>
              <span className="text-indigo-300">Recommended: {modelsCat?.whisper?.recommended || 'small'}</span>
            </div>
            <div className="space-y-2">
              {(modelsCat?.whisper?.models || []).map((wm: any) => {
                const t = taskFor('whisper_model', wm.id);
                const running = t?.status === 'running';
                return (
                  <div key={wm.id} className="studio-well rounded-xl p-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="font-bold text-white">Whisper {wm.id}</span>
                          <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px] text-slate-400">~{wm.size_mb} MB</span>
                          {wm.recommended && (
                            <span className="rounded bg-indigo-500/25 px-1.5 py-0.5 text-[10px] font-bold text-indigo-200">
                              Recommended
                            </span>
                          )}
                        </div>
                        <div className="text-[10px] text-slate-400">{wm.note}</div>
                      </div>
                      {running ? (
                        <AppStoreProgressRing progress={t.progress} onCancel={() => handleCancelTask(t.task_id)} />
                      ) : wm.installed ? (
                        <div className="flex items-center gap-1.5">
                          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/20 px-2.5 py-1 text-[10px] font-bold text-emerald-300">
                            <CheckCircle2 className="h-3 w-3" /> Installed {wm.disk_mb ? `(${wm.disk_mb} MB)` : ''}
                          </span>
                          <button
                            onClick={() =>
                              setConfirmModal({
                                kind: 'whisper_model',
                                target_id: wm.id,
                                name: `Whisper ${wm.id}`,
                                methodLabel: 'local model cache',
                                action: 'uninstall',
                              })
                            }
                            className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
                            title="Delete cached model"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ) : (
                        <button
                          onClick={() =>
                            setConfirmModal({
                              kind: 'whisper_model',
                              target_id: wm.id,
                              name: `Whisper ${wm.id} Speech Model`,
                              methodLabel: 'HuggingFace Faster-Whisper',
                              detail: `~${wm.size_mb} MB download to local Models folder`,
                              action: 'install',
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-full bg-indigo-600 px-3.5 py-1.5 text-[11px] font-bold text-white hover:bg-indigo-500"
                        >
                          <Download className="h-3 w-3" /> Get
                        </button>
                      )}
                    </div>
                    {running && t && (
                      <div className="mt-2">
                        <div className="mb-1 flex justify-between text-[10px] text-sky-300">
                          <span>{t.stage}</span>
                          <span className="font-mono">{Math.round(t.progress)}%</span>
                        </div>
                        <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                          <div className="h-full rounded-full bg-sky-400 transition-all duration-300" style={{ width: `${Math.max(4, t.progress)}%` }} />
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        <div className="studio-card space-y-3 rounded-2xl p-5 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm font-bold text-white">
              <Sparkles className="h-4 w-4 text-emerald-400" /> AI Reasoning &amp; Offline Ollama Store
            </h3>
            <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[10px] font-bold text-emerald-300">
              {modelsCat?.active_reasoning_engine || '--'}
            </span>
          </div>
          <div className="studio-well rounded-xl p-3 text-[11px] text-slate-300">
            Fallback Chain: Gemini Free Tier &rarr; Local Ollama (<code className="rounded bg-black/40 px-1 py-0.5 text-slate-200">127.0.0.1:11434</code>) &rarr; Deterministic Rules.
            {!modelsCat?.ollama?.cli_installed && (
              <div className="mt-2 flex items-center justify-between gap-2 rounded-lg bg-amber-500/10 px-2.5 py-1.5 text-amber-200">
                <span>Offline LLM models ke liye pehle Ollama install karein.</span>
                <button
                  onClick={() =>
                    setConfirmModal({
                      kind: 'tool',
                      target_id: 'ollama',
                      name: 'Ollama Local LLM Runtime',
                      methodLabel: 'winget / official installer',
                      action: 'install',
                    })
                  }
                  className="shrink-0 rounded-lg bg-amber-500/25 px-2.5 py-1 font-bold text-amber-100 hover:bg-amber-500/35"
                >
                  Install Ollama
                </button>
              </div>
            )}
          </div>

          <div className="space-y-2">
            <div className="text-[11px] font-bold uppercase tracking-wide text-slate-400">Local Ollama Models</div>
            {OLLAMA_CATALOG.map((om) => {
              const isInstalled = installedOllamaNames.has(om.id);
              const t = taskFor('ollama_model', om.id);
              const running = t?.status === 'running';
              return (
                <div key={om.id} className="studio-well rounded-xl p-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="font-bold text-white">{om.name}</span>
                        <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px] text-slate-400">
                          ~{(om.size_mb / 1024).toFixed(1)} GB
                        </span>
                      </div>
                      <div className="text-[10px] text-slate-400">{om.note}</div>
                    </div>
                    {running ? (
                      <AppStoreProgressRing progress={t.progress} onCancel={() => handleCancelTask(t.task_id)} />
                    ) : isInstalled ? (
                      <div className="flex items-center gap-1.5">
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/20 px-2.5 py-1 text-[10px] font-bold text-emerald-300">
                          <CheckCircle2 className="h-3 w-3" /> Ready
                        </span>
                        <button
                          onClick={() =>
                            setConfirmModal({
                              kind: 'ollama_model',
                              target_id: om.id,
                              name: om.name,
                              methodLabel: 'Ollama local store',
                              action: 'uninstall',
                            })
                          }
                          className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
                          title="Delete Ollama model"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ) : (
                      <button
                        disabled={!modelsCat?.ollama?.cli_installed}
                        onClick={() =>
                          setConfirmModal({
                            kind: 'ollama_model',
                            target_id: om.id,
                            name: om.name,
                            methodLabel: 'Ollama pull',
                            detail: `~${(om.size_mb / 1024).toFixed(1)} GB open-weight LLM`,
                            action: 'install',
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-full bg-indigo-600 px-3.5 py-1.5 text-[11px] font-bold text-white hover:bg-indigo-500 disabled:opacity-40"
                      >
                        <Download className="h-3 w-3" /> Get
                      </button>
                    )}
                  </div>
                  {running && t && (
                    <div className="mt-2">
                      <div className="mb-1 flex justify-between text-[10px] text-sky-300">
                        <span>{t.stage}</span>
                        <span className="font-mono">{Math.round(t.progress)}%</span>
                      </div>
                      <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                        <div className="h-full rounded-full bg-indigo-400 transition-all duration-300" style={{ width: `${Math.max(4, t.progress)}%` }} />
                      </div>
                    </div>
                  )}
                  {!running && t?.status === 'failed' && (
                    <div className="mt-1.5 text-[10px] text-rose-300">{t.error_text || t.stage}</div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* Tool Registry Filter Tabs */}
      <div className="flex flex-wrap gap-2">
        {Object.entries(CATEGORY_LABELS).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setCategory(key)}
            className={`rounded-xl px-3.5 py-2 text-xs font-semibold transition-all ${
              category === key
                ? 'bg-indigo-600 text-white shadow'
                : 'border border-white/10 bg-zinc-900/70 text-slate-300 hover:bg-zinc-800'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Tool Cards (App-Store Experience) */}
      <div className="grid gap-3 md:grid-cols-2">
        {filteredTools.map((tool) => {
          const t = taskFor('tool', tool.id);
          const isRunning = t?.status === 'running';
          const isFailed = t?.status === 'failed';
          const isManual = tool.install_method === 'manual_download';

          return (
            <div
              key={tool.id}
              className={`studio-card flex flex-col justify-between gap-3 rounded-2xl border p-4 text-xs transition ${
                isRunning ? 'border-indigo-500/50 bg-[#121829]' : 'border-white/10'
              }`}
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-bold text-white">{tool.name}</span>
                      <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px] text-slate-400">
                        {tool.license_spdx}
                      </span>
                    </div>
                    <div className="mt-0.5 text-[11px] text-slate-400">
                      {tool.version ? `v${tool.version}` : 'Not installed'} • {CATEGORY_LABELS[tool.category] || tool.category}
                    </div>
                  </div>

                  {isRunning && t ? (
                    <AppStoreProgressRing progress={t.progress} onCancel={() => handleCancelTask(t.task_id)} />
                  ) : tool.health === 'healthy' ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[10px] font-bold text-emerald-300">
                      <CheckCircle2 className="h-3 w-3" /> Installed
                    </span>
                  ) : tool.health === 'needs_setup' ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/20 px-2.5 py-0.5 text-[10px] font-bold text-amber-300">
                      <AlertTriangle className="h-3 w-3" /> Needs Setup
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full bg-slate-700/60 px-2.5 py-0.5 text-[10px] font-bold text-slate-300">
                      Not Installed
                    </span>
                  )}
                </div>

                <p className="mt-2 text-[11px] leading-relaxed text-slate-300">{tool.notes}</p>

                {isRunning && t && (
                  <div className="mt-3 rounded-xl bg-black/35 p-2.5">
                    <div className="mb-1 flex items-center justify-between gap-2 text-[11px]">
                      <span className="truncate font-semibold text-sky-300">{t.stage}</span>
                      <span className="shrink-0 font-mono font-bold text-white">
                        {Math.round(t.progress)}%
                        {t.total_mb > 0 ? ` (${t.downloaded_mb}/${t.total_mb} MB)` : ''}
                      </span>
                    </div>
                    <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-sky-400 to-indigo-500 transition-all duration-300"
                        style={{ width: `${Math.max(4, Math.min(100, t.progress))}%` }}
                      />
                    </div>
                  </div>
                )}

                {!isRunning && isFailed && t && (
                  <div className="mt-2.5 flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 p-2.5 text-[11px] text-rose-200">
                    <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                    <div className="min-w-0 flex-1 break-words">{t.error_text || t.stage}</div>
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-2.5">
                <a
                  href={tool.docs_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[11px] text-indigo-300 hover:text-indigo-200"
                >
                  Official Docs <ExternalLink className="h-3 w-3" />
                </a>

                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    disabled={busyTool === tool.id || isRunning}
                    onClick={() => handleVerifyTool(tool)}
                    className="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-50"
                  >
                    Verify
                  </button>
                  {!tool.installed && tool.install_method !== 'builtin' && !isManual && (
                    <button
                      disabled={busyTool === tool.id || isRunning}
                      onClick={() =>
                        setConfirmModal({
                          kind: 'tool',
                          target_id: tool.id,
                          name: tool.name,
                          license: tool.license_spdx,
                          methodLabel: tool.install_method,
                          detail: tool.pip_package || tool.winget_id || undefined,
                          action: 'install',
                        })
                      }
                      className="inline-flex items-center gap-1 rounded-full bg-indigo-600 px-3.5 py-1 text-[11px] font-bold text-white hover:bg-indigo-500 disabled:opacity-50"
                    >
                      <Download className="h-3 w-3" /> {isFailed ? 'Retry' : 'Get / Install'}
                    </button>
                  )}
                  {!tool.installed && isManual && (
                    <a
                      href={tool.docs_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25"
                    >
                      Manual Download <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                  {tool.installed && tool.install_method !== 'builtin' && !isManual && (
                    <>
                      <button
                        disabled={busyTool === tool.id || isRunning}
                        onClick={() =>
                          setConfirmModal({
                            kind: 'tool',
                            target_id: tool.id,
                            name: tool.name,
                            license: tool.license_spdx,
                            methodLabel: tool.install_method,
                            detail: tool.pip_package || tool.winget_id || undefined,
                            action: 'update',
                          })
                        }
                        className="rounded-lg border border-sky-500/30 bg-sky-500/15 px-2.5 py-1 text-[11px] font-semibold text-sky-300 hover:bg-sky-500/25 disabled:opacity-50"
                      >
                        Update
                      </button>
                      <button
                        disabled={busyTool === tool.id || isRunning}
                        onClick={() =>
                          setConfirmModal({
                            kind: 'tool',
                            target_id: tool.id,
                            name: tool.name,
                            license: tool.license_spdx,
                            methodLabel: tool.install_method,
                            detail: tool.pip_package || tool.winget_id || undefined,
                            action: 'repair',
                          })
                        }
                        className="rounded-lg border border-amber-500/30 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-300 hover:bg-amber-500/25 disabled:opacity-50"
                      >
                        Repair
                      </button>
                      {!tool.core_protected && (
                        <button
                          disabled={busyTool === tool.id || isRunning}
                          onClick={() =>
                            setConfirmModal({
                              kind: 'tool',
                              target_id: tool.id,
                              name: tool.name,
                              license: tool.license_spdx,
                              methodLabel: tool.install_method,
                              action: 'uninstall',
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[11px] font-semibold text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
                        >
                          <Trash2 className="h-3 w-3" /> Uninstall
                        </button>
                      )}
                    </>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Explicit Confirmation Modal for App-Store Installs */}
      {confirmModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
          <div className="studio-card w-full max-w-md space-y-4 rounded-2xl p-6 text-xs">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <ShieldAlert className="h-5 w-5 text-amber-400" /> Confirm Installation Action
            </div>
            <p className="leading-relaxed text-slate-300">
              You are about to run <span className="font-bold uppercase text-white">{confirmModal.action}</span> for{' '}
              <span className="font-bold text-indigo-300">{confirmModal.name}</span>
              {confirmModal.license ? ` (${confirmModal.license})` : ''} via{' '}
              <code className="rounded bg-white/10 px-1.5 py-0.5 text-amber-200">{confirmModal.methodLabel}</code>.
              {confirmModal.detail && (
                <>
                  {' '}
                  <span className="block pt-1 text-[11px] text-slate-400">{confirmModal.detail}</span>
                </>
              )}
            </p>
            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setConfirmModal(null)}
                className="rounded-xl border border-white/10 bg-white/5 px-4 py-2 font-semibold text-slate-300 hover:bg-white/10"
              >
                Cancel
              </button>
              <button
                onClick={handleExecuteConfirmedAction}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 font-bold text-white hover:bg-indigo-500"
              >
                <ShieldCheck className="h-4 w-4" /> Confirm &amp; Start Install
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
