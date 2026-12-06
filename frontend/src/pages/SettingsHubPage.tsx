import React, { useState } from 'react';
import { Cpu, KeyRound, Keyboard, Youtube } from 'lucide-react';
import { SystemSettingsPage } from './SystemSettingsPage';
import { GeminiSettingsPage } from './GeminiSettingsPage';
import { StudioButton } from '../components/ui/StudioUI';

interface SettingsHubPageProps {
  hardware: any;
  ollama: any;
  storage: any;
  onRefreshAll: () => Promise<void>;
  onOpenShortcuts: () => void;
  onOpenPublish?: () => void;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const SettingsHubPage: React.FC<SettingsHubPageProps> = ({
  hardware,
  ollama,
  storage,
  onRefreshAll,
  onOpenShortcuts,
  onOpenPublish,
  onNotify,
}) => {
  const [tab, setTab] = useState<'system' | 'gemini'>('system');

  return (
    <div className="space-y-4">
      <div className="studio-card flex flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-3.5">
        <div className="studio-well flex flex-wrap gap-1 rounded-xl p-1">
          <button
            onClick={() => setTab('system')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              tab === 'system' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <Cpu className="h-3.5 w-3.5" /> Workspace, Hardware &amp; Ollama
          </button>
          <button
            onClick={() => setTab('gemini')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              tab === 'gemini' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <KeyRound className="h-3.5 w-3.5" /> Gemini Free-Tier API &amp; Quotas
          </button>
          {onOpenPublish && (
            <button
              onClick={onOpenPublish}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold text-rose-300 transition hover:bg-rose-500/15 hover:text-rose-200"
            >
              <Youtube className="h-3.5 w-3.5 text-rose-400" /> YouTube Channel Connect
            </button>
          )}
        </div>

        <StudioButton variant="secondary" size="sm" onClick={onOpenShortcuts}>
          <Keyboard className="h-3.5 w-3.5 text-indigo-400" /> Keyboard Shortcuts (?)
        </StudioButton>
      </div>

      {tab === 'system' && (
        <SystemSettingsPage
          hardware={hardware}
          ollama={ollama}
          storage={storage}
          onRefreshAll={onRefreshAll}
          onNotify={onNotify}
        />
      )}

      {tab === 'gemini' && <GeminiSettingsPage onRefreshGlobal={onRefreshAll} onNotify={onNotify} />}
    </div>
  );
};
