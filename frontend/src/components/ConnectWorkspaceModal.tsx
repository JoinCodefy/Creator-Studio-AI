import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  Cpu,
  Download,
  ExternalLink,
  KeyRound,
  Laptop,
  Loader2,
  Radio,
  RefreshCw,
  ShieldCheck,
  Trash2,
  WifiOff,
  X,
  Youtube,
} from 'lucide-react';
import { PageId } from '../types';
import { api, getApiBase, probeEngineHealth, resolveYoutubeOAuthRedirectUri } from '../api/client';
import {
  DEFAULT_LOCAL_ENGINE_URL,
  getClientGeminiKey,
  getDesktopDownloadUrl,
  isRemoteWebOrigin,
  setClientGeminiKey,
  setEngineBaseUrl,
} from '../utils/clientStorage';
import {
  GoogleSignInButton,
  PENDING_GOOGLE_RELAY_KEY,
  consumePendingGoogleRelayToken,
  openGoogleOAuthPopup,
} from './GoogleSignInButton';
import { StudioButton } from './ui/StudioUI';

interface ConnectWorkspaceModalProps {
  open: boolean;
  healthInfo: any;
  ytConnected: boolean;
  geminiSettings: any;
  onClose: () => void;
  onEngineConnected: () => Promise<void>;
  onNavigate: (page: PageId) => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const ConnectWorkspaceModal: React.FC<ConnectWorkspaceModalProps> = ({
  open,
  healthInfo,
  ytConnected,
  geminiSettings,
  onClose,
  onEngineConnected,
  onNavigate,
  onNotify,
}) => {
  const [engineInput, setEngineInput] = useState(getApiBase() || DEFAULT_LOCAL_ENGINE_URL);
  const [probing, setProbing] = useState(false);
  const [geminiKeyInput, setGeminiKeyInput] = useState('');
  const [hasBrowserKey, setHasBrowserKey] = useState(Boolean(getClientGeminiKey()));
  const [obsConnected, setObsConnected] = useState<boolean | null>(null);
  const [ytStatus, setYtStatus] = useState<any>(null);
  const [relayStatus, setRelayStatus] = useState<{ configured: boolean; mode: string } | null>(null);
  const [ytSigningIn, setYtSigningIn] = useState(false);

  useEffect(() => {
    if (!open) return;
    setEngineInput(getApiBase() || (isRemoteWebOrigin() ? DEFAULT_LOCAL_ENGINE_URL : window.location.origin));
    setHasBrowserKey(Boolean(getClientGeminiKey()));
    api.vercelGoogleOAuthStatus().then(setRelayStatus).catch(() => setRelayStatus(null));
    if (healthInfo?.status === 'ok') {
      api.youtubeStatus().then(setYtStatus).catch(() => setYtStatus(null));
    } else {
      setYtStatus(null);
    }
    if (healthInfo?.status === 'ok' && healthInfo?.local_engine !== false) {
      api
        .obsStatus(false)
        .then((s) => setObsConnected(Boolean(s?.connected)))
        .catch(() => setObsConnected(null));
    } else {
      setObsConnected(null);
    }
  }, [open, healthInfo?.status, healthInfo?.local_engine]);

  useEffect(() => {
    if (!open) return;
    const onMsg = async (ev: MessageEvent) => {
      if (ev.data?.type === 'csai_youtube_connected') {
        setYtSigningIn(false);
        api.youtubeStatus().then(setYtStatus).catch(() => {});
        onEngineConnected().catch(() => {});
        onNotify('Google account & YouTube channel connected!');
      } else if (
        ev.origin === window.location.origin &&
        ev.data?.type === 'csai_google_token_relay' &&
        ev.data?.credentials?.token
      ) {
        try {
          window.localStorage.removeItem(PENDING_GOOGLE_RELAY_KEY);
          const imported = await api.importYoutubeOAuthToken(ev.data.credentials);
          setYtSigningIn(false);
          if (imported?.status) setYtStatus(imported.status);
          else api.youtubeStatus().then(setYtStatus).catch(() => {});
          onEngineConnected().catch(() => {});
          onNotify('Google account & YouTube channel connected!');
        } catch (e: any) {
          setYtSigningIn(false);
          onNotify(e.message || 'Failed to save Google token to local engine.', 'err');
        }
      }
    };
    const onStorage = (ev: StorageEvent) => {
      if (ev.key === PENDING_GOOGLE_RELAY_KEY && ev.newValue) {
        consumePendingGoogleRelayToken().then((imported) => {
          if (imported) {
            setYtSigningIn(false);
            if (imported?.status) setYtStatus(imported.status);
            onEngineConnected().catch(() => {});
            onNotify('Google account & YouTube channel connected!');
          }
        });
      }
    };
    window.addEventListener('message', onMsg);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener('message', onMsg);
      window.removeEventListener('storage', onStorage);
    };
  }, [open]);

  if (!open) return null;

  const engineConnected = Boolean(healthInfo?.status === 'ok');
  const isLocalEngine = Boolean(engineConnected && healthInfo?.local_engine !== false);
  const isRemoteSite = isRemoteWebOrigin();
  const desktopDownloadUrl = getDesktopDownloadUrl();

  // Auto-detect Local PC Engine every 2.5s while onboarding modal is open on Vercel/remote site
  useEffect(() => {
    if (!open || !isRemoteSite || engineConnected) return;
    let active = true;
    const timer = window.setInterval(async () => {
      if (!active || probing) return;
      const hit = await probeEngineHealth(DEFAULT_LOCAL_ENGINE_URL, 1400);
      if (!active || !hit || hit.status !== 'ok') return;
      setEngineBaseUrl(DEFAULT_LOCAL_ENGINE_URL);
      setEngineInput(DEFAULT_LOCAL_ENGINE_URL);
      await onEngineConnected().catch(() => {});
      if (active) {
        onNotify('Local PC Studio Engine detected & auto-connected!');
      }
    }, 2500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [open, isRemoteSite, engineConnected, probing]);

  const handleTestAndConnectEngine = async (urlOverride?: string) => {
    const target = (urlOverride ?? engineInput).trim().replace(/\/$/, '');
    setProbing(true);
    try {
      const res = await probeEngineHealth(target, 2200);
      if (!res || res.status !== 'ok') {
        throw new Error(
          `Could not reach Studio Engine at ${target || 'this origin'}. Pehle apne computer par CreatorStudioAI.exe ya start_desktop.bat chalayein.`
        );
      }
      setEngineBaseUrl(target);
      setEngineInput(target || DEFAULT_LOCAL_ENGINE_URL);
      await onEngineConnected();
      onNotify(`Connected to Studio Engine (${target || 'Local'})!`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setProbing(false);
    }
  };

  const handleResetSameOrigin = async () => {
    setEngineBaseUrl('');
    await onEngineConnected();
    onNotify('Switched back to default app origin.');
  };

  const handleSaveMyGeminiKey = async () => {
    const cleaned = geminiKeyInput.trim();
    if (!cleaned) return onNotify('Paste your Google AI Studio Gemini API key first.', 'err');
    try {
      setClientGeminiKey(cleaned);
      setHasBrowserKey(true);
      setGeminiKeyInput('');
      // Only push into local vault if connected to user's own local PC engine; never push to shared cloud vault
      if (engineConnected && !healthInfo?.multi_user_isolated && healthInfo?.local_engine !== false) {
        await api.updateGemini({ api_key: cleaned, enabled: true }).catch(() => {});
      }
      if (engineConnected) await onEngineConnected();
      onNotify('Saved YOUR Gemini key in browser storage (100% private — sirf aapka quota use hoga).');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleClearMyGeminiKey = async () => {
    setClientGeminiKey('');
    setHasBrowserKey(false);
    if (engineConnected && !healthInfo?.multi_user_isolated && healthInfo?.local_engine !== false) {
      await api.updateGemini({ api_key: '' }).catch(() => {});
    }
    if (engineConnected) await onEngineConnected();
    onNotify('Cleared your Gemini API key from this browser.');
  };

  const vercelRelayReady = Boolean(relayStatus?.configured && relayStatus?.mode === 'vercel_relay');
  const canOneClickGoogle = Boolean(vercelRelayReady || ytStatus?.client_secrets_configured);

  const handleModalGoogleConnect = async () => {
    if (!engineConnected) {
      return onNotify('Pehle step 1 mein apna Local PC Studio Engine connect karein.', 'err');
    }
    if (vercelRelayReady) {
      try {
        window.localStorage.removeItem(PENDING_GOOGLE_RELAY_KEY);
      } catch {
        // ignore storage error
      }
      setYtSigningIn(true);
      openGoogleOAuthPopup(`${window.location.origin}/api/oauth/google/start`);
      onNotify('Google login window khul gaya hai — apna account aur YouTube channel select karein.');
      return;
    }
    if (!ytStatus?.client_secrets_configured) {
      onClose();
      onNavigate('publish');
      return;
    }
    setYtSigningIn(true);
    try {
      const res = await api.startYoutubeOAuth(resolveYoutubeOAuthRedirectUri());
      openGoogleOAuthPopup(res.auth_url);
      onNotify('Google login window khul gaya hai — apna account aur YouTube channel select karein.');
    } catch (e: any) {
      setYtSigningIn(false);
      onNotify(e.message, 'err');
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 backdrop-blur-md">
      <div className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-white/15 bg-[#0D111A] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] bg-[#080B10] px-6 py-4">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-emerald-300">
              <ShieldCheck className="h-3 w-3" /> Per-User Private Workspace (Vercel + Local PC)
            </div>
            <h2 className="mt-1.5 text-lg font-extrabold text-white">
              Connect Your System, Gemini Key, YouTube &amp; OBS
            </h2>
            <p className="text-[11px] text-slate-400">
              Har user apna khud ka local engine, apni Gemini API key, apna OBS aur apna YouTube account connect karta hai — kisi aur ki key ya channel share nahi hota.
            </p>
          </div>
          <button onClick={onClose} className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-4 overflow-y-auto p-6 text-xs">
          {/* Card 1: Local PC Studio Engine */}
          <div className="studio-card rounded-2xl border border-white/10 p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <div className={`rounded-xl p-2 ${isLocalEngine ? 'bg-emerald-500/20 text-emerald-300' : 'bg-amber-500/15 text-amber-300'}`}>
                  <Laptop className="h-5 w-5" />
                </div>
                <div>
                  <div className="text-sm font-bold text-white">1. Connect Your PC Studio Engine (FFmpeg, GPU &amp; OBS Bridge)</div>
                  <div className="text-[11px] text-slate-400">
                    Video rendering, GPU encoding, Faster-Whisper, aur OBS (<code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">127.0.0.1:4455</code>) directly aapke apne computer par chalte hain.
                  </div>
                </div>
              </div>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 font-bold ${
                  engineConnected
                    ? isLocalEngine
                      ? 'bg-emerald-500/20 text-emerald-300'
                      : 'bg-sky-500/20 text-sky-300'
                    : 'bg-rose-500/20 text-rose-300'
                }`}
              >
                {engineConnected ? <CheckCircle2 className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
                {engineConnected
                  ? isLocalEngine
                    ? 'Your Local PC Connected'
                    : 'Cloud BYOK API Connected'
                  : 'Engine Not Detected'}
              </span>
            </div>

            <div className="flex flex-wrap gap-2">
              <input
                value={engineInput}
                onChange={(e) => setEngineInput(e.target.value)}
                placeholder="http://127.0.0.1:3000"
                className="studio-input min-w-[220px] flex-1 rounded-xl px-3 py-2 font-mono"
              />
              <StudioButton
                variant="primary"
                size="sm"
                disabled={probing}
                onClick={() => handleTestAndConnectEngine()}
              >
                {probing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                Test &amp; Connect Engine
              </StudioButton>
              {isRemoteSite && (
                <StudioButton
                  variant="secondary"
                  size="sm"
                  disabled={probing}
                  onClick={() => handleTestAndConnectEngine(DEFAULT_LOCAL_ENGINE_URL)}
                >
                  <Cpu className="h-3.5 w-3.5 text-emerald-400" /> Auto-Detect 127.0.0.1:3000
                </StudioButton>
              )}
              {getApiBase() && (
                <StudioButton variant="ghost" size="sm" onClick={handleResetSameOrigin}>
                  Reset Default
                </StudioButton>
              )}
            </div>

            <div className="rounded-xl bg-black/30 px-3.5 py-3 text-[11px] text-slate-300 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold text-indigo-300">
                  Option 1 Hybrid Mode (Zero Server Wait • Local Folder Export &amp; GPU Speed):
                </div>
                {isRemoteSite && !engineConnected && (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                    <Loader2 className="h-3 w-3 animate-spin" /> Listening on 127.0.0.1:3000...
                  </span>
                )}
              </div>
              <div>
                1) Apne Windows PC par <strong>CreatorStudioAI.exe</strong> download aur run karein (ya folder mein <code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">start_desktop.bat</code> / <code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">start_dashboard.bat</code> chalayein).<br />
                2) Jaise hi local engine <code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">http://127.0.0.1:3000</code> start hoga, yeh page apne aap connect ho jayega &mdash; aur video editing, folder exports, aur OBS aapke PC par chalenge!
              </div>
              {desktopDownloadUrl ? (
                <div className="pt-1">
                  <a
                    href={desktopDownloadUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2 font-bold text-emerald-200 hover:bg-emerald-500/25"
                  >
                    <Download className="h-3.5 w-3.5" /> Download Windows PC Engine (.zip / .exe)
                  </a>
                </div>
              ) : isRemoteSite && !engineConnected ? (
                <div className="text-[10px] text-amber-300/90">
                  Site Owner Tip: Vercel me <code className="rounded bg-white/10 px-1 py-0.5 font-mono">VITE_ENGINE_DOWNLOAD_URL</code> set karne par yahan direct 1-click Download button dikhega.
                </div>
              ) : null}
            </div>
          </div>

          {/* Card 2: Personal Gemini API Key (BYOK) */}
          <div className="studio-card rounded-2xl border border-indigo-500/25 p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <div className="rounded-xl bg-indigo-500/20 p-2 text-indigo-300">
                  <KeyRound className="h-5 w-5" />
                </div>
                <div>
                  <div className="text-sm font-bold text-white">2. Your Personal Gemini API Key (BYOK — Free Tier)</div>
                  <div className="text-[11px] text-slate-400">
                    Aapki key sirf aapke browser (<code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">localStorage</code> + <code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">X-Gemini-Api-Key</code>) mein save hoti hai. Site owner ki key kabhi share nahi hoti.
                  </div>
                </div>
              </div>
              <span
                className={`rounded-full px-3 py-1 font-bold ${
                  hasBrowserKey || geminiSettings?.has_api_key
                    ? 'bg-emerald-500/20 text-emerald-300'
                    : 'bg-white/5 text-slate-400'
                }`}
              >
                {hasBrowserKey
                  ? 'Your Browser Key Active'
                  : geminiSettings?.has_api_key
                    ? `Local Key (${geminiSettings.key_source})`
                    : 'No Key Entered'}
              </span>
            </div>

            <div className="flex flex-wrap gap-2">
              <input
                type="password"
                value={geminiKeyInput}
                onChange={(e) => setGeminiKeyInput(e.target.value)}
                placeholder="Paste YOUR Google AI Studio key (AIzaSy...)..."
                className="studio-input min-w-[240px] flex-1 rounded-xl px-3.5 py-2"
              />
              <StudioButton variant="ai" size="sm" onClick={handleSaveMyGeminiKey}>
                <KeyRound className="h-3.5 w-3.5" /> Save My Gemini Key
              </StudioButton>
              {(hasBrowserKey || geminiSettings?.has_api_key) && (
                <StudioButton variant="danger" size="sm" onClick={handleClearMyGeminiKey}>
                  <Trash2 className="h-3.5 w-3.5" /> Clear
                </StudioButton>
              )}
              <a
                href="https://aistudio.google.com/apikey"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2 font-semibold text-sky-300 hover:bg-white/10"
              >
                Get Free Key <ExternalLink className="h-3 w-3" />
              </a>
            </div>
          </div>

          {/* Cards 3 & 4: User's Own YouTube Channel & OBS Studio */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="studio-card flex flex-col justify-between gap-3 rounded-2xl border border-white/10 p-5">
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-sm font-bold text-white">
                    <Youtube className="h-4 w-4 text-rose-400" /> 3. Your YouTube Channel
                  </span>
                  <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${ytConnected || ytStatus?.connected ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/5 text-slate-400'}`}>
                    {ytStatus?.selected_channel_title
                      ? ytStatus.selected_channel_title
                      : ytConnected || ytStatus?.connected
                        ? 'Connected'
                        : 'Not Connected'}
                  </span>
                </div>
                <p className="text-[11px] text-slate-400">
                  Google account se login karke apna YouTube channel ya Brand channel choose karein aur direct upload karein.
                </p>
                {Array.isArray(ytStatus?.channels) && ytStatus.channels.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 pt-0.5">
                    {ytStatus.channels.map((ch: any) => (
                      <button
                        key={ch.id}
                        type="button"
                        onClick={() =>
                          api
                            .selectYoutubeChannel(ch.id)
                            .then((next) => {
                              setYtStatus(next);
                              onEngineConnected().catch(() => {});
                              onNotify(`Selected channel: ${ch.title}`);
                            })
                            .catch((e: any) => onNotify(e.message, 'err'))
                        }
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold transition ${
                          ch.id === ytStatus.selected_channel_id
                            ? 'border-emerald-500/60 bg-emerald-500/20 text-emerald-200'
                            : 'border-white/10 bg-white/5 text-slate-300 hover:bg-white/10'
                        }`}
                      >
                        {ch.title}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                <GoogleSignInButton
                  size="sm"
                  loading={ytSigningIn}
                  onClick={handleModalGoogleConnect}
                  label={
                    canOneClickGoogle
                      ? ytStatus?.connected
                        ? 'Add Google Account'
                        : 'Continue with Google'
                      : 'Setup Google Login'
                  }
                />
                <StudioButton
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    onClose();
                    onNavigate('publish');
                  }}
                >
                  <Youtube className="h-3.5 w-3.5 text-rose-400" /> Upload &amp; Channels
                </StudioButton>
              </div>
            </div>

            <div className="studio-card flex flex-col justify-between gap-3 rounded-2xl border border-white/10 p-5">
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-sm font-bold text-white">
                    <Radio className="h-4 w-4 text-pink-400" /> 4. Your OBS Studio Live
                  </span>
                  <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${obsConnected ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/5 text-slate-400'}`}>
                    {obsConnected ? 'OBS Connected' : isLocalEngine ? 'OBS Offline' : 'Needs Local PC'}
                  </span>
                </div>
                <p className="text-[11px] text-slate-400">
                  Apne computer ke OBS Studio (<code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">Tools &rarr; WebSocket Server</code>, port <code className="rounded bg-white/10 px-1 py-0.5 font-mono text-[10px] text-slate-200">4455</code>) ko connect karke live 9:16 Shorts banayein.
                </p>
              </div>
              <StudioButton
                variant="secondary"
                size="sm"
                onClick={() => {
                  onClose();
                  onNavigate('obs_live');
                }}
              >
                <Radio className="h-3.5 w-3.5 text-pink-400" /> Open OBS Live Shorts
              </StudioButton>
            </div>
          </div>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-white/[0.08] bg-[#080B10] px-6 py-3.5 text-[11px] text-slate-400">
          <span>All API keys, OAuth tokens, videos &amp; OBS stay isolated to YOUR own browser / computer.</span>
          <StudioButton variant="primary" size="sm" onClick={onClose}>
            Done
          </StudioButton>
        </div>
      </div>
    </div>
  );
};
