import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  ChevronDown,
  CircleDot,
  Download,
  FolderSearch,
  Layers,
  Loader2,
  Play,
  Power,
  Radio,
  RefreshCw,
  Scissors,
  Sliders,
  Square,
  UploadCloud,
  Wifi,
  WifiOff,
  X,
  Zap,
} from 'lucide-react';
import { JobRecord, VideoRecord } from '../types';
import { api, formatDuration } from '../api/client';
import { JobProgressBanner } from '../components/JobProgressBanner';

interface ObsLivePageProps {
  videos: VideoRecord[];
  onRefreshLibrary: () => Promise<void>;
  onEditVideo: (v: VideoRecord) => void;
  onPreviewVideo: (v: VideoRecord) => void;
  onUploadVideo: (v: VideoRecord) => void;
  onOpenWorkspaceSetup?: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const SUBTITLE_TEMPLATES = [
  { id: 'fintalks_glow', label: 'FinTalks Glow (Neon Yellow)' },
  { id: 'highlight', label: 'Viral Highlight Pop' },
  { id: 'word_pop', label: 'Dynamic Word Pop' },
  { id: 'punchy', label: 'Punchy Bold Shorts' },
  { id: 'studio', label: 'Clean Studio' },
  { id: 'minimal', label: 'Minimal Lower-Third' },
];

export const ObsLivePage: React.FC<ObsLivePageProps> = ({
  videos,
  onRefreshLibrary,
  onEditVideo,
  onPreviewVideo,
  onUploadVideo,
  onOpenWorkspaceSetup,
  onNotify,
}) => {
  const [status, setStatus] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);

  const [host, setHost] = useState('127.0.0.1');
  const [port, setPort] = useState(4455);
  const [password, setPassword] = useState('');

  const [watchFolder, setWatchFolder] = useState('');
  const [autoShortsEnabled, setAutoShortsEnabled] = useState(false);
  const [durationPreset, setDurationPreset] = useState<15 | 30 | 45 | 60>(30);
  const [captureWindowSec, setCaptureWindowSec] = useState(45);
  const [subtitleTemplate, setSubtitleTemplate] = useState('fintalks_glow');
  const [faceTracking, setFaceTracking] = useState(true);
  const [zoomAnimation, setZoomAnimation] = useState(true);
  const [clipTitle, setClipTitle] = useState('');

  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);
  const [hydrated, setHydrated] = useState(false);
  const [setupTask, setSetupTask] = useState<any>(null);
  const [setupStarting, setSetupStarting] = useState(false);
  const [confirmInstallOpen, setConfirmInstallOpen] = useState(false);
  const [restartPromptOpen, setRestartPromptOpen] = useState(false);
  const [showManualWs, setShowManualWs] = useState(false);

  const syncFromStatus = (st: any, hydrateInputs = false) => {
    setStatus(st);
    if (st?.setup_task) {
      setSetupTask((prev: any) => {
        if (!prev || prev.task_id === st.setup_task.task_id || st.setup_task.status === 'running') {
          return st.setup_task;
        }
        return prev;
      });
    }
    if (hydrateInputs && st?.settings) {
      setHost(st.settings.host || '127.0.0.1');
      setPort(Number(st.settings.port || 4455));
      setWatchFolder(st.settings.watch_folder || st.record_directory || st.detected_record_dir || '');
      setAutoShortsEnabled(Boolean(st.settings.auto_shorts_enabled));
      setDurationPreset(([15, 30, 45, 60].includes(st.settings.duration_preset) ? st.settings.duration_preset : 30) as 15 | 30 | 45 | 60);
      setCaptureWindowSec(Number(st.settings.capture_window_sec || 45));
      setSubtitleTemplate(st.settings.subtitle_template || 'fintalks_glow');
      setFaceTracking(st.settings.face_tracking ?? true);
      setZoomAnimation(st.settings.zoom_animation ?? true);
      setHydrated(true);
    } else if (!watchFolder && (st?.record_directory || st?.detected_record_dir)) {
      setWatchFolder(st.record_directory || st.detected_record_dir);
    }
  };

  const loadStatus = async (probe = true, hydrateInputs = false) => {
    setLoading(true);
    try {
      const st = await api.obsStatus(probe);
      syncFromStatus(st, hydrateInputs || !hydrated);
      return st;
    } catch (e: any) {
      onNotify(e.message, 'err');
      return null;
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadStatus(true, true);
    const id = window.setInterval(() => {
      api.obsStatus(true).then((st) => syncFromStatus(st, false)).catch(() => {});
    }, 5000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!activeJob?.id) return;
    if (activeJob.status === 'completed' || activeJob.status === 'failed' || activeJob.status === 'cancelled') {
      return;
    }
    const id = window.setInterval(async () => {
      try {
        const cur = await api.getJob(activeJob.id);
        setActiveJob(cur);
        if (cur.status === 'completed') {
          window.clearInterval(id);
          await loadStatus(true, false);
          await onRefreshLibrary();
          onNotify('9:16 Short created from OBS live capture!');
        } else if (cur.status === 'failed' || cur.status === 'cancelled') {
          window.clearInterval(id);
          await loadStatus(false, false);
          onNotify(cur.error_text || 'OBS Short capture failed.', 'err');
        }
      } catch {
        // ignore transient poll error
      }
    }, 1500);
    return () => window.clearInterval(id);
  }, [activeJob?.id, activeJob?.status]);

  useEffect(() => {
    if (!setupTask?.task_id || setupTask.status !== 'running') return;
    const id = window.setInterval(async () => {
      try {
        const cur = await api.obsAutoSetupStatus(setupTask.task_id);
        setSetupTask(cur);
        if (cur.status === 'completed') {
          window.clearInterval(id);
          setRestartPromptOpen(false);
          await loadStatus(true, true);
          onNotify(cur.stage || 'OBS Studio opened & auto-linked!');
        } else if (cur.status === 'failed') {
          window.clearInterval(id);
          await loadStatus(true, false);
          if (String(cur.error_text || '').toLowerCase().includes('websocket') && String(cur.error_text || '').toLowerCase().includes('restart')) {
            setRestartPromptOpen(true);
          }
          onNotify(cur.error_text || 'OBS auto-setup could not finish.', 'err');
        }
      } catch {
        // ignore transient poll error
      }
    }, 600);
    return () => window.clearInterval(id);
  }, [setupTask?.task_id, setupTask?.status]);

  const handleOneClickAutoSetup = async (opts?: { explicitConfirmInstall?: boolean; restartIfWsDisabled?: boolean }) => {
    if (status?.local_bridge_required) {
      onNotify('Pehle apna Local PC Engine link karein taaki OBS Studio aapke PC par chal sake.', 'err');
      onOpenWorkspaceSetup?.();
      return;
    }
    if (status && status.obs_installed === false && !opts?.explicitConfirmInstall) {
      setConfirmInstallOpen(true);
      return;
    }
    setSetupStarting(true);
    setConfirmInstallOpen(false);
    setRestartPromptOpen(false);
    try {
      const task = await api.obsAutoSetup({
        explicit_confirm_install: Boolean(opts?.explicitConfirmInstall),
        enable_auto_shorts: true,
        duration_preset: durationPreset,
        restart_if_ws_disabled: Boolean(opts?.restartIfWsDisabled),
      });
      setSetupTask(task);
      onNotify(status?.obs_installed === false ? 'Installing & setting up OBS Studio...' : 'Opening & linking OBS Studio...');
    } catch (e: any) {
      const msg = String(e?.message || 'OBS auto-setup failed.');
      if (msg.toLowerCase().includes('install') && msg.toLowerCase().includes('confirm')) {
        setConfirmInstallOpen(true);
      } else {
        onNotify(msg, 'err');
      }
    } finally {
      setSetupStarting(false);
    }
  };

  const handleConnect = async () => {
    setConnecting(true);
    try {
      const st = await api.obsConnect({
        host: host.trim() || '127.0.0.1',
        port: Number(port) || 4455,
        password: password || undefined,
      });
      syncFromStatus(st, true);
      setPassword('');
      onNotify(`Connected to OBS Studio (${st.obs_version || 'WebSocket v5'})!`);
    } catch (e: any) {
      onNotify(e.message || 'Could not connect to OBS WebSocket.', 'err');
    } finally {
      setConnecting(false);
    }
  };

  const handleDisconnect = async () => {
    try {
      const st = await api.obsDisconnect();
      syncFromStatus(st, false);
      onNotify('Disconnected OBS auto-connect.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleControl = async (action: string, scene_name?: string) => {
    try {
      const res = await api.obsControl(action, scene_name);
      if (res?.status) syncFromStatus(res.status, false);
      onNotify(`OBS action executed: ${scene_name ? `Scene → ${scene_name}` : action.replace('_', ' ')}`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleSaveSettings = async (overrideAuto?: boolean) => {
    setSavingSettings(true);
    try {
      const nextAuto = typeof overrideAuto === 'boolean' ? overrideAuto : autoShortsEnabled;
      const st = await api.obsUpdateSettings({
        host: host.trim() || '127.0.0.1',
        port: Number(port) || 4455,
        ...(password ? { password } : {}),
        watch_folder: watchFolder.trim(),
        auto_shorts_enabled: nextAuto,
        duration_preset: durationPreset,
        subtitle_template: subtitleTemplate,
        capture_window_sec: Number(captureWindowSec) || 45,
        face_tracking: faceTracking,
        zoom_animation: zoomAnimation,
      });
      syncFromStatus(st, false);
      onNotify(nextAuto ? 'OBS Watch Folder & Auto-Shorts Watcher enabled!' : 'Saved OBS Auto-Shorts preferences.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setSavingSettings(false);
    }
  };

  const handleCaptureShort = async () => {
    setCapturing(true);
    try {
      // Persist latest Short generation preferences before triggering capture
      await api.obsUpdateSettings({
        watch_folder: watchFolder.trim(),
        duration_preset: durationPreset,
        subtitle_template: subtitleTemplate,
        capture_window_sec: Number(captureWindowSec) || 45,
        face_tracking: faceTracking,
        zoom_animation: zoomAnimation,
      });
      const res = await api.obsCaptureShort({
        duration_sec: Number(captureWindowSec) || 45,
        title: clipTitle.trim(),
        sync_render: false,
      });
      setClipTitle('');
      if (res?.job) setActiveJob(res.job);
      await loadStatus(false, false);
      onNotify('Extracting latest OBS live slice → building 9:16 Short...');
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setCapturing(false);
    }
  };

  const handleScanWatchFolder = async (processNewest: boolean) => {
    try {
      await api.obsUpdateSettings({ watch_folder: watchFolder.trim() });
      const res = await api.obsScanFolder(processNewest);
      await loadStatus(false, false);
      if (processNewest && res.triggered > 0) {
        onNotify('Triggered 9:16 Short from newest OBS recording in Watch Folder!');
      } else {
        onNotify(`Found ${res.files?.length || 0} video(s) in Watch Folder (${res.triggered || 0} processed).`);
      }
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const captures: any[] = status?.captures || [];
  const connected = Boolean(status?.connected);

  return (
    <div className="space-y-6">
      {/* Top OBS Status & Instant Live Capture Banner */}
      <div className="studio-card rounded-2xl p-6 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2.5 text-xl font-bold text-white">
              <Radio className="h-5 w-5 text-rose-400" /> OBS Studio Live Bridge &amp; Auto-Shorts
            </h1>
            <p className="mt-1 text-slate-400">
              Ek click me OBS Studio install, open aur link karein — live streams, Replay Buffer ya recordings se seedha 9:16 Shorts banayein.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {status && (
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 font-bold ${
                  status.obs_installed ? 'bg-indigo-500/20 text-indigo-200' : 'bg-amber-500/20 text-amber-200'
                }`}
              >
                {status.obs_installed ? <CheckCircle2 className="h-3.5 w-3.5" /> : <Download className="h-3.5 w-3.5" />}
                {status.obs_installed ? 'OBS Installed' : 'OBS Not Installed'}
              </span>
            )}
            {status?.obs_installed && (
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 font-bold ${
                  status.obs_running ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/5 text-slate-300'
                }`}
              >
                <Power className="h-3.5 w-3.5" />
                {status.obs_running ? 'App Running' : 'App Closed'}
              </span>
            )}
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 font-bold ${
                connected ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/5 text-slate-400'
              }`}
            >
              {connected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
              {connected ? `OBS Connected ${status?.obs_version ? `(${status.obs_version})` : ''}` : 'OBS Offline'}
            </span>
            {status?.streaming && (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-rose-500/20 px-3 py-1 font-bold text-rose-300">
                <CircleDot className="h-3 w-3 animate-pulse" /> LIVE {status.stream_timecode || ''}
              </span>
            )}
            {status?.recording && (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-red-500/20 px-3 py-1 font-bold text-red-300">
                <Camera className="h-3 w-3" /> REC {status.record_timecode || ''}
              </span>
            )}
            {status?.replay_buffer_active && (
              <span className="rounded-full bg-indigo-500/20 px-3 py-1 font-bold text-indigo-200">
                Replay Buffer Ready
              </span>
            )}
            {status?.watcher_running && (
              <span className="rounded-full bg-amber-500/20 px-3 py-1 font-bold text-amber-200">
                Folder Watcher Active
              </span>
            )}
            {!connected && (
              <button
                onClick={() => handleOneClickAutoSetup()}
                disabled={setupStarting || setupTask?.status === 'running'}
                className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-600 via-teal-600 to-indigo-600 px-4 py-2 font-bold text-white shadow-lg transition hover:brightness-110 disabled:opacity-50"
              >
                {setupStarting || setupTask?.status === 'running' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : status?.obs_installed === false ? (
                  <Download className="h-3.5 w-3.5" />
                ) : (
                  <Power className="h-3.5 w-3.5" />
                )}
                {status?.obs_installed === false ? 'Install, Open & Auto-Link OBS' : 'Open & Auto-Link OBS'}
              </button>
            )}
            <button
              onClick={() => loadStatus(true, false)}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-slate-200 hover:bg-white/10"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
            </button>
            <button
              onClick={handleCaptureShort}
              disabled={capturing}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-pink-600 via-rose-600 to-indigo-600 px-4 py-2 font-bold text-white shadow-lg transition hover:brightness-110 disabled:opacity-50"
            >
              {capturing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Zap className="h-3.5 w-3.5" />}
              Grab Live Highlight → 9:16 Short
            </button>
          </div>
        </div>
        {status?.local_bridge_required && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-indigo-500/35 bg-indigo-500/15 px-3.5 py-2.5 text-[11px] text-indigo-100">
            <span>
              <strong>Local PC Engine Required for OBS:</strong> OBS aapke apne computer (<code>127.0.0.1:4455</code>) par chalta hai. Vercel se connect karne ke liye apna Local PC Engine link karein.
            </span>
            {onOpenWorkspaceSetup && (
              <button
                onClick={onOpenWorkspaceSetup}
                className="rounded-lg bg-indigo-600 px-3 py-1.5 font-semibold text-white hover:bg-indigo-500"
              >
                Connect Local PC Engine
              </button>
            )}
          </div>
        )}
        {setupTask && (setupTask.status === 'running' || setupTask.status === 'failed') && (
          <div
            className={`mt-3 space-y-2 rounded-xl border p-3.5 ${
              setupTask.status === 'failed'
                ? 'border-rose-500/35 bg-rose-500/10'
                : 'border-emerald-500/35 bg-emerald-500/10'
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span className="flex items-center gap-2 font-semibold text-white">
                {setupTask.status === 'running' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-emerald-300" />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5 text-rose-300" />
                )}
                {setupTask.stage || 'Preparing OBS Studio...'}
              </span>
              <span className="font-mono font-bold text-emerald-200">
                {Math.round(Number(setupTask.progress || 0))}%
                {Number(setupTask.total_mb || 0) > 0
                  ? ` • ${setupTask.downloaded_mb || 0} / ${setupTask.total_mb} MB`
                  : ''}
              </span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-black/40">
              <div
                className={`h-full transition-all duration-300 ${
                  setupTask.status === 'failed'
                    ? 'bg-rose-500'
                    : 'bg-gradient-to-r from-emerald-500 via-teal-400 to-indigo-500'
                }`}
                style={{ width: `${Math.max(4, Math.min(100, Number(setupTask.progress || 0)))}%` }}
              />
            </div>
            {setupTask.error_text && (
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-rose-200">
                <span>{setupTask.error_text}</span>
                {restartPromptOpen && (
                  <button
                    onClick={() => handleOneClickAutoSetup({ restartIfWsDisabled: true })}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 font-bold text-slate-950 hover:bg-amber-400"
                  >
                    <RefreshCw className="h-3 w-3" /> Restart OBS &amp; Auto-Link
                  </button>
                )}
              </div>
            )}
          </div>
        )}
        {!connected && status?.connection_error && setupTask?.status !== 'running' && (
          <div className="mt-3 rounded-xl border border-amber-500/20 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-200">
            Last OBS WebSocket check: {status.connection_error} — You can still auto-process OBS files using Watch Folder below!
          </div>
        )}
      </div>

      {activeJob && (
        <JobProgressBanner job={activeJob} accent="pink" fallbackEtaSec={25} />
      )}

      {/* Two-Column Setup: OBS Connection/Controls + Live Auto-Shorts Settings */}
      <div className="grid gap-6 lg:grid-cols-2">
        {/* Left: OBS WebSocket v5 Connection & Live Transport */}
        <div className="studio-card space-y-4 rounded-2xl p-5 text-xs">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-bold text-white">
              <Sliders className="h-4 w-4 text-indigo-400" /> OBS WebSocket v5 Connection &amp; Controls
            </h2>
            {connected && status?.current_scene && (
              <span className="rounded-lg bg-white/5 px-2.5 py-1 text-[11px] text-indigo-200">
                Program Scene: <strong>{status.current_scene}</strong>
              </span>
            )}
          </div>

          <div className="studio-well space-y-2.5 rounded-xl p-3.5 text-[11px] text-slate-300">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-bold text-white">
                  {connected
                    ? 'OBS Studio Auto-Linked & Ready'
                    : status?.obs_installed === false
                      ? 'OBS Studio Not Found on This PC'
                      : '1-Click Automatic OBS Setup'}
                </div>
                <div className="mt-0.5 text-slate-400">
                  {connected
                    ? 'OBS app aur WebSocket v5 connected hain, aur Watch Folder Auto-Shorts ke liye ready hai.'
                    : status?.obs_installed === false
                      ? 'Official OBS Studio install karein, WebSocket auto-enable karein aur app open karke link karein.'
                      : 'WebSocket settings khud configure hongi, OBS app khulega, aur Watch Folder link ho jayega.'}
                </div>
              </div>
              {!connected ? (
                <button
                  onClick={() => handleOneClickAutoSetup()}
                  disabled={setupStarting || setupTask?.status === 'running'}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 font-bold text-white hover:bg-emerald-500 disabled:opacity-50"
                >
                  {setupStarting || setupTask?.status === 'running' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : status?.obs_installed === false ? (
                    <Download className="h-3.5 w-3.5" />
                  ) : (
                    <Power className="h-3.5 w-3.5" />
                  )}
                  {status?.obs_installed === false ? 'Install, Open & Link OBS' : 'Open & Link Now'}
                </button>
              ) : (
                status?.settings?.enabled && (
                  <button
                    onClick={handleDisconnect}
                    className="rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 text-slate-300 hover:bg-white/10"
                  >
                    Disconnect
                  </button>
                )
              )}
            </div>
            {(status?.obs_exe_path || status?.detected_record_dir) && (
              <div className="flex flex-wrap gap-3 border-t border-white/10 pt-2 text-[10px] text-slate-400">
                {status?.obs_exe_path && <span className="truncate font-mono">App: {status.obs_exe_path}</span>}
                {status?.detected_record_dir && <span className="truncate font-mono">Recordings: {status.detected_record_dir}</span>}
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={() => setShowManualWs((v) => !v)}
            className="flex w-full items-center justify-between rounded-xl border border-white/10 bg-white/[0.02] px-3 py-2 text-[11px] font-semibold text-slate-300 hover:bg-white/[0.05]"
          >
            <span>Advanced Manual WebSocket Settings (Host / Port / Password)</span>
            <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showManualWs ? 'rotate-180' : ''}`} />
          </button>

          {showManualWs && (
            <div className="space-y-3 rounded-xl border border-white/10 bg-black/20 p-3">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="space-y-1">
                  <span className="text-[11px] font-semibold text-slate-300">Host</span>
                  <input
                    value={host}
                    onChange={(e) => setHost(e.target.value)}
                    placeholder="127.0.0.1"
                    className="studio-input w-full rounded-xl px-3 py-2 font-mono"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] font-semibold text-slate-300">Port</span>
                  <input
                    type="number"
                    value={port}
                    onChange={(e) => setPort(Number(e.target.value) || 4455)}
                    className="studio-input w-full rounded-xl px-3 py-2 font-mono"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] font-semibold text-slate-300">Password</span>
                  <input
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={status?.settings?.has_password ? 'Saved (optional to change)' : 'Blank if auth disabled'}
                    className="studio-input w-full rounded-xl px-3 py-2"
                  />
                </label>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={handleConnect}
                  disabled={connecting}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {connecting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wifi className="h-3.5 w-3.5" />}
                  {connected ? 'Reconnect OBS' : 'Connect OBS Studio'}
                </button>
                {status?.settings?.enabled && (
                  <button
                    onClick={handleDisconnect}
                    className="rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-slate-300 hover:bg-white/10"
                  >
                    Disconnect
                  </button>
                )}
              </div>
            </div>
          )}

          <div className="border-t border-white/[0.08] pt-4 space-y-3">
            <div className="font-semibold text-slate-200">Live OBS Transport &amp; Replay Buffer</div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              <button
                onClick={() => handleControl(status?.recording ? 'stop_record' : 'start_record')}
                disabled={!connected}
                className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 font-semibold transition disabled:opacity-35 ${
                  status?.recording
                    ? 'bg-red-600 text-white hover:bg-red-500'
                    : 'border border-white/10 bg-white/5 text-slate-100 hover:bg-white/10'
                }`}
              >
                {status?.recording ? <Square className="h-3.5 w-3.5" /> : <CircleDot className="h-3.5 w-3.5 text-rose-400" />}
                {status?.recording ? 'Stop Record' : 'Start Record'}
              </button>
              <button
                onClick={() => handleControl(status?.replay_buffer_active ? 'stop_replay' : 'start_replay')}
                disabled={!connected}
                className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 font-semibold transition disabled:opacity-35 ${
                  status?.replay_buffer_active
                    ? 'bg-indigo-600 text-white hover:bg-indigo-500'
                    : 'border border-white/10 bg-white/5 text-slate-100 hover:bg-white/10'
                }`}
              >
                {status?.replay_buffer_active ? 'Stop Replay Buffer' : 'Start Replay Buffer'}
              </button>
              <button
                onClick={() => handleControl('save_replay')}
                disabled={!connected || !status?.replay_buffer_active}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-emerald-500/35 bg-emerald-500/15 px-3 py-2 font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-35"
              >
                <Zap className="h-3.5 w-3.5" /> Save Replay Clip
              </button>
            </div>

            {Array.isArray(status?.scenes) && status.scenes.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-slate-400">Switch OBS Scene</div>
                <div className="flex flex-wrap gap-1.5">
                  {status.scenes.map((sc: string) => {
                    const active = sc === status.current_scene;
                    return (
                      <button
                        key={sc}
                        onClick={() => handleControl('switch_scene', sc)}
                        className={`rounded-lg px-2.5 py-1.5 text-[11px] font-semibold transition ${
                          active
                            ? 'bg-indigo-600 text-white shadow'
                            : 'border border-white/10 bg-white/5 text-slate-300 hover:bg-white/10'
                        }`}
                      >
                        {sc}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Right: Auto-Shorts Capture Configuration & Watch Folder */}
        <div className="studio-card space-y-4 rounded-2xl p-5 text-xs">
          <h2 className="flex items-center gap-2 text-sm font-bold text-white">
            <Scissors className="h-4 w-4 text-pink-400" /> Auto-Shorts Live Pipeline (9:16 Vertical)
          </h2>

          <label className="block space-y-1">
            <span className="text-[11px] font-semibold text-slate-300">
              OBS Recording / Replay Watch Folder
            </span>
            <div className="flex gap-2">
              <input
                value={watchFolder}
                onChange={(e) => setWatchFolder(e.target.value)}
                placeholder="e.g. C:\Users\You\Videos\OBS"
                className="studio-input flex-1 rounded-xl px-3 py-2 font-mono text-[11px]"
              />
              <button
                onClick={() => handleScanWatchFolder(true)}
                disabled={!watchFolder.trim()}
                title="Turn newest file in this folder into a 9:16 Short now"
                className="inline-flex items-center gap-1 rounded-xl border border-pink-500/35 bg-pink-500/15 px-3 py-2 font-semibold text-pink-200 hover:bg-pink-500/25 disabled:opacity-40"
              >
                <FolderSearch className="h-3.5 w-3.5" /> Clip Newest File
              </button>
            </div>
          </label>

          <label className="flex cursor-pointer items-center justify-between rounded-xl border border-white/10 bg-white/[0.03] px-3.5 py-2.5">
            <div>
              <div className="font-semibold text-slate-100">Auto-Create 9:16 Shorts on New OBS Recordings / Replays</div>
              <div className="text-[11px] text-slate-400">Polls the Watch Folder automatically in the background without stopping OBS.</div>
            </div>
            <input
              type="checkbox"
              checked={autoShortsEnabled}
              onChange={(e) => {
                const v = e.target.checked;
                setAutoShortsEnabled(v);
                handleSaveSettings(v);
              }}
              className="h-4 w-4 accent-pink-500"
            />
          </label>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="space-y-1">
              <span className="text-[11px] font-semibold text-slate-300">Live Highlight Window</span>
              <select
                value={captureWindowSec}
                onChange={(e) => setCaptureWindowSec(Number(e.target.value))}
                className="studio-input w-full rounded-xl px-3 py-2"
              >
                <option value={20}>Last 20 seconds</option>
                <option value={30}>Last 30 seconds</option>
                <option value={45}>Last 45 seconds</option>
                <option value={60}>Last 60 seconds</option>
                <option value={90}>Last 90 seconds</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className="text-[11px] font-semibold text-slate-300">Short Target Length</span>
              <select
                value={durationPreset}
                onChange={(e) => setDurationPreset(Number(e.target.value) as 15 | 30 | 45 | 60)}
                className="studio-input w-full rounded-xl px-3 py-2"
              >
                <option value={15}>15s Fast Hook</option>
                <option value={30}>30s YouTube Short</option>
                <option value={45}>45s Deep Moment</option>
                <option value={60}>60s Full Highlight</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className="text-[11px] font-semibold text-slate-300">Caption Style</span>
              <select
                value={subtitleTemplate}
                onChange={(e) => setSubtitleTemplate(e.target.value)}
                className="studio-input w-full rounded-xl px-3 py-2"
              >
                {SUBTITLE_TEMPLATES.map((t) => (
                  <option key={t.id} value={t.id}>{t.label}</option>
                ))}
              </select>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-4">
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={faceTracking} onChange={(e) => setFaceTracking(e.target.checked)} className="accent-indigo-500" />
              Face-Centered 9:16 Reframe
            </label>
            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={zoomAnimation} onChange={(e) => setZoomAnimation(e.target.checked)} className="accent-indigo-500" />
              Dynamic Zoom Punch
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <input
              value={clipTitle}
              onChange={(e) => setClipTitle(e.target.value)}
              placeholder="Optional title for next captured highlight..."
              className="studio-input flex-1 rounded-xl px-3 py-2"
            />
            <button
              onClick={() => handleSaveSettings()}
              disabled={savingSettings}
              className="rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 font-semibold text-slate-200 hover:bg-white/10"
            >
              {savingSettings ? 'Saving...' : 'Save Settings'}
            </button>
          </div>
        </div>
      </div>

      {/* Captured Live OBS Shorts Feed */}
      <div className="studio-card space-y-4 rounded-2xl p-5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold text-white">Captured OBS Highlights &amp; Ready 9:16 Shorts</h2>
            <p className="text-[11px] text-slate-400">
              Shorts captured during live sessions are saved to your Studio Library and ready to preview, fine-tune in the 9:16 Editor, or upload straight to YouTube.
            </p>
          </div>
          <span className="rounded-full bg-white/5 px-2.5 py-1 text-[11px] font-semibold text-slate-300">
            {captures.length} capture(s)
          </span>
        </div>

        {captures.length === 0 ? (
          <div className="studio-well rounded-xl border border-dashed border-white/10 p-10 text-center text-slate-400">
            No live OBS captures yet. Start recording or saving replays in OBS, then click <strong>Grab Live Highlight → 9:16 Short</strong> above!
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {captures.map((cap) => {
              const shortVid = videos.find((v) => v.id === cap.short_video_id) || null;
              return (
                <div key={cap.id} className="studio-well flex flex-col justify-between gap-3 rounded-xl border border-white/10 p-3.5">
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="font-bold text-slate-100">{cap.short_title || cap.title}</div>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                          cap.status === 'completed'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : cap.status === 'failed'
                              ? 'bg-rose-500/20 text-rose-300'
                              : 'bg-amber-500/20 text-amber-200'
                        }`}
                      >
                        {cap.status}
                      </span>
                    </div>
                    <div className="mt-1 text-[11px] text-slate-400">
                      Duration: {formatDuration(Number(cap.duration || 0))} • {shortVid ? `${shortVid.width}×${shortVid.height}` : 'Processing'}
                    </div>
                    {cap.error && <div className="mt-1 text-[11px] text-rose-400">{cap.error}</div>}
                  </div>

                  {shortVid && (
                    <div className="flex flex-wrap gap-1.5 border-t border-white/[0.06] pt-2.5">
                      <button
                        onClick={() => onPreviewVideo(shortVid)}
                        className="inline-flex items-center gap-1 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 font-semibold text-slate-200 hover:bg-white/10"
                      >
                        <Play className="h-3 w-3" /> Preview
                      </button>
                      <button
                        onClick={() => onEditVideo(shortVid)}
                        className="inline-flex items-center gap-1 rounded-lg bg-indigo-600/80 px-2.5 py-1.5 font-semibold text-white hover:bg-indigo-600"
                      >
                        <Layers className="h-3 w-3" /> Edit 9:16
                      </button>
                      <button
                        onClick={() => onUploadVideo(shortVid)}
                        className="inline-flex items-center gap-1 rounded-lg bg-rose-600/80 px-2.5 py-1.5 font-semibold text-white hover:bg-rose-600"
                      >
                        <UploadCloud className="h-3 w-3" /> YouTube
                      </button>
                      {cap.status === 'completed' && (
                        <span className="ml-auto inline-flex items-center gap-1 text-[10px] text-emerald-300">
                          <CheckCircle2 className="h-3 w-3" /> 9:16 Ready
                        </span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {confirmInstallOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
          <div className="studio-card w-full max-w-md space-y-4 rounded-2xl border border-white/15 p-6 text-xs shadow-2xl">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="flex items-center gap-2 text-base font-bold text-white">
                  <Download className="h-4 w-4 text-emerald-400" /> Install &amp; Auto-Link OBS Studio?
                </h3>
                <p className="mt-1 text-slate-400">
                  Aapke system par OBS Studio install nahi mila. Confirm karne par yeh steps automatic honge:
                </p>
              </div>
              <button
                onClick={() => setConfirmInstallOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-white/10 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="studio-well space-y-2 rounded-xl p-3.5 text-[11px] text-slate-200">
              <div>1. Official <strong>OBS Studio</strong> Windows installer download &amp; install (live progress dikhegi).</div>
              <div>2. <strong>WebSocket v5 (Port 4455)</strong> auto-configure hoga — manual setting ki zarurat nahi.</div>
              <div>3. OBS app open hoke <strong>Watch Folder + Auto-Shorts</strong> ke saath link ho jayega.</div>
            </div>

            <div className="flex items-center justify-end gap-2">
              <button
                onClick={() => setConfirmInstallOpen(false)}
                className="rounded-xl border border-white/10 bg-white/5 px-4 py-2 font-semibold text-slate-300 hover:bg-white/10"
              >
                Cancel
              </button>
              <button
                onClick={() => handleOneClickAutoSetup({ explicitConfirmInstall: true })}
                className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-600 to-indigo-600 px-4 py-2 font-bold text-white hover:brightness-110"
              >
                <Download className="h-3.5 w-3.5" /> Confirm Install &amp; Link
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
