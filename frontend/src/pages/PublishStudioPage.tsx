import React, { useState } from 'react';
import { CalendarClock, Film, History, UploadCloud } from 'lucide-react';
import { VideoRecord } from '../types';
import { YouTubePublishPage } from './YouTubePublishPage';

export type PublishStudioTab = 'publish' | 'ready' | 'scheduled' | 'history';

interface PublishStudioPageProps {
  videos: VideoRecord[];
  initialVideo?: VideoRecord | null;
  onRefreshLibrary: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

export const PublishStudioPage: React.FC<PublishStudioPageProps> = ({
  videos,
  initialVideo,
  onRefreshLibrary,
  onNotify,
}) => {
  const [subMode, setSubMode] = useState<PublishStudioTab>('publish');
  const [counts, setCounts] = useState({ ready: 0, scheduled: 0, published: 0 });

  return (
    <div className="space-y-4">
      <div className="studio-card flex flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-3.5">
        <div>
          <h1 className="text-base font-bold text-white">YouTube Channel &amp; Publish Studio</h1>
          <p className="text-[11px] text-slate-400">
            Track banadi hui videos, live rendering builds, scheduled drops &amp; Google OAuth uploads ek hi studio me.
          </p>
        </div>
        <div className="studio-well flex flex-wrap rounded-xl p-1 text-xs">
          <button
            onClick={() => setSubMode('publish')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition ${
              subMode === 'publish' ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <UploadCloud className="h-3.5 w-3.5" /> YouTube Upload
          </button>
          <button
            onClick={() => setSubMode('ready')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition ${
              subMode === 'ready' ? 'bg-gradient-to-r from-emerald-600 to-teal-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <Film className="h-3.5 w-3.5" /> Ready Videos ({counts.ready})
          </button>
          <button
            onClick={() => setSubMode('scheduled')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition ${
              subMode === 'scheduled' ? 'bg-gradient-to-r from-violet-600 to-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <CalendarClock className="h-3.5 w-3.5" /> Scheduled ({counts.scheduled})
          </button>
          <button
            onClick={() => setSubMode('history')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition ${
              subMode === 'history' ? 'bg-gradient-to-r from-rose-600 to-red-600 text-white shadow' : 'text-slate-400 hover:text-white'
            }`}
          >
            <History className="h-3.5 w-3.5" /> Upload History ({counts.published})
          </button>
        </div>
      </div>

      <YouTubePublishPage
        mode={subMode}
        onModeChange={setSubMode}
        onCountsChange={setCounts}
        videos={videos}
        initialVideo={initialVideo}
        onRefreshLibrary={onRefreshLibrary}
        onNotify={onNotify}
      />
    </div>
  );
};
