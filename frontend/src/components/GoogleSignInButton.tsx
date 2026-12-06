import React from 'react';
import { Loader2 } from 'lucide-react';
import { api } from '../api/client';

export const PENDING_GOOGLE_RELAY_KEY = 'csai_pending_google_relay';

export function openGoogleOAuthPopup(authUrl: string): Window | null {
  const width = 540;
  const height = 700;
  const left = Math.max(0, Math.round((window.screen.width - width) / 2));
  const top = Math.max(0, Math.round((window.screen.height - height) / 2));
  const features = `width=${width},height=${height},left=${left},top=${top},resizable=yes,scrollbars=yes`;
  const popup = window.open(authUrl, 'csai_google_oauth', features);
  if (!popup) {
    return window.open(authUrl, '_blank');
  }
  try {
    popup.focus();
  } catch {
    // ignore focus errors under cross-origin restrictions
  }
  return popup;
}

export async function consumePendingGoogleRelayToken(): Promise<any | null> {
  try {
    const raw = window.localStorage.getItem(PENDING_GOOGLE_RELAY_KEY);
    if (!raw) return null;
    window.localStorage.removeItem(PENDING_GOOGLE_RELAY_KEY);
    const parsed = JSON.parse(raw);
    if (!parsed?.credentials?.token) return null;
    if (parsed.ts && Date.now() - Number(parsed.ts) > 5 * 60 * 1000) return null;
    return await api.importYoutubeOAuthToken(parsed.credentials);
  } catch {
    return null;
  }
}

export const GoogleLogoIcon: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg viewBox="0 0 24 24" className={className} aria-hidden="true">
    <path
      fill="#4285F4"
      d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
    />
    <path
      fill="#34A853"
      d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"
    />
    <path
      fill="#FBBC05"
      d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"
    />
    <path
      fill="#EA4335"
      d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"
    />
  </svg>
);

interface GoogleSignInButtonProps {
  onClick: () => void;
  loading?: boolean;
  label?: string;
  size?: 'sm' | 'md';
  className?: string;
}

export const GoogleSignInButton: React.FC<GoogleSignInButtonProps> = ({
  onClick,
  loading = false,
  label = 'Continue with Google',
  size = 'md',
  className = '',
}) => (
  <button
    type="button"
    onClick={onClick}
    disabled={loading}
    className={`inline-flex items-center justify-center gap-2 rounded-xl border border-slate-200 bg-white font-semibold text-slate-900 shadow-sm transition hover:bg-slate-100 disabled:opacity-60 ${
      size === 'sm' ? 'px-3.5 py-2 text-xs' : 'px-4 py-2.5 text-xs sm:text-sm'
    } ${className}`}
  >
    {loading ? <Loader2 className="h-4 w-4 animate-spin text-slate-700" /> : <GoogleLogoIcon className="h-4 w-4 shrink-0" />}
    <span>{label}</span>
  </button>
);
