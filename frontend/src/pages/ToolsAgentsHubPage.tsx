import React, { useState } from 'react';
import { Bot, Sliders, Wrench } from 'lucide-react';
import { PageId, VideoRecord } from '../types';
import { AgentControlCenterPage } from './AgentControlCenterPage';
import { ToolsDependenciesPage } from './ToolsDependenciesPage';
import { AgentsPage } from './AgentsPage';

interface ToolsAgentsHubPageProps {
  videos: VideoRecord[];
  hardware: any;
  onOpenTimeline: (projectId: string) => void;
  onOpenPage: (page: PageId) => void;
  onRefreshLibrary: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const ToolsAgentsHubPage: React.FC<ToolsAgentsHubPageProps> = ({
  videos,
  hardware,
  onOpenTimeline,
  onOpenPage,
  onRefreshLibrary,
  onNotify,
}) => {
  const [tab, setTab] = useState<'orchestrator' | 'tools' | 'queue'>('orchestrator');
  const [complexity, setComplexity] = useState<'simplified' | 'advanced'>('simplified');

  return (
    <div className="space-y-4">
      <div className="studio-card flex flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-3.5">
        <div className="studio-well flex flex-wrap gap-1 rounded-xl p-1">
          <button
            onClick={() => setTab('orchestrator')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              tab === 'orchestrator' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <Bot className="h-3.5 w-3.5" /> AI Agents &amp; Workflows
          </button>
          <button
            onClick={() => setTab('tools')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              tab === 'tools' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <Wrench className="h-3.5 w-3.5" /> Tools, Codecs &amp; AI Models
          </button>
          {complexity === 'advanced' && (
            <button
              onClick={() => setTab('queue')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                tab === 'queue' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
              }`}
            >
              <Sliders className="h-3.5 w-3.5" /> Raw Worker Queue
            </button>
          )}
        </div>

        <div className="studio-well flex items-center gap-1 rounded-xl p-1 text-xs">
          <button
            onClick={() => {
              setComplexity('simplified');
              if (tab === 'queue') setTab('orchestrator');
            }}
            className={`rounded-lg px-2.5 py-1 font-semibold transition ${
              complexity === 'simplified' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'
            }`}
          >
            Simplified View
          </button>
          <button
            onClick={() => setComplexity('advanced')}
            className={`rounded-lg px-2.5 py-1 font-semibold transition ${
              complexity === 'advanced' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'
            }`}
          >
            Advanced View
          </button>
        </div>
      </div>

      {tab === 'orchestrator' && (
        <AgentControlCenterPage
          videos={videos}
          hardware={hardware}
          onOpenTimeline={onOpenTimeline}
          onOpenPage={(p) => {
            if (p === 'tools_agents') setTab('tools');
            else onOpenPage(p);
          }}
          onRefreshLibrary={onRefreshLibrary}
          onNotify={onNotify}
        />
      )}

      {tab === 'tools' && <ToolsDependenciesPage onNotify={onNotify} />}

      {tab === 'queue' && <AgentsPage onNotify={onNotify} />}
    </div>
  );
};
