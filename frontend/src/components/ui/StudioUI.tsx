import React from 'react';
import { Keyboard, X } from 'lucide-react';

interface StudioButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'ai' | 'secondary' | 'ghost' | 'danger' | 'success';
  size?: 'xs' | 'sm' | 'md';
}

export const StudioButton: React.FC<StudioButtonProps> = ({
  variant = 'secondary',
  size = 'sm',
  className = '',
  children,
  ...rest
}) => {
  const sizes = {
    xs: 'px-2.5 py-1 text-[11px] rounded-md',
    sm: 'px-3 py-1.5 text-xs rounded-lg',
    md: 'px-4 py-2 text-xs rounded-xl',
  }[size];

  const variants = {
    primary:
      'bg-blue-600 text-white hover:bg-blue-500 border border-blue-400/35 font-semibold shadow-sm shadow-blue-950/50',
    ai: 'bg-gradient-to-r from-indigo-600 via-blue-600 to-violet-600 text-white hover:brightness-110 border border-indigo-400/40 font-semibold shadow-md shadow-indigo-950/60',
    secondary:
      'bg-[#171D29] text-slate-200 hover:bg-[#202838] border border-white/[0.09] font-medium',
    ghost:
      'bg-transparent text-slate-300 hover:bg-white/[0.06] hover:text-white border border-transparent font-medium',
    danger:
      'bg-rose-500/15 text-rose-300 hover:bg-rose-500/25 border border-rose-500/30 font-semibold',
    success:
      'bg-emerald-600 text-white hover:bg-emerald-500 border border-emerald-400/35 font-semibold shadow-sm shadow-emerald-950/50',
  }[variant];

  return (
    <button
      {...rest}
      className={`inline-flex items-center justify-center gap-1.5 transition-all active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45 ${sizes} ${variants} ${className}`}
    >
      {children}
    </button>
  );
};

interface StatusPillProps {
  tone?: 'ok' | 'warn' | 'err' | 'active' | 'ai' | 'neutral';
  children: React.ReactNode;
  className?: string;
}

export const StatusPill: React.FC<StatusPillProps> = ({ tone = 'neutral', children, className = '' }) => {
  const styles = {
    ok: 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300',
    warn: 'border-amber-500/30 bg-amber-500/15 text-amber-300',
    err: 'border-rose-500/30 bg-rose-500/15 text-rose-300',
    active: 'border-blue-500/35 bg-blue-500/15 text-blue-300',
    ai: 'border-violet-500/35 bg-violet-500/15 text-violet-200',
    neutral: 'border-white/10 bg-[#171D29] text-slate-300',
  }[tone];

  return (
    <span className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium ${styles} ${className}`}>
      {children}
    </span>
  );
};

export const KbdBadge: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <kbd className="rounded border border-white/15 bg-[#090C12] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-300 shadow-inner">
    {children}
  </kbd>
);

interface EmptyStateProps {
  icon: React.FC<{ className?: string }>;
  title: string;
  description: string;
  action?: React.ReactNode;
}

export const EmptyState: React.FC<EmptyStateProps> = ({ icon: Icon, title, description, action }) => (
  <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-white/10 bg-[#080A0F] px-6 py-12 text-center">
    <div className="mb-3 rounded-xl border border-white/10 bg-[#121620] p-3 text-indigo-400 shadow-inner">
      <Icon className="h-6 w-6" />
    </div>
    <h3 className="text-sm font-semibold text-white">{title}</h3>
    <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-400">{description}</p>
    {action && <div className="mt-4">{action}</div>}
  </div>
);

interface ShortcutsModalProps {
  open: boolean;
  onClose: () => void;
}

const SHORTCUT_GROUPS: Array<{ title: string; items: Array<{ key: string; desc: string }> }> = [
  {
    title: 'Playback & Transport',
    items: [
      { key: 'Space / K', desc: 'Play / Pause monitor preview' },
      { key: 'J / L', desc: 'Play slower / shuttle faster (0.5x–2x)' },
      { key: 'Left / Right', desc: 'Step 1 frame backward / forward' },
      { key: 'G', desc: 'Toggle social Safe-Area guide overlay' },
      { key: 'B', desc: 'Toggle Before / After split wipe comparison' },
    ],
  },
  {
    title: 'Timeline Editing Tools',
    items: [
      { key: 'V', desc: 'Pointer / Select & Move tool' },
      { key: 'C', desc: 'Razor Blade tool (click clip to cut)' },
      { key: 'S', desc: 'Split selected clip at playhead' },
      { key: 'I / O', desc: 'Trim clip In / Out edge to playhead' },
      { key: 'Ctrl + D', desc: 'Duplicate selected timeline clip' },
      { key: 'Delete', desc: 'Ripple delete selected timeline clip' },
    ],
  },
  {
    title: 'Studio & History',
    items: [
      { key: 'Ctrl + K', desc: 'Open Global Command Palette' },
      { key: 'Ctrl + Z', desc: 'Undo last timeline edit' },
      { key: 'Ctrl + Y / Shift+Z', desc: 'Redo timeline edit' },
      { key: '?', desc: 'Open / Close keyboard shortcuts reference' },
    ],
  },
];

export const ShortcutsModal: React.FC<ShortcutsModalProps> = ({ open, onClose }) => {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-md" onClick={onClose}>
      <div
        onClick={(e) => e.stopPropagation()}
        className="animate-studio-in w-full max-w-xl rounded-2xl border border-white/10 bg-[#0D1017] p-5 shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-white/[0.08] pb-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Keyboard className="h-4 w-4 text-indigo-400" /> Creator Studio Keyboard Shortcuts
          </div>
          <button onClick={onClose} className="rounded-lg p-1 text-slate-400 hover:bg-white/5 hover:text-white">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          {SHORTCUT_GROUPS.map((grp) => (
            <div key={grp.title} className="studio-well rounded-xl p-3">
              <div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-indigo-300">{grp.title}</div>
              <div className="divide-y divide-white/[0.05] text-xs">
                {grp.items.map((s) => (
                  <div key={s.key} className="flex items-center justify-between gap-2 py-1.5">
                    <span className="text-[11px] text-slate-300">{s.desc}</span>
                    <kbd className="shrink-0 rounded border border-white/15 bg-[#141923] px-2 py-0.5 font-mono text-[10px] font-semibold text-blue-300">
                      {s.key}
                    </kbd>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
