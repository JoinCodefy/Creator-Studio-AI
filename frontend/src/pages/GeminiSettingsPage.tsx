import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Cloud,
  ExternalLink,
  HardDrive,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { api } from '../api/client';
import {
  getClientGeminiKey,
  getClientStorageQuota,
  isBrowserByokEnabled,
  saveClientGeminiPrefs,
  setBrowserByokEnabled,
  setClientGeminiKey,
} from '../utils/clientStorage';

interface GeminiSettingsPageProps {
  onRefreshGlobal: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const GeminiSettingsPage: React.FC<GeminiSettingsPageProps> = ({ onRefreshGlobal, onNotify }) => {
  const [settings, setSettings] = useState<any>(null);
  const [usage, setUsage] = useState<any>(null);
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [models, setModels] = useState<any[]>([]);
  const [testResult, setTestResult] = useState<any>(null);
  const [testing, setTesting] = useState(false);
  const [browserByok, setBrowserByok] = useState(isBrowserByokEnabled());
  const [hasLocalDeviceKey, setHasLocalDeviceKey] = useState(Boolean(getClientGeminiKey()));
  const [deviceStorage, setDeviceStorage] = useState<{ opfsSupported: boolean; quotaMb: number | null; usageMb: number | null } | null>(null);
  const [healthInfo, setHealthInfo] = useState<any>(null);

  const load = async () => {
    const [res, hInfo, quota] = await Promise.all([
      api.getGemini(),
      api.health().catch(() => null),
      getClientStorageQuota(),
    ]);
    setSettings(res.settings);
    setUsage(res.usage);
    setHealthInfo(hInfo);
    setDeviceStorage(quota);
    setHasLocalDeviceKey(Boolean(getClientGeminiKey()));
    if (res.settings) {
      saveClientGeminiPrefs({
        enabled: res.settings.enabled,
        selected_model: res.settings.selected_model,
        local_fallback_enabled: res.settings.local_fallback_enabled,
        allow_cloud_media_upload: res.settings.allow_cloud_media_upload,
      });
    }
    if (res.settings?.has_api_key) {
      try {
        const m = await api.listGeminiModels();
        setModels(m.models);
      } catch {
        // ignore if invalid key or offline
      }
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleSaveKey = async () => {
    if (!apiKeyInput.trim()) return;
    const cleaned = apiKeyInput.trim();
    try {
      setClientGeminiKey(cleaned);
      setHasLocalDeviceKey(Boolean(getClientGeminiKey()));
      const isSharedCloud = Boolean(healthInfo?.multi_user_isolated || healthInfo?.storage_mode === 'hybrid_cloud');
      if (!isSharedCloud) {
        await api.updateGemini({ api_key: cleaned, enabled: true });
      }
      setApiKeyInput('');
      await load();
      await onRefreshGlobal();
      onNotify(
        isSharedCloud
          ? 'Saved YOUR Gemini API key strictly in this browser (never saved to shared server).'
          : 'Gemini API key saved permanently in your Local Vault + browser BYOK storage.'
      );
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleClearKey = async () => {
    try {
      setClientGeminiKey('');
      setHasLocalDeviceKey(false);
      const isSharedCloud = Boolean(healthInfo?.multi_user_isolated || healthInfo?.storage_mode === 'hybrid_cloud');
      if (!isSharedCloud) {
        await api.updateGemini({ api_key: '' });
      }
      await load();
      await onRefreshGlobal();
      onNotify('Cleared your Gemini API key from this browser & local vault.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleTest = async () => {
    setTesting(true);
    try {
      const res = await api.testGemini();
      setTestResult(res);
      if (res.models?.length) setModels(res.models);
      await load();
      await onRefreshGlobal();
      onNotify(res.message, res.connected ? 'ok' : 'err');
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setTesting(false);
    }
  };

  const updateToggle = async (patch: any) => {
    await api.updateGemini(patch);
    await load();
    await onRefreshGlobal();
  };

  if (!settings) return null;

  return (
    <div className="space-y-6">
      <div className="studio-card rounded-2xl p-6 space-y-5">
        <div>
          <div className="inline-flex items-center gap-1.5 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-0.5 text-[10px] font-bold uppercase tracking-widest text-indigo-200">
            <Sparkles className="h-3 w-3" /> Free-Tier API Safeguards
          </div>
          <h1 className="mt-2 text-2xl font-extrabold tracking-tight text-white">
            Gemini Developer API Settings (Free-Tier Safeguarded)
          </h1>
          <p className="mt-1 text-xs leading-relaxed text-slate-400">
            Important: A Gemini Pro / Google AI consumer subscription does not grant unlimited Gemini Developer API quota. Add your Google AI Studio API key here — it is encrypted at rest via Windows DPAPI, uses free-tier quota only, never enables billing, and switches automatically to local Ollama when limits hit.
          </p>
        </div>

        {settings.quota_exhausted && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-500/40 bg-amber-950/35 p-4 text-xs text-amber-200">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-amber-400" />
              <span>
                <strong>Gemini Calls Halted (Free Quota / Rate Limit Hit):</strong> {settings.quota_exhausted_reason}. Using local Ollama fallback.
              </span>
            </div>
            <button
              onClick={async () => {
                await api.resetGeminiQuota();
                await load();
                await onRefreshGlobal();
              }}
              className="rounded-xl bg-amber-600 px-3.5 py-1.5 font-bold text-white hover:bg-amber-500"
            >
              Reset Quota Lock
            </button>
          </div>
        )}

        <div className="grid gap-4 md:grid-cols-2 text-xs">
          <div className="studio-well space-y-3 rounded-2xl p-5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-slate-100">Google AI Studio API Key</span>
              <span className="font-mono text-emerald-300">
                {settings.has_api_key
                  ? `Saved (${settings.key_source || 'vault'}): ${settings.api_key_masked}`
                  : hasLocalDeviceKey
                    ? 'Device BYOK Ready'
                    : 'Not saved'}
              </span>
            </div>
            <div className="flex gap-2">
              <input
                type="password"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder={settings.has_api_key ? 'Key saved permanently — paste only to replace...' : 'Paste Google AI Studio API key...'}
                className="studio-input flex-1 rounded-xl px-3.5 py-2.5"
              />
              <button onClick={handleSaveKey} className="flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 px-4 py-2.5 font-bold text-white shadow">
                <KeyRound className="h-3.5 w-3.5" /> Save Key
              </button>
              {(settings.has_api_key || hasLocalDeviceKey) && (
                <button
                  onClick={handleClearKey}
                  title="Clear saved API key"
                  className="flex items-center gap-1 rounded-xl border border-rose-500/35 bg-rose-500/10 px-3 py-2.5 text-rose-200 hover:bg-rose-500/20"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
            <label className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.03] px-3 py-2 text-[11px]">
              <span className="text-slate-300">Remember key on this device (Vercel BYOK + Local Vault sync)</span>
              <input
                type="checkbox"
                checked={browserByok}
                onChange={(e) => {
                  setBrowserByokEnabled(e.target.checked);
                  setBrowserByok(e.target.checked);
                  setHasLocalDeviceKey(Boolean(getClientGeminiKey()));
                }}
              />
            </label>
            <div className="flex flex-wrap gap-2 pt-1">
              <button
                onClick={handleTest}
                disabled={testing || !settings.has_api_key}
                className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-40"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${testing ? 'animate-spin' : ''}`} /> Test Connection &amp; Discover Models
              </button>
              <a
                href={settings.rate_limit_docs_url}
                target="_blank"
                rel="noreferrer"
                className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-sky-300 hover:bg-white/10"
              >
                AI Studio Rate Limits <ExternalLink className="h-3 w-3" />
              </a>
            </div>
            {testResult && (
              <div className={`flex items-center gap-1.5 pt-1 ${testResult.connected ? 'text-emerald-400' : 'text-rose-400'}`}>
                <CheckCircle2 className="h-3.5 w-3.5" /> {testResult.message}
              </div>
            )}
          </div>

          <div className="studio-well space-y-3 rounded-2xl p-5">
            <label className="block space-y-1.5">
              <span className="font-bold text-slate-100">Dynamically Discovered Gemini Model</span>
              <select
                value={settings.selected_model}
                onChange={(e) => updateToggle({ selected_model: e.target.value })}
                className="studio-input w-full rounded-xl px-3 py-2.5"
              >
                {models.length === 0 && <option value={settings.selected_model}>{settings.selected_model || 'Test connection to discover models'}</option>}
                {models.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name} ({m.id})
                  </option>
                ))}
              </select>
            </label>

            <label className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.03] px-3.5 py-2.5">
              <span className="font-medium text-slate-200">Enable Gemini Cloud Intelligence</span>
              <input
                type="checkbox"
                checked={settings.enabled}
                onChange={(e) => updateToggle({ enabled: e.target.checked })}
              />
            </label>

            <label className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.03] px-3.5 py-2.5">
              <span className="font-medium text-slate-200">Automatic Local Ollama Fallback</span>
              <input
                type="checkbox"
                checked={settings.local_fallback_enabled}
                onChange={(e) => updateToggle({ local_fallback_enabled: e.target.checked })}
              />
            </label>

            <label className="flex items-start justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-3">
              <div>
                <div className="flex items-center gap-1.5 font-bold text-amber-200">
                  <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />
                  Allow sending selected video frames or clips to Gemini
                </div>
                <div className="mt-1 text-[11px] text-slate-400">
                  Disabled by default for strict local privacy. Note: free-tier prompts/media may be reviewed per Google terms.
                </div>
              </div>
              <input
                type="checkbox"
                checked={settings.allow_cloud_media_upload}
                onChange={(e) => updateToggle({ allow_cloud_media_upload: e.target.checked })}
              />
            </label>
          </div>
        </div>
        <div className="studio-well grid gap-3 rounded-2xl p-4 text-xs sm:grid-cols-3">
          <div className="flex items-start gap-2.5">
            <HardDrive className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <div>
              <div className="font-bold text-slate-100">This Computer Vault (Persistent)</div>
              <div className="mt-0.5 text-[11px] text-slate-400 break-all">
                {settings.persistent_vault_dir || 'AppData User Vault'} — rebuilds &amp; updates never wipe your key.
              </div>
            </div>
          </div>
          <div className="flex items-start gap-2.5">
            <Cloud className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
            <div>
              <div className="font-bold text-slate-100">Vercel / Hybrid BYOK Architecture</div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                Mode: <strong className="text-sky-300">{healthInfo?.storage_mode || 'local_desktop'}</strong> • Key stays on visitor&apos;s device (`X-Gemini-Api-Key`), agent tools run statelessly.
              </div>
            </div>
          </div>
          <div className="flex items-start gap-2.5">
            <KeyRound className="mt-0.5 h-4 w-4 shrink-0 text-violet-400" />
            <div>
              <div className="font-bold text-slate-100">Browser OPFS &amp; Local Quota</div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                OPFS: {deviceStorage?.opfsSupported ? 'Ready' : 'Fallback'}
                {deviceStorage?.quotaMb ? ` • ${deviceStorage.usageMb ?? 0} / ${deviceStorage.quotaMb} MB available` : ''}
              </div>
            </div>
          </div>
        </div>
      </div>

      {usage && (
        <div className="studio-card rounded-2xl p-6 text-xs">
          <h2 className="text-sm font-bold text-white">API Usage &amp; Request History (Local Telemetry)</h2>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="studio-well rounded-xl p-3.5">
              <div className="text-slate-500">Total Calls</div>
              <div className="mt-1 text-xl font-extrabold text-white tabular-nums">{usage.total_requests}</div>
            </div>
            <div className="studio-well rounded-xl p-3.5">
              <div className="text-slate-500">Successful</div>
              <div className="mt-1 text-xl font-extrabold text-emerald-400 tabular-nums">{usage.successful_requests}</div>
            </div>
            <div className="studio-well rounded-xl p-3.5">
              <div className="text-slate-500">Quota Exhausted Hits</div>
              <div className="mt-1 text-xl font-extrabold text-amber-400 tabular-nums">{usage.quota_exhausted_hits}</div>
            </div>
            <div className="studio-well rounded-xl p-3.5">
              <div className="text-slate-500">Est. Tokens (In / Out)</div>
              <div className="mt-1 text-sm font-bold text-slate-100 tabular-nums">{usage.estimated_input_tokens} / {usage.estimated_output_tokens}</div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
