import React, { useEffect, useState } from 'react';
import { Bot, CheckCircle2, Cpu, DownloadCloud, FolderOpen, HardDrive, Palette, Play, RefreshCw, Trash2 } from 'lucide-react';
import { api } from '../api/client';

interface SystemSettingsPageProps {
  hardware: any;
  ollama: any;
  storage: any;
  onRefreshAll: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const SystemSettingsPage: React.FC<SystemSettingsPageProps> = ({
  hardware,
  ollama,
  storage,
  onRefreshAll,
  onNotify,
}) => {
  const [pullModelName, setPullModelName] = useState('');
  const [consentPull, setConsentPull] = useState(false);
  const [cacheInfo, setCacheInfo] = useState<any>(null);
  const [workspaceInput, setWorkspaceInput] = useState('');
  const [whisperSize, setWhisperSize] = useState<'tiny' | 'base' | 'small'>('base');
  const [channelHandle, setChannelHandle] = useState('');
  const [watermarkEnabled, setWatermarkEnabled] = useState(false);
  const [accentColor, setAccentColor] = useState('#2DD4BF');
  const [pexelsKey, setPexelsKey] = useState('');
  const [hasPexelsKey, setHasPexelsKey] = useState(false);
  const [busyAction, setBusyAction] = useState('');

  const loadDesktopTools = async () => {
    try {
      const [cRes, bRes] = await Promise.all([api.getCacheOverview(), api.getBrandKit()]);
      setCacheInfo(cRes);
      setWorkspaceInput(cRes.storage_root || '');
      const bk = bRes.brand_kit || {};
      setChannelHandle(bk.channel_handle || '');
      setWatermarkEnabled(Boolean(bk.watermark_enabled));
      setAccentColor(bk.accent_color || '#2DD4BF');
      setHasPexelsKey(Boolean(bk.has_pexels_key));
    } catch {
      // ignore if endpoint loading
    }
  };

  useEffect(() => {
    loadDesktopTools();
  }, []);

  const handleStartOllama = async () => {
    const res = await api.startOllama();
    await onRefreshAll();
    onNotify(res.started ? 'Started local Ollama server.' : 'Ollama CLI not detected on system.', res.started ? 'ok' : 'err');
  };

  const handlePullModel = async (modelName: string) => {
    if (!consentPull) return onNotify('Check the consent box before downloading local model weights.', 'err');
    try {
      await api.pullOllama(modelName, true);
      onNotify(`Queued Ollama pull for '${modelName}' (check AI Agents tab for progress).`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  return (
    <div className="space-y-6 text-xs">
      <div className="studio-card flex flex-wrap items-center justify-between gap-4 rounded-2xl p-6">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white">System, Hardware &amp; Offline AI Settings</h1>
          <p className="mt-1 text-slate-400">Live hardware detection, FFmpeg hardware encoders, Ollama local models, and storage paths.</p>
        </div>
        <button onClick={onRefreshAll} className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-4 py-2 font-semibold text-slate-200 transition hover:bg-white/10">
          <RefreshCw className="h-3.5 w-3.5" /> Re-Probe Hardware
        </button>
      </div>

      {/* Hardware Grid */}
      <div className="grid gap-4 md:grid-cols-3">
        <div className="studio-card rounded-2xl p-5 space-y-2">
          <div className="flex items-center gap-2 font-bold text-white"><Cpu className="h-4 w-4 text-sky-400" /> CPU &amp; Memory</div>
          <div className="text-slate-200">{hardware?.cpu?.name}</div>
          <div className="text-slate-400">{hardware?.cpu?.physical_cores} Cores / {hardware?.cpu?.logical_threads} Threads</div>
          <div className="text-slate-400">RAM: {hardware?.ram?.available_gb} GB free / {hardware?.ram?.total_gb} GB total</div>
          <div className="font-medium text-indigo-300">Recommended Whisper: {hardware?.recommendations?.whisper_model}</div>
        </div>

        <div className="studio-card rounded-2xl p-5 space-y-2">
          <div className="font-bold text-white">GPUs &amp; Hardware Encoders</div>
          {(hardware?.gpus || []).map((g: any, i: number) => (
            <div key={i} className="studio-well rounded-xl p-2.5">
              <div className="font-semibold text-slate-100">{g.name}</div>
              <div className="text-slate-400">Status: {g.status} {g.vram_mb ? `• ${g.vram_mb} MB` : ''}</div>
              {g.note && <div className="text-amber-300">{g.note}</div>}
            </div>
          ))}
          <div className="font-medium text-emerald-300">
            Working HW Encoders: {(hardware?.ffmpeg?.working_hardware_encoders || []).join(', ') || 'CPU libx264 fallback'}
          </div>
        </div>

        <div className="studio-card rounded-2xl p-5 space-y-2">
          <div className="flex items-center gap-2 font-bold text-white"><HardDrive className="h-4 w-4 text-amber-400" /> FFmpeg &amp; Storage</div>
          <div className="truncate text-slate-200" title={hardware?.ffmpeg?.version}>{hardware?.ffmpeg?.version}</div>
          <div className="truncate text-slate-400" title={storage?.storage_root}>Root: {storage?.storage_root}</div>
          <div className="text-slate-400">Free Disk: {hardware?.disk?.free_gb} GB / {hardware?.disk?.total_gb} GB</div>
        </div>
      </div>

      {/* Ollama Local AI Runtime */}
      <div className="studio-card rounded-2xl p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-bold text-white">
              <Bot className="h-4 w-4 text-emerald-400" /> Ollama Offline LLM Engine
            </h2>
            <p className="mt-1 text-slate-400">
              Primary offline fallback when Gemini free quota is unavailable or disabled. Models are never downloaded without explicit consent.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className={`rounded-full px-3 py-1 font-bold ${ollama?.running ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/5 text-slate-300'}`}>
              {ollama?.running ? 'Server Running (127.0.0.1:11434)' : ollama?.cli_installed ? 'Installed (Stopped)' : 'Not Detected'}
            </span>
            {!ollama?.running && ollama?.cli_installed && (
              <button onClick={handleStartOllama} className="flex items-center gap-1 rounded-xl bg-emerald-600 px-3.5 py-1.5 font-bold text-white">
                <Play className="h-3.5 w-3.5" /> Start Ollama
              </button>
            )}
          </div>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <div className="studio-well space-y-3 rounded-2xl p-4">
            <div className="font-bold text-slate-100">Active Local Model</div>
            <select
              value={ollama?.selected_model || ''}
              onChange={(e) => api.updateOllama({ base_url: ollama.base_url, selected_model: e.target.value, auto_fallback: true }).then(onRefreshAll)}
              className="studio-input w-full rounded-xl px-3 py-2.5"
            >
              {(!ollama?.installed_models || ollama.installed_models.length === 0) && <option value="">No local models pulled yet</option>}
              {(ollama?.installed_models || []).map((m: any) => (
                <option key={m.name} value={m.name}>{m.name} ({m.size_gb} GB)</option>
              ))}
            </select>
            <label className="flex items-center gap-2 pt-1 text-slate-300">
              <input type="checkbox" checked={consentPull} onChange={(e) => setConsentPull(e.target.checked)} />
              I consent to download selected open-weight model files to local disk.
            </label>
            <div className="flex gap-2">
              <input value={pullModelName} onChange={(e) => setPullModelName(e.target.value)} placeholder="e.g. qwen2.5:3b or gemma3:4b" className="studio-input flex-1 rounded-xl px-3.5 py-2" />
              <button onClick={() => pullModelName && handlePullModel(pullModelName)} className="flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 font-bold text-white">
                <DownloadCloud className="h-3.5 w-3.5" /> Pull Model
              </button>
            </div>
          </div>

          <div className="studio-well space-y-2.5 rounded-2xl p-4">
            <div className="font-bold text-slate-100">Hardware-Recommended Free Open-Weight Models</div>
            {(ollama?.recommended_models || []).map((rec: any) => (
              <div key={rec.model} className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.03] p-3">
                <div>
                  <div className="font-bold text-slate-100">{rec.model} ({rec.size_gb} GB • {rec.license})</div>
                  <div className="text-[11px] text-slate-400">{rec.reason}</div>
                </div>
                <button
                  onClick={() => handlePullModel(rec.model)}
                  disabled={!ollama?.running || !consentPull}
                  className="rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-40"
                >
                  Pull
                </button>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Desktop Workspace, Cache Cleaner, Whisper Prep & Creator Brand Kit */}
      <div className="grid gap-4 md:grid-cols-2">
        <div className="studio-card space-y-4 rounded-2xl p-6">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-base font-bold text-white">
              <FolderOpen className="h-4 w-4 text-amber-400" /> Local Workspace &amp; Cache Cleaner
            </h2>
            <span className="rounded-full bg-white/5 px-2.5 py-0.5 text-[10px] font-semibold text-slate-300">
              {cacheInfo?.reclaimable_mb ?? 0} MB temp cache
            </span>
          </div>
          <p className="text-slate-400">
            All footage, Shorts &amp; projects stay locally on your computer inside this folder. Raw and exported videos are never erased when clearing temp cache.
          </p>
          <div className="flex gap-2">
            <input
              value={workspaceInput}
              onChange={(e) => setWorkspaceInput(e.target.value)}
              placeholder="e.g. D:\AI Video Editor"
              className="studio-input flex-1 rounded-xl px-3 py-2"
            />
            <button
              onClick={async () => {
                setBusyAction('ws');
                try {
                  const res = await api.setWorkspaceDir(workspaceInput);
                  onNotify(res.message || 'Workspace updated.');
                  await loadDesktopTools();
                } catch (e: any) {
                  onNotify(e.message, 'err');
                } finally {
                  setBusyAction('');
                }
              }}
              disabled={busyAction === 'ws' || !workspaceInput.trim()}
              className="rounded-xl border border-indigo-400/30 bg-indigo-500/20 px-3.5 py-2 font-bold text-indigo-200 hover:bg-indigo-500/30 disabled:opacity-40"
            >
              Set Folder
            </button>
          </div>
          <div className="studio-well grid grid-cols-2 gap-2 rounded-xl p-3 text-[11px]">
            <div>Proxies: <strong>{cacheInfo?.buckets?.proxies?.mb ?? 0} MB</strong></div>
            <div>Previews: <strong>{cacheInfo?.buckets?.previews?.mb ?? 0} MB</strong></div>
            <div>B-Roll Cache: <strong>{cacheInfo?.buckets?.broll_cache?.mb ?? 0} MB</strong></div>
            <div>Speech Models: <strong>{cacheInfo?.buckets?.whisper_models?.mb ?? 0} MB</strong></div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={async () => {
                setBusyAction('clear');
                try {
                  const res = await api.clearCache();
                  onNotify(`Cleared ${res.cleared_files} temp cache files (${res.reclaimed_mb} MB freed).`);
                  await loadDesktopTools();
                } catch (e: any) {
                  onNotify(e.message, 'err');
                } finally {
                  setBusyAction('');
                }
              }}
              disabled={busyAction === 'clear'}
              className="flex items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/15 px-3.5 py-2 font-semibold text-rose-200 hover:bg-rose-500/25"
            >
              <Trash2 className="h-3.5 w-3.5" /> Clear Preview &amp; Proxy Cache
            </button>
            <div className="ml-auto flex items-center gap-1.5">
              <select
                value={whisperSize}
                onChange={(e) => setWhisperSize(e.target.value as any)}
                className="studio-input rounded-xl px-2.5 py-1.5"
              >
                <option value="tiny">Whisper Tiny (~39 MB)</option>
                <option value="base">Whisper Base (~74 MB)</option>
                <option value="small">Whisper Small (~244 MB)</option>
              </select>
              <button
                onClick={async () => {
                  try {
                    await api.prepareWhisper(whisperSize);
                    onNotify(`Queued offline Whisper '${whisperSize}' verification/download.`);
                  } catch (e: any) {
                    onNotify(e.message, 'err');
                  }
                }}
                className="flex items-center gap-1 rounded-xl bg-emerald-600 px-3 py-1.5 font-bold text-white hover:bg-emerald-500"
              >
                <CheckCircle2 className="h-3.5 w-3.5" /> Prepare Speech Model
              </button>
            </div>
          </div>
        </div>

        <div className="studio-card space-y-4 rounded-2xl p-6">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-base font-bold text-white">
              <Palette className="h-4 w-4 text-teal-400" /> Creator Brand Kit &amp; Pexels Stock B-Roll
            </h2>
            {hasPexelsKey && <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[10px] font-bold text-emerald-300">Pexels Linked</span>}
          </div>
          <p className="text-slate-400">
            Optional channel handle watermark burned cleanly on top-left corner of exports &amp; Shorts, plus optional Pexels API key for HD stock B-Roll photos (keys stay encrypted in local vault).
          </p>
          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1">
              <span className="text-slate-400">Channel Handle Watermark</span>
              <input
                value={channelHandle}
                onChange={(e) => setChannelHandle(e.target.value)}
                placeholder="@NitinFinTalks"
                className="studio-input w-full rounded-xl px-3 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Accent Color</span>
              <input
                value={accentColor}
                onChange={(e) => setAccentColor(e.target.value)}
                className="studio-input w-full rounded-xl px-3 py-2"
              />
            </label>
          </div>
          <label className="flex items-center gap-2 text-slate-300">
            <input type="checkbox" checked={watermarkEnabled} onChange={(e) => setWatermarkEnabled(e.target.checked)} />
            Overlay subtle corner channel watermark on rendered Shorts &amp; exports
          </label>
          <label className="block space-y-1">
            <span className="text-slate-400">Optional Pexels Free API Key (leave blank to keep existing / use Wikimedia)</span>
            <input
              type="password"
              value={pexelsKey}
              onChange={(e) => setPexelsKey(e.target.value)}
              placeholder={hasPexelsKey ? '•••••••• (saved securely in vault)' : 'Paste optional free Pexels API key...'}
              className="studio-input w-full rounded-xl px-3 py-2"
            />
          </label>
          <button
            onClick={async () => {
              setBusyAction('bk');
              try {
                await api.updateBrandKit({
                  channel_handle: channelHandle,
                  watermark_enabled: watermarkEnabled,
                  accent_color: accentColor,
                  pexels_api_key: pexelsKey.trim() || undefined,
                });
                setPexelsKey('');
                await loadDesktopTools();
                onNotify('Saved Creator Brand Kit settings.');
              } catch (e: any) {
                onNotify(e.message, 'err');
              } finally {
                setBusyAction('');
              }
            }}
            disabled={busyAction === 'bk'}
            className="rounded-xl bg-gradient-to-r from-teal-500 to-emerald-500 px-4 py-2 font-bold text-white shadow hover:brightness-110"
          >
            Save Brand Kit
          </button>
        </div>
      </div>
    </div>
  );
};
