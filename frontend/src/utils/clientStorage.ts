/**
 * Client-device persistent storage helpers so user preferences, project metadata backups,
 * and optional BYOK Gemini API keys remain stored on the user's own computer across
 * desktop rebuilds, restarts, and cloud/Vercel frontend hosting.
 */

const GEMINI_KEY_STORAGE = 'csai_gemini_byok_key';
const GEMINI_PREFS_STORAGE = 'csai_gemini_client_prefs';
const CLIENT_BYOK_OPTIN = 'csai_keep_key_in_browser';
const ENGINE_BASE_STORAGE = 'csai_engine_base_url';
const CLIENT_SESSION_STORAGE = 'csai_client_session_id';

export const DEFAULT_LOCAL_ENGINE_URL = 'http://127.0.0.1:3000';

export function getDesktopDownloadUrl(): string {
  const raw = (((import.meta as any).env?.VITE_ENGINE_DOWNLOAD_URL as string) || '').trim();
  if (!raw) return '';
  if (raw.startsWith('https://') || raw.startsWith('http://') || raw.startsWith('/')) {
    return raw;
  }
  return '';
}

export function isRemoteWebOrigin(): boolean {
  if (typeof window === 'undefined') return false;
  const h = window.location.hostname.toLowerCase();
  return h !== '127.0.0.1' && h !== 'localhost';
}

export function getEngineBaseUrl(): string {
  try {
    const saved = (window.localStorage.getItem(ENGINE_BASE_STORAGE) || '').trim().replace(/\/$/, '');
    if (saved) return saved;
  } catch {
    // ignore storage restriction
  }
  const envBase = (((import.meta as any).env?.VITE_API_BASE as string) || '').trim().replace(/\/$/, '');
  if (envBase) return envBase;
  return '';
}

export function setEngineBaseUrl(url: string): void {
  try {
    const cleaned = url.trim().replace(/\/$/, '');
    if (!cleaned) {
      window.localStorage.removeItem(ENGINE_BASE_STORAGE);
    } else {
      window.localStorage.setItem(ENGINE_BASE_STORAGE, cleaned);
    }
  } catch {
    // ignore
  }
}

export function getClientSessionId(): string {
  try {
    let sid = (window.localStorage.getItem(CLIENT_SESSION_STORAGE) || '').trim();
    if (!sid || !/^[A-Za-z0-9_-]{8,64}$/.test(sid)) {
      const rand = typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID().replace(/-/g, '')
        : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
      sid = `csai_${rand}`.slice(0, 40);
      window.localStorage.setItem(CLIENT_SESSION_STORAGE, sid);
    }
    return sid;
  } catch {
    return 'csai_ephemeral_browser';
  }
}

export interface ClientGeminiPrefs {
  enabled?: boolean;
  selected_model?: string;
  local_fallback_enabled?: boolean;
  allow_cloud_media_upload?: boolean;
}

export function isBrowserByokEnabled(): boolean {
  try {
    const v = window.localStorage.getItem(CLIENT_BYOK_OPTIN);
    return v === null ? true : v === 'true';
  } catch {
    return true;
  }
}

export function setBrowserByokEnabled(enabled: boolean): void {
  try {
    window.localStorage.setItem(CLIENT_BYOK_OPTIN, enabled ? 'true' : 'false');
    if (!enabled) {
      window.localStorage.removeItem(GEMINI_KEY_STORAGE);
    }
  } catch {
    // ignore storage restriction
  }
}

export function getClientGeminiKey(): string {
  if (!isBrowserByokEnabled()) return '';
  try {
    return (window.localStorage.getItem(GEMINI_KEY_STORAGE) || '').trim();
  } catch {
    return '';
  }
}

export function setClientGeminiKey(apiKey: string): void {
  try {
    const cleaned = apiKey.trim();
    if (!cleaned || !isBrowserByokEnabled()) {
      window.localStorage.removeItem(GEMINI_KEY_STORAGE);
      return;
    }
    window.localStorage.setItem(GEMINI_KEY_STORAGE, cleaned);
  } catch {
    // ignore storage quota
  }
}

export function saveClientGeminiPrefs(prefs: ClientGeminiPrefs): void {
  try {
    window.localStorage.setItem(GEMINI_PREFS_STORAGE, JSON.stringify(prefs));
  } catch {
    // ignore
  }
}

export function loadClientGeminiPrefs(): ClientGeminiPrefs | null {
  try {
    const raw = window.localStorage.getItem(GEMINI_PREFS_STORAGE);
    return raw ? (JSON.parse(raw) as ClientGeminiPrefs) : null;
  } catch {
    return null;
  }
}

export async function getClientStorageQuota(): Promise<{ opfsSupported: boolean; quotaMb: number | null; usageMb: number | null }> {
  const opfsSupported = Boolean(typeof navigator !== 'undefined' && navigator.storage && 'getDirectory' in navigator.storage);
  try {
    if (navigator?.storage?.estimate) {
      const est = await navigator.storage.estimate();
      return {
        opfsSupported,
        quotaMb: est.quota ? Math.round(est.quota / (1024 * 1024)) : null,
        usageMb: est.usage ? Number((est.usage / (1024 * 1024)).toFixed(2)) : 0,
      };
    }
  } catch {
    // ignore
  }
  return { opfsSupported, quotaMb: null, usageMb: null };
}
