import React, { useEffect, useState } from 'react';
import { Bot, Clock, RefreshCw, RotateCcw, StopCircle } from 'lucide-react';
import { AgentInfo, AgentLog, JobRecord } from '../types';
import { api, formatEta } from '../api/client';

interface AgentsPageProps {
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const AgentsPage: React.FC<AgentsPageProps> = ({ onNotify }) => {
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [logs, setLogs] = useState<AgentLog[]>([]);

  const load = async () => {
    const res = await api.agents();
    setAgents(res.agents);
    setJobs(res.jobs);
    setLogs(res.logs);
  };

  useEffect(() => {
    load();
    const id = setInterval(load, 2500);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2.5 text-xl font-bold tracking-tight text-white">
            <Bot className="h-5 w-5 text-indigo-400" /> AI Multi-Agent Orchestrator
          </h1>
          <p className="mt-1 text-xs text-slate-400">
            14 specialized agents coordinating via structured schemas, SQLite WAL queues, ETA monitoring, cancellation &amp; retry.
          </p>
        </div>
        <button
          onClick={load}
          className="flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2 text-xs font-semibold text-slate-200 transition hover:bg-white/10"
        >
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {agents.map((ag) => (
          <div key={ag.name} className="studio-card rounded-2xl p-4 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-slate-100">{ag.name}</span>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                  ag.status === 'working'
                    ? 'border border-emerald-500/40 bg-emerald-500/20 text-emerald-300'
                    : 'border border-white/10 bg-white/5 text-slate-400'
                }`}
              >
                {ag.status}
              </span>
            </div>
            <p className="mt-1.5 text-slate-400 leading-relaxed">{ag.role}</p>
            <div className="mt-2.5 text-[11px] font-medium text-indigo-300">Engine: {ag.engine}</div>
            {ag.current_task && (
              <div className="mt-1 truncate rounded-lg bg-emerald-500/10 px-2 py-1 text-[11px] text-emerald-300">
                Running: {ag.current_task}
              </div>
            )}
          </div>
        ))}
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <div className="studio-card rounded-2xl p-5">
          <h2 className="text-sm font-bold text-white">Task Queue ({jobs.length})</h2>
          <div className="mt-3.5 max-h-96 space-y-2.5 overflow-y-auto pr-1 text-xs">
            {jobs.map((j) => {
              const running = j.status === 'running' || j.status === 'queued';
              return (
                <div key={j.id} className="studio-well rounded-xl p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-slate-100">{j.title}</span>
                    <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-300">
                      {j.status}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                    <span>{j.agent_name} • {j.stage}</span>
                    <span className="flex items-center gap-2 font-mono tabular-nums">
                      <Clock className="h-3 w-3" />
                      {formatEta(j.result?.elapsed_seconds)}
                      {running && j.result?.eta_seconds != null && ` (ETA ~${formatEta(j.result.eta_seconds)})`}
                      • {Math.round(j.progress)}%
                    </span>
                  </div>
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-900">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-cyan-400 transition-all"
                      style={{ width: `${j.progress}%` }}
                    />
                  </div>
                  {j.error_text && <div className="mt-1.5 text-rose-400">{j.error_text}</div>}
                  <div className="mt-2.5 flex gap-2">
                    {running && (
                      <button
                        onClick={async () => {
                          await api.cancelJob(j.id);
                          await load();
                          onNotify('Job cancellation requested.');
                        }}
                        className="flex items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/15 px-2.5 py-1 text-rose-300 transition hover:bg-rose-500/25"
                      >
                        <StopCircle className="h-3 w-3" /> Cancel
                      </button>
                    )}
                    {(j.status === 'failed' || j.status === 'cancelled') && (
                      <button
                        onClick={async () => {
                          await api.retryJob(j.id);
                          await load();
                          onNotify('Retried job.');
                        }}
                        className="flex items-center gap-1 rounded-lg border border-indigo-400/30 bg-indigo-500/20 px-2.5 py-1 text-indigo-200 transition hover:bg-indigo-500/30"
                      >
                        <RotateCcw className="h-3 w-3" /> Retry
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="studio-card rounded-2xl p-5">
          <h2 className="text-sm font-bold text-white">Structured Agent Communication Log</h2>
          <div className="mt-3.5 max-h-96 space-y-1.5 overflow-y-auto pr-1 font-mono text-[11px]">
            {logs.map((l) => (
              <div key={l.id} className="studio-well rounded-lg px-3 py-2">
                <span className="font-semibold text-indigo-300">[{l.agent_name}]</span>{' '}
                <span className={l.level === 'ERROR' ? 'text-rose-400' : l.level === 'WARN' ? 'text-amber-300' : 'text-slate-200'}>
                  {l.message}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
