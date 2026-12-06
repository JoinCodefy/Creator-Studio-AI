import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  CalendarClock,
  CheckCircle2,
  Clapperboard,
  Clock,
  Copy,
  ExternalLink,
  FileJson,
  Film,
  KeyRound,
  Loader2,
  Lock,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  Trash2,
  Upload,
  UploadCloud,
  Users,
  Wand2,
  X,
  Youtube,
} from 'lucide-react';
import { VideoRecord } from '../types';
import { api, apiUrl, formatDuration, resolveYoutubeOAuthRedirectUri } from '../api/client';
import {
  GoogleSignInButton,
  PENDING_GOOGLE_RELAY_KEY,
  consumePendingGoogleRelayToken,
  openGoogleOAuthPopup,
} from '../components/GoogleSignInButton';
import {
  DailyActivityPoint,
  StudioOverviewSummary,
  YouTubeStudioCharts,
  formatCountdownUntil,
} from '../components/YouTubeStudioCharts';

export type PublishStudioMode = 'publish' | 'ready' | 'scheduled' | 'history';

interface YouTubePublishPageProps {
  mode: PublishStudioMode;
  onModeChange?: (mode: PublishStudioMode) => void;
  onCountsChange?: (counts: { ready: number; scheduled: number; published: number }) => void;
  videos: VideoRecord[];
  initialVideo?: VideoRecord | null;
  onRefreshLibrary: () => Promise<void>;
  onNotify: (msg: string, type?: 'ok' | 'err') => void;
}

const DEFAULT_SUMMARY: StudioOverviewSummary = {
  ready_created_count: 0,
  shorts_ready_count: 0,
  landscape_ready_count: 0,
  raw_library_count: 0,
  in_progress_count: 0,
  scheduled_count: 0,
  published_count: 0,
  failed_count: 0,
  completion_rate: 100,
};

function defaultLocalDatetimeValue(hoursAhead = 2): string {
  const dt = new Date(Date.now() + hoursAhead * 3600 * 1000);
  dt.setMinutes(0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

export const YouTubePublishPage: React.FC<YouTubePublishPageProps> = ({
  mode,
  onModeChange,
  onCountsChange,
  videos,
  initialVideo,
  onRefreshLibrary,
  onNotify,
}) => {
  const [status, setStatus] = useState<any>(null);
  const [relayStatus, setRelayStatus] = useState<{ configured: boolean; mode: string; redirect_uri?: string } | null>(null);
  const [channels, setChannels] = useState<any[]>([]);
  const [playlists, setPlaylists] = useState<any[]>([]);
  const [history, setHistory] = useState<any[]>([]);
  const [overview, setOverview] = useState<{
    summary: StudioOverviewSummary;
    in_progress_jobs: any[];
    ready_videos: any[];
    scheduled_items: any[];
    published_uploads: any[];
    daily_activity: DailyActivityPoint[];
  } | null>(null);

  const [secretsJson, setSecretsJson] = useState('');
  const [quickClientId, setQuickClientId] = useState('');
  const [quickClientSecret, setQuickClientSecret] = useState('');
  const [setupTab, setSetupTab] = useState<'quick' | 'json'>('quick');
  const [showSecretsBox, setShowSecretsBox] = useState(false);
  const [oauthPolling, setOauthPolling] = useState(false);
  const [switchingChannelId, setSwitchingChannelId] = useState<string | null>(null);
  const [generatingSeo, setGeneratingSeo] = useState(false);
  const [activeUploadJob, setActiveUploadJob] = useState<any>(null);

  // Composer state
  const [videoId, setVideoId] = useState(initialVideo?.id || '');
  const [channelId, setChannelId] = useState('');
  const [playlistId, setPlaylistId] = useState('');
  const [title, setTitle] = useState(initialVideo?.title || '');
  const [description, setDescription] = useState('');
  const [tagsText, setTagsText] = useState('');
  const [categoryId, setCategoryId] = useState('22');
  const [privacyStatus, setPrivacyStatus] = useState<'private' | 'unlisted' | 'public'>('private');
  const [madeForKids, setMadeForKids] = useState(false);
  const [publishTiming, setPublishTiming] = useState<'now' | 'schedule'>('now');
  const [scheduleDatetime, setScheduleDatetime] = useState(defaultLocalDatetimeValue(2));
  const [scheduleMode, setScheduleMode] = useState<'local_auto_queue' | 'youtube_native'>('local_auto_queue');
  const [showReviewGate, setShowReviewGate] = useState(false);
  const [reviewUseWebm, setReviewUseWebm] = useState(false);

  // Ready Gallery filters
  const [readyFilter, setReadyFilter] = useState<'all' | 'shorts' | 'landscape' | 'unpublished'>('all');
  const [readySearch, setReadySearch] = useState('');

  // Standalone Schedule Modal (supports finished videos OR in-progress build jobs!)
  const [schedModalOpen, setSchedModalOpen] = useState(false);
  const [schedVideoId, setSchedVideoId] = useState('');
  const [schedJobId, setSchedJobId] = useState('');
  const [schedTitle, setSchedTitle] = useState('');
  const [schedDesc, setSchedDesc] = useState('');
  const [schedTags, setSchedTags] = useState('');
  const [schedWhen, setSchedWhen] = useState(defaultLocalDatetimeValue(2));
  const [schedMode, setSchedMode] = useState<'local_auto_queue' | 'youtube_native'>('local_auto_queue');
  const [schedPrivacy, setSchedPrivacy] = useState<'private' | 'unlisted' | 'public'>('private');
  const [schedConfirm, setSchedConfirm] = useState(true);
  const [schedSaving, setSchedSaving] = useState(false);

  // Inline reschedule edit
  const [editingSchedId, setEditingSchedId] = useState<string | null>(null);
  const [editingSchedWhen, setEditingSchedWhen] = useState('');

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const oauthPollTimerRef = useRef<number | null>(null);

  const loadOverviewOnly = async () => {
    try {
      const ov = await api.youtubeStudioOverview();
      setOverview(ov);
      if (ov?.published_uploads) setHistory(ov.published_uploads);
      if (ov?.summary) {
        onCountsChange?.({
          ready: ov.summary.ready_created_count || 0,
          scheduled: ov.summary.scheduled_count || 0,
          published: ov.summary.published_count || 0,
        });
      }
      return ov;
    } catch {
      return null;
    }
  };

  const load = async (preferredChannelId?: string) => {
    const [st, hist, rSt, ov] = await Promise.all([
      api.youtubeStatus(),
      api.youtubeHistory(),
      api.vercelGoogleOAuthStatus(),
      api.youtubeStudioOverview().catch(() => null),
    ]);
    setStatus(st);
    setRelayStatus(rSt);
    setHistory(hist.uploads);
    if (ov) {
      setOverview(ov);
      if (ov.summary) {
        onCountsChange?.({
          ready: ov.summary.ready_created_count || 0,
          scheduled: ov.summary.scheduled_count || 0,
          published: ov.summary.published_count || 0,
        });
      }
    }
    if (st.connected) {
      setOauthPolling(false);
      if (oauthPollTimerRef.current) {
        window.clearInterval(oauthPollTimerRef.current);
        oauthPollTimerRef.current = null;
      }
      try {
        const ch = await api.youtubeChannels();
        const list = ch.channels || [];
        setChannels(list);
        const targetCid =
          preferredChannelId ||
          (st.selected_channel_id && list.some((c: any) => c.id === st.selected_channel_id) ? st.selected_channel_id : '') ||
          (channelId && list.some((c: any) => c.id === channelId) ? channelId : '') ||
          list[0]?.id ||
          '';
        if (targetCid) {
          setChannelId(targetCid);
          const pls = await api.youtubePlaylists(targetCid);
          setPlaylists(pls.playlists || []);
        } else {
          setPlaylists([]);
        }
      } catch {
        // ignore transient refresh failures until next load
      }
    } else {
      setChannels([]);
      setPlaylists([]);
      setChannelId('');
    }
    return st;
  };

  useEffect(() => {
    consumePendingGoogleRelayToken()
      .then((imported) => {
        if (imported?.selected_channel_id) {
          load(imported.selected_channel_id);
          onNotify('Google account & YouTube channel connected!');
        } else {
          load();
        }
      })
      .catch(() => load());

    const importFromRelay = async (credentials: any) => {
      try {
        window.localStorage.removeItem(PENDING_GOOGLE_RELAY_KEY);
        const imported = await api.importYoutubeOAuthToken(credentials);
        await load(imported?.selected_channel_id || undefined);
        onNotify('Google account & YouTube channel connected!');
      } catch (e: any) {
        setOauthPolling(false);
        onNotify(e.message || 'Failed to save Google YouTube token to local engine.', 'err');
      }
    };

    const onMsg = (ev: MessageEvent) => {
      if (ev.data?.type === 'csai_youtube_connected') {
        load(ev.data?.selected_channel_id || undefined).then(() =>
          onNotify('Google account & YouTube channel connected!')
        );
      } else if (
        ev.origin === window.location.origin &&
        ev.data?.type === 'csai_google_token_relay' &&
        ev.data?.credentials?.token
      ) {
        importFromRelay(ev.data.credentials);
      }
    };

    const onStorage = (ev: StorageEvent) => {
      if (ev.key === PENDING_GOOGLE_RELAY_KEY && ev.newValue) {
        consumePendingGoogleRelayToken().then((imported) => {
          if (imported) {
            load(imported.selected_channel_id || undefined);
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
      if (oauthPollTimerRef.current) window.clearInterval(oauthPollTimerRef.current);
    };
  }, []);

  // Poll overview smoothly when jobs are rendering/uploading
  useEffect(() => {
    const activeCount = overview?.summary?.in_progress_count || 0;
    const intervalMs = activeCount > 0 ? 3500 : 12000;
    const id = window.setInterval(async () => {
      const next = await loadOverviewOnly();
      if (activeCount > 0 && next && (next.summary?.in_progress_count || 0) < activeCount) {
        onRefreshLibrary().catch(() => {});
      }
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [overview?.summary?.in_progress_count]);

  useEffect(() => {
    if (initialVideo) {
      setVideoId(initialVideo.id);
      setTitle(initialVideo.metadata?.seo?.titles?.[0] || initialVideo.title);
      setDescription(initialVideo.metadata?.seo?.description || '');
      setTagsText((initialVideo.metadata?.seo?.tags || []).join(', '));
      setReviewUseWebm(false);
    }
  }, [initialVideo]);

  useEffect(() => {
    if (!activeUploadJob?.id) return;
    if (activeUploadJob.status === 'completed' || activeUploadJob.status === 'failed' || activeUploadJob.status === 'cancelled') {
      return;
    }
    const timer = window.setInterval(async () => {
      try {
        const latest = await api.getJob(activeUploadJob.id);
        setActiveUploadJob(latest);
        if (latest.status === 'completed') {
          window.clearInterval(timer);
          await load();
          await onRefreshLibrary();
          onNotify('YouTube upload completed cleanly!');
        } else if (latest.status === 'failed' || latest.status === 'cancelled') {
          window.clearInterval(timer);
          await load();
          onNotify(latest.error_text || 'YouTube upload failed.', 'err');
        }
      } catch {
        // keep polling silently
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeUploadJob?.id, activeUploadJob?.status]);

  const usableVideos = useMemo(() => videos.filter((v) => !v.missing), [videos]);
  const selectedVideo = usableVideos.find((v) => v.id === videoId) || null;
  const selectedChannel = channels.find((c) => c.id === channelId) || null;
  const isVerticalShort = Boolean(selectedVideo && selectedVideo.height > selectedVideo.width);

  const readyVideos = useMemo(() => {
    if (overview?.ready_videos) return overview.ready_videos;
    const readyCats = new Set(['final_1080p', 'final_2k', 'shorts', 'edited']);
    return usableVideos
      .filter((v) => readyCats.has(v.category) || v.status === 'rendered' || v.status === 'short_ready')
      .map((v) => ({
        ...v,
        is_short: v.category === 'shorts' || v.height > v.width,
      }));
  }, [overview?.ready_videos, usableVideos]);

  const otherVideos = useMemo(() => {
    const readySet = new Set(readyVideos.map((v: any) => v.id));
    return usableVideos.filter((v) => !readySet.has(v.id));
  }, [usableVideos, readyVideos]);

  const filteredReadyVideos = useMemo(() => {
    return readyVideos.filter((v: any) => {
      if (readyFilter === 'shorts' && !v.is_short) return false;
      if (readyFilter === 'landscape' && v.is_short) return false;
      if (readyFilter === 'unpublished' && (v.published_url || (v.youtube_status || '').startsWith('uploaded'))) return false;
      if (readySearch.trim() && !`${v.title} ${v.category}`.toLowerCase().includes(readySearch.trim().toLowerCase())) {
        return false;
      }
      return true;
    });
  }, [readyVideos, readyFilter, readySearch]);

  const scheduledItems = overview?.scheduled_items || [];
  const inProgressJobs = overview?.in_progress_jobs || [];
  const summary: StudioOverviewSummary = overview?.summary || {
    ...DEFAULT_SUMMARY,
    ready_created_count: readyVideos.length,
    shorts_ready_count: readyVideos.filter((v: any) => v.is_short).length,
    landscape_ready_count: readyVideos.filter((v: any) => !v.is_short).length,
    raw_library_count: otherVideos.length,
    published_count: history.filter((h) => String(h.status || '').startsWith('uploaded')).length,
  };
  const dailyActivity = overview?.daily_activity || [];

  const selectVideoForUpload = (v: VideoRecord, switchTabToPublish = true) => {
    setVideoId(v.id);
    setTitle(v.metadata?.seo?.titles?.[0] || v.title);
    setDescription(v.metadata?.seo?.description || '');
    setTagsText((v.metadata?.seo?.tags || []).join(', '));
    setReviewUseWebm(false);
    setPublishTiming('now');
    if (switchTabToPublish) onModeChange?.('publish');
  };

  const openScheduleModalFor = (opts?: { video?: VideoRecord; job?: any }) => {
    if (opts?.job) {
      setSchedJobId(opts.job.id);
      setSchedVideoId('');
      setSchedTitle((opts.job.title || 'Scheduled AI Video').slice(0, 95));
      setSchedDesc('');
      setSchedTags('shorts, creatorstudio');
    } else if (opts?.video) {
      setSchedVideoId(opts.video.id);
      setSchedJobId('');
      setSchedTitle((opts.video.metadata?.seo?.titles?.[0] || opts.video.title || 'Scheduled Video').slice(0, 95));
      setSchedDesc(opts.video.metadata?.seo?.description || '');
      setSchedTags((opts.video.metadata?.seo?.tags || []).join(', '));
    } else {
      const firstReady = selectedVideo || readyVideos[0] || usableVideos[0];
      setSchedVideoId(firstReady?.id || '');
      setSchedJobId('');
      setSchedTitle(firstReady?.metadata?.seo?.titles?.[0] || firstReady?.title || '');
      setSchedDesc(firstReady?.metadata?.seo?.description || '');
      setSchedTags((firstReady?.metadata?.seo?.tags || []).join(', '));
    }
    setSchedWhen(defaultLocalDatetimeValue(2));
    setSchedMode('local_auto_queue');
    setSchedPrivacy('private');
    setSchedConfirm(true);
    setSchedModalOpen(true);
  };

  const handleSaveSecrets = async () => {
    if (!secretsJson.trim()) return onNotify('Paste or load a valid client_secrets.json file first.', 'err');
    try {
      await api.saveYoutubeSecrets(secretsJson);
      setSecretsJson('');
      setShowSecretsBox(false);
      await load();
      onNotify('Saved Google OAuth 2.0 client secrets. Click "Continue with Google" now!');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleSaveQuickClient = async () => {
    if (!quickClientId.trim() || !quickClientSecret.trim()) {
      return onNotify('Google Client ID aur Client Secret dono enter karein.', 'err');
    }
    try {
      await api.saveYoutubeQuickClient(quickClientId.trim(), quickClientSecret.trim());
      setQuickClientId('');
      setQuickClientSecret('');
      setShowSecretsBox(false);
      await load();
      onNotify('Google Sign-In Client configured! Ab "Continue with Google" par click karein.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleUploadSecretsFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const txt = await file.text();
      JSON.parse(txt);
      setSecretsJson(txt);
      onNotify(`Loaded ${file.name}. Click "Save Client Secrets Locally" to store it.`);
    } catch {
      onNotify('Invalid JSON file. Choose Google Cloud client_secrets.json.', 'err');
    } finally {
      e.target.value = '';
    }
  };

  const vercelRelayReady = Boolean(relayStatus?.configured && relayStatus?.mode === 'vercel_relay');
  const canOneClickGoogle = Boolean(vercelRelayReady || status?.client_secrets_configured);
  const redirectUri = vercelRelayReady && relayStatus?.redirect_uri ? relayStatus.redirect_uri : resolveYoutubeOAuthRedirectUri();

  const handleCopyRedirectUri = async () => {
    try {
      await navigator.clipboard.writeText(redirectUri);
      onNotify('Copied OAuth Redirect URI to clipboard!');
    } catch {
      onNotify(redirectUri);
    }
  };

  const handleConnectOAuth = async () => {
    if (vercelRelayReady) {
      try {
        window.localStorage.removeItem(PENDING_GOOGLE_RELAY_KEY);
      } catch {
        // ignore storage errors
      }
      openGoogleOAuthPopup(`${window.location.origin}/api/oauth/google/start`);
      setOauthPolling(true);
      onNotify('Google account & channel chooser khul gaya hai — apna account aur YouTube channel select karein.');

      if (oauthPollTimerRef.current) window.clearInterval(oauthPollTimerRef.current);
      const startedAt = Date.now();
      oauthPollTimerRef.current = window.setInterval(async () => {
        if (Date.now() - startedAt > 120000) {
          if (oauthPollTimerRef.current) window.clearInterval(oauthPollTimerRef.current);
          oauthPollTimerRef.current = null;
          setOauthPolling(false);
          return;
        }
        const imported = await consumePendingGoogleRelayToken();
        if (imported) {
          await load(imported.selected_channel_id || undefined);
          onNotify('Google account & YouTube channel connected!');
        }
      }, 1500);
      return;
    }

    if (!status?.client_secrets_configured) {
      setShowSecretsBox(true);
      onNotify('Pehle 1-time Google Client ID / Secret (ya client_secrets.json) neeche save karein, phir 1-click Google login chalega.', 'err');
      return;
    }
    const prevCount = channels.length;
    try {
      const res = await api.startYoutubeOAuth(redirectUri);
      openGoogleOAuthPopup(res.auth_url);
      setOauthPolling(true);
      onNotify('Google account & channel chooser khul gaya hai — apna account aur YouTube channel select karein.');

      if (oauthPollTimerRef.current) window.clearInterval(oauthPollTimerRef.current);
      const startedAt = Date.now();
      oauthPollTimerRef.current = window.setInterval(async () => {
        if (Date.now() - startedAt > 120000) {
          if (oauthPollTimerRef.current) window.clearInterval(oauthPollTimerRef.current);
          oauthPollTimerRef.current = null;
          setOauthPolling(false);
          return;
        }
        try {
          const st = await api.youtubeStatus();
          const newCount = st?.channels?.length || 0;
          if ((st?.connected && prevCount === 0) || newCount > prevCount) {
            await load(st?.selected_channel_id || undefined);
            onNotify('Google account & YouTube channel connected!');
          }
        } catch {
          // continue polling
        }
      }, 2500);
    } catch (e: any) {
      setOauthPolling(false);
      onNotify(e.message, 'err');
    }
  };

  const handleSelectChannel = async (nextCid: string) => {
    if (!nextCid) return;
    setChannelId(nextCid);
    setPlaylistId('');
    setSwitchingChannelId(nextCid);
    try {
      await api.selectYoutubeChannel(nextCid);
      const pls = await api.youtubePlaylists(nextCid).catch(() => ({ playlists: [] }));
      setPlaylists(pls.playlists || []);
      const picked = channels.find((c) => c.id === nextCid);
      if (picked) onNotify(`Upload channel switched to "${picked.title}"`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setSwitchingChannelId(null);
    }
  };

  const handleRemoveChannelAccount = async (ch: any) => {
    try {
      const next = await api.disconnectYoutubeAccount({ account_id: ch.account_id, channel_id: ch.id });
      await load(next?.selected_channel_id || undefined);
      onNotify(`Disconnected "${ch.title}"`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleGenerateAiSeo = async () => {
    if (!selectedVideo) return onNotify('Select a local video first.', 'err');
    setGeneratingSeo(true);
    try {
      const job = await api.generateSeo({
        video_id: selectedVideo.id,
        topic_hint: title.trim() || selectedVideo.title,
        prefer_gemini: true,
      });
      const started = Date.now();
      while (Date.now() - started < 60000) {
        const cur = await api.getJob(job.id);
        if (cur.status === 'completed') {
          const res = cur.result || {};
          const nextTitle = res.titles?.[0] || title || selectedVideo.title;
          setTitle(isVerticalShort && !nextTitle.includes('#Shorts') ? `${nextTitle} #Shorts`.slice(0, 100) : nextTitle);
          if (res.description) setDescription(res.description);
          if (Array.isArray(res.tags) && res.tags.length > 0) {
            const tagsList = isVerticalShort && !res.tags.includes('Shorts') ? ['Shorts', ...res.tags] : res.tags;
            setTagsText(tagsList.join(', '));
          }
          await onRefreshLibrary();
          onNotify('Generated AI YouTube SEO title, description & tags!');
          return;
        }
        if (cur.status === 'failed' || cur.status === 'cancelled') {
          throw new Error(cur.error_text || 'SEO generation failed');
        }
        await new Promise((r) => setTimeout(r, 1200));
      }
      onNotify('SEO job is still running — check Render Queue if needed.');
    } catch (e: any) {
      onNotify(e.message || 'SEO generation failed.', 'err');
    } finally {
      setGeneratingSeo(false);
    }
  };

  const handleConfirmUploadOrScheduleFromComposer = async () => {
    if (!videoId || !title.trim()) return onNotify('Select a video and title first.', 'err');
    try {
      if (publishTiming === 'schedule') {
        const dt = new Date(scheduleDatetime);
        if (Number.isNaN(dt.getTime())) return onNotify('Choose a valid schedule date & time.', 'err');
        const created = await api.youtubeCreateSchedule({
          video_id: videoId,
          channel_id: selectedChannel?.id || '',
          channel_title: selectedChannel?.title || '',
          playlist_id: playlistId || '',
          title: title.trim(),
          description,
          tags: tagsText.split(',').map((t) => t.trim()).filter(Boolean),
          category_id: categoryId,
          privacy_status: privacyStatus,
          made_for_kids: madeForKids,
          thumbnail_path: selectedVideo?.thumbnail_path || null,
          scheduled_for: dt.toISOString(),
          schedule_mode: scheduleMode,
          explicit_confirm: true,
        });
        setShowReviewGate(false);
        await loadOverviewOnly();
        if (created?.status === 'failed') {
          onNotify(created.error_text || 'Schedule created par immediate YouTube upload fail hua.', 'err');
        } else {
          onNotify(
            scheduleMode === 'youtube_native'
              ? 'Uploaded & Scheduled cleanly on YouTube!'
              : `Scheduled in Studio Queue for ${dt.toLocaleString()}!`
          );
          onModeChange?.('scheduled');
        }
        return;
      }

      const res = await api.youtubeUpload({
        video_id: videoId,
        channel_id: selectedChannel?.id || '',
        channel_title: selectedChannel?.title || '',
        title: title.trim(),
        description,
        tags: tagsText.split(',').map((t) => t.trim()).filter(Boolean),
        category_id: categoryId,
        privacy_status: privacyStatus,
        made_for_kids: madeForKids,
        playlist_id: playlistId || null,
        thumbnail_path: selectedVideo?.thumbnail_path || null,
        explicit_confirm: true,
      });
      setShowReviewGate(false);
      if (res?.id) setActiveUploadJob(res);
      await loadOverviewOnly();
      onNotify(`Queued YouTube upload (${privacyStatus.toUpperCase()})!`);
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleSaveScheduleModal = async () => {
    if ((!schedVideoId && !schedJobId) || !schedTitle.trim()) {
      return onNotify('Video/job aur title select karein.', 'err');
    }
    if (!schedConfirm) {
      return onNotify('Schedule confirmation box tick karein.', 'err');
    }
    const dt = new Date(schedWhen);
    if (Number.isNaN(dt.getTime())) return onNotify('Valid schedule date & time select karein.', 'err');
    setSchedSaving(true);
    try {
      const vidObj = usableVideos.find((x) => x.id === schedVideoId);
      const created = await api.youtubeCreateSchedule({
        video_id: schedVideoId || '',
        source_job_id: schedJobId || '',
        channel_id: selectedChannel?.id || '',
        channel_title: selectedChannel?.title || '',
        title: schedTitle.trim(),
        description: schedDesc,
        tags: schedTags.split(',').map((t) => t.trim()).filter(Boolean),
        category_id: categoryId,
        privacy_status: schedPrivacy,
        made_for_kids: false,
        thumbnail_path: vidObj?.thumbnail_path || null,
        scheduled_for: dt.toISOString(),
        schedule_mode: schedMode,
        explicit_confirm: true,
      });
      setSchedModalOpen(false);
      await loadOverviewOnly();
      if (created?.status === 'failed') {
        onNotify(created.error_text || 'Schedule failed during upload.', 'err');
      } else {
        onNotify(schedJobId ? 'Auto-schedule linked to active build!' : `Scheduled "${schedTitle}" cleanly!`);
        onModeChange?.('scheduled');
      }
    } catch (e: any) {
      onNotify(e.message, 'err');
    } finally {
      setSchedSaving(false);
    }
  };

  const handleRunScheduleNow = async (schedId: string) => {
    try {
      const res = await api.youtubeRunScheduleNow(schedId);
      await load();
      if (res?.status === 'failed') onNotify(res.error_text || 'Scheduled upload failed.', 'err');
      else onNotify('Uploaded scheduled video cleanly!');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleDeleteSchedule = async (schedId: string) => {
    try {
      await api.youtubeDeleteSchedule(schedId);
      await loadOverviewOnly();
      onNotify('Deleted scheduled item.');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  const handleSaveReschedule = async (schedId: string) => {
    const dt = new Date(editingSchedWhen);
    if (Number.isNaN(dt.getTime())) return onNotify('Invalid date/time.', 'err');
    try {
      await api.youtubeUpdateSchedule(schedId, { scheduled_for: dt.toISOString(), status: 'scheduled' });
      setEditingSchedId(null);
      await loadOverviewOnly();
      onNotify('Updated schedule time!');
    } catch (e: any) {
      onNotify(e.message, 'err');
    }
  };

  return (
    <div className="space-y-5">
      {/* 1. Google / YouTube Channel Connect Card */}
      <div className="studio-card rounded-2xl p-5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2.5 text-xl font-bold text-white">
              <Youtube className="h-5 w-5 text-rose-500" /> YouTube Connect &amp; Publishing Studio (Data API v3)
            </h1>
            <p className="mt-1 text-slate-400">
              {status?.quota_note || 'Sign in with Google, pick your YouTube channel, track created/building/scheduled videos & upload directly.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded-full px-3 py-1 font-bold ${status?.connected ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/5 text-slate-300'}`}>
              {status?.connected
                ? `Active: ${selectedChannel?.title || status?.selected_channel_title || `${channels.length} Channel(s)`}`
                : oauthPolling
                  ? 'Waiting for Google Sign-In...'
                  : 'Not Signed In'}
            </span>
            <GoogleSignInButton
              size="sm"
              loading={oauthPolling}
              onClick={handleConnectOAuth}
              label={
                oauthPolling
                  ? 'Waiting for Google...'
                  : status?.connected
                    ? 'Add Google Account / Channel'
                    : 'Continue with Google'
              }
            />
            {status?.connected && (
              <button
                onClick={() => api.disconnectYoutube().then(() => load())}
                className="rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-slate-200 hover:bg-white/10"
              >
                Sign Out All
              </button>
            )}
            <button
              onClick={() => setShowSecretsBox((s) => !s)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-slate-200 hover:bg-white/10"
              title="Configure Google Cloud OAuth App credentials or client_secrets.json"
            >
              <KeyRound className="h-3.5 w-3.5 text-amber-300" />
              {canOneClickGoogle ? 'OAuth Secrets' : 'Google OAuth Setup'}
            </button>
            <button onClick={() => load()} className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-slate-200 hover:bg-white/10">
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </button>
          </div>
        </div>

        {/* Connected Channels & Accounts Picker Grid */}
        {status?.connected && (
          <div className="studio-well mt-4 space-y-3 rounded-2xl border border-emerald-500/20 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-bold text-slate-100">
                <Users className="h-4 w-4 text-emerald-400" />
                <span>Choose YouTube Channel for Upload ({channels.length} Connected)</span>
              </div>
              <span className="text-[11px] text-slate-400">
                Kisi bhi channel card par click karke usse upload target banayein — ya naya Google account / Brand channel add karein.
              </span>
            </div>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {channels.map((ch) => {
                const isActive = ch.id === channelId;
                return (
                  <div
                    key={ch.id}
                    onClick={() => handleSelectChannel(ch.id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => e.key === 'Enter' && handleSelectChannel(ch.id)}
                    className={`group flex cursor-pointer items-center justify-between gap-3 rounded-xl border p-3 transition ${
                      isActive
                        ? 'border-emerald-500/60 bg-emerald-500/15 shadow-sm shadow-emerald-500/10'
                        : 'border-white/10 bg-black/25 hover:border-white/25 hover:bg-white/5'
                    }`}
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      {ch.thumbnail ? (
                        <img src={ch.thumbnail} alt={ch.title} className="h-10 w-10 shrink-0 rounded-full border border-white/15 object-cover" />
                      ) : (
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-rose-500/20 text-rose-300">
                          <Youtube className="h-5 w-5" />
                        </div>
                      )}
                      <div className="min-w-0">
                        <div className="truncate font-bold text-white">{ch.title}</div>
                        <div className="truncate text-[11px] text-slate-400">
                          {ch.custom_url ? `${ch.custom_url} • ` : ''}
                          {Number(ch.subscriber_count || 0).toLocaleString()} subs
                        </div>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {switchingChannelId === ch.id ? (
                        <Loader2 className="h-4 w-4 animate-spin text-emerald-300" />
                      ) : isActive ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/25 px-2 py-0.5 text-[10px] font-bold text-emerald-200">
                          <CheckCircle2 className="h-3 w-3" /> Active
                        </span>
                      ) : (
                        <span className="rounded-full bg-white/5 px-2 py-0.5 text-[10px] text-slate-300 group-hover:bg-white/15">
                          Select
                        </span>
                      )}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleRemoveChannelAccount(ch);
                        }}
                        title={`Remove ${ch.title}`}
                        className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })}
              <button
                type="button"
                onClick={handleConnectOAuth}
                className="flex min-h-[66px] items-center justify-center gap-2 rounded-xl border border-dashed border-white/20 bg-black/20 p-3 font-semibold text-slate-300 transition hover:border-white/40 hover:bg-white/5 hover:text-white"
              >
                <Plus className="h-4 w-4 text-emerald-400" />
                Connect Another Google / Brand Channel
              </button>
            </div>
          </div>
        )}

        {(!canOneClickGoogle || showSecretsBox) && (
          <div className="studio-well mt-4 space-y-3 rounded-2xl border border-indigo-500/20 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-bold text-slate-200">
                1-Time Google Sign-In OAuth Setup (Client ID + Secret ya client_secrets.json)
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <a
                  href="https://console.cloud.google.com/apis/credentials"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/25"
                >
                  <ExternalLink className="h-3 w-3" /> Open Google Cloud Console
                </a>
                <button
                  onClick={handleCopyRedirectUri}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-semibold text-indigo-200 hover:bg-indigo-500/25"
                >
                  <Copy className="h-3 w-3" /> Copy Redirect URI
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setSetupTab('quick')}
                className={`rounded-lg px-3 py-1.5 font-semibold transition ${
                  setupTab === 'quick' ? 'bg-indigo-600 text-white' : 'bg-white/5 text-slate-300 hover:bg-white/10'
                }`}
              >
                Quick Setup (Client ID + Secret)
              </button>
              <button
                type="button"
                onClick={() => setSetupTab('json')}
                className={`rounded-lg px-3 py-1.5 font-semibold transition ${
                  setupTab === 'json' ? 'bg-indigo-600 text-white' : 'bg-white/5 text-slate-300 hover:bg-white/10'
                }`}
              >
                Upload client_secrets.json
              </button>
              <span className="text-[11px] text-slate-400">
                Redirect URI: <code className="rounded bg-black/40 px-1.5 py-0.5 text-emerald-300">{redirectUri}</code>
              </span>
            </div>

            <ol className="list-inside list-decimal space-y-1 rounded-xl bg-black/25 px-3 py-2 text-[11px] text-slate-300">
              <li>Google Cloud Console me project banayein aur <strong>YouTube Data API v3</strong> enable karein (100% free).</li>
              <li><strong>Credentials &rarr; Create OAuth Client ID (Web Application)</strong> me upar wala Authorized Redirect URI daalein.</li>
              <li>Bas ek baar Client ID / Secret (ya <code>client_secrets.json</code>) save karein — uske baad har user <strong>Continue with Google</strong> se apna account aur channel choose karke upload kar sakta hai.</li>
            </ol>

            {setupTab === 'quick' ? (
              <div className="grid gap-3 sm:grid-cols-2">
                <input
                  value={quickClientId}
                  onChange={(e) => setQuickClientId(e.target.value)}
                  placeholder="Google OAuth Client ID (xxx.apps.googleusercontent.com)"
                  className="studio-input rounded-xl px-3 py-2 font-mono text-[11px]"
                />
                <input
                  type="password"
                  value={quickClientSecret}
                  onChange={(e) => setQuickClientSecret(e.target.value)}
                  placeholder="Google OAuth Client Secret (GOCSPX-...)"
                  className="studio-input rounded-xl px-3 py-2 font-mono text-[11px]"
                />
                <div className="flex items-center gap-2 sm:col-span-2">
                  <button
                    type="button"
                    onClick={handleSaveQuickClient}
                    className="rounded-xl bg-indigo-600 px-4 py-2 font-semibold text-white hover:bg-indigo-500"
                  >
                    Save &amp; Enable Google Sign-In
                  </button>
                  {showSecretsBox && status?.client_secrets_configured && (
                    <button onClick={() => setShowSecretsBox(false)} className="rounded-xl border border-white/10 px-3 py-2 text-slate-300">
                      Close
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".json,application/json"
                    onChange={handleUploadSecretsFile}
                    className="hidden"
                  />
                  <button
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/5 px-3.5 py-2 font-semibold text-slate-100 hover:bg-white/10"
                  >
                    <FileJson className="h-3.5 w-3.5 text-amber-300" /> Choose client_secrets.json File
                  </button>
                  <span className="text-[11px] text-slate-400">or paste your OAuth 2.0 JSON directly below:</span>
                </div>
                <textarea
                  rows={3}
                  value={secretsJson}
                  onChange={(e) => setSecretsJson(e.target.value)}
                  placeholder='{"web": {"client_id": "...", "client_secret": "...", "redirect_uris": ["http://127.0.0.1:3000/api/youtube/oauth/callback"]}}'
                  className="studio-input w-full rounded-xl p-2.5 font-mono text-[11px]"
                />
                <div className="flex items-center gap-2">
                  <button onClick={handleSaveSecrets} className="rounded-xl bg-indigo-600 px-4 py-2 font-semibold text-white hover:bg-indigo-500">
                    Save Client Secrets Locally
                  </button>
                  {showSecretsBox && status?.client_secrets_configured && (
                    <button onClick={() => setShowSecretsBox(false)} className="rounded-xl border border-white/10 px-3 py-2 text-slate-300">
                      Close
                    </button>
                  )}
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {/* 2. Visual KPI Cards + Funnel + 7-Day Activity Chart */}
      <YouTubeStudioCharts
        summary={summary}
        dailyActivity={dailyActivity}
        activeTab={mode}
        onSelectTab={(t) => onModeChange?.(t)}
        onOpenScheduleModal={() => openScheduleModalFor()}
      />

      {/* 3. Live In-Progress Video Builds ("Ban Rhi Hai") */}
      {inProgressJobs.length > 0 && (
        <div className="studio-card space-y-3 rounded-2xl border border-cyan-500/30 bg-cyan-500/[0.04] p-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-sm font-bold text-white">
              <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
              Ban Rhi Hai — Currently Building / Uploading ({inProgressJobs.length})
            </h2>
            <span className="text-[11px] text-cyan-200/80">
              Complete hote hi Ready list mein aayengi — ya abhi auto-schedule attach kar dein!
            </span>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            {inProgressJobs.map((j: any) => (
              <div key={j.id} className="studio-well rounded-xl border border-white/10 p-3.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate font-bold text-slate-100">{j.title}</div>
                    <div className="mt-0.5 text-[11px] text-slate-400">
                      {j.agent_name} • {j.stage || j.status}
                    </div>
                  </div>
                  <span className="shrink-0 font-mono text-sm font-extrabold text-cyan-300">
                    {Math.round(Number(j.progress || 0))}%
                  </span>
                </div>
                <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-black/40">
                  <div
                    className="h-full bg-gradient-to-r from-cyan-500 via-blue-500 to-indigo-500 transition-all duration-300"
                    style={{ width: `${Math.max(6, Math.min(100, Number(j.progress || 0)))}%` }}
                  />
                </div>
                <div className="mt-2.5 flex items-center justify-between gap-2">
                  <span className="text-[10px] text-slate-400">
                    {j.eta_seconds ? `ETA ~${Math.round(j.eta_seconds)}s` : 'Running cleanly...'}
                  </span>
                  {j.job_type !== 'youtube_upload' && (
                    <button
                      type="button"
                      onClick={() => openScheduleModalFor({ job: j })}
                      className="inline-flex items-center gap-1 rounded-lg bg-violet-600/85 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-violet-500"
                    >
                      <CalendarClock className="h-3 w-3" /> Auto-Schedule When Done
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {activeUploadJob && (
        <div className="studio-card rounded-2xl border border-indigo-500/25 p-4 text-xs">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-bold text-slate-100">
              {activeUploadJob.status === 'completed' ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              ) : (
                <Loader2 className={`h-4 w-4 text-indigo-400 ${activeUploadJob.status === 'failed' ? 'hidden' : 'animate-spin'}`} />
              )}
              <span>{activeUploadJob.title}</span>
            </div>
            <span className="font-mono font-bold text-indigo-300">{Math.round(activeUploadJob.progress || 0)}%</span>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-white/10">
            <div
              className={`h-full transition-all duration-300 ${
                activeUploadJob.status === 'completed'
                  ? 'bg-emerald-500'
                  : activeUploadJob.status === 'failed'
                    ? 'bg-rose-500'
                    : 'bg-gradient-to-r from-rose-500 via-indigo-500 to-cyan-400'
              }`}
              style={{ width: `${Math.max(4, Math.min(100, activeUploadJob.progress || 0))}%` }}
            />
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
            <span>{activeUploadJob.stage || activeUploadJob.status}</span>
            {activeUploadJob.result?.upload?.youtube_url && (
              <a
                href={activeUploadJob.result.upload.youtube_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 font-semibold text-rose-300 hover:underline"
              >
                Open Uploaded Video <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </div>
        </div>
      )}

      {/* 4. Mode Views: Publish Composer | Ready Videos Grid | Scheduled Queue | Upload History */}
      {mode === 'ready' && (
        <div className="studio-card space-y-4 rounded-2xl p-5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="flex items-center gap-2 text-base font-bold text-white">
                <Film className="h-4 w-4 text-emerald-400" /> Banadi Hui &amp; Ready Videos ({filteredReadyVideos.length})
              </h2>
              <p className="text-[11px] text-slate-400">
                Exported 16:9 videos aur 9:16 Shorts — kisi par bhi Upload ya Schedule click karein.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
                <input
                  value={readySearch}
                  onChange={(e) => setReadySearch(e.target.value)}
                  placeholder="Search ready videos..."
                  className="studio-input rounded-xl py-2 pl-8 pr-3 text-[11px]"
                />
              </div>
              {(['all', 'shorts', 'landscape', 'unpublished'] as const).map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setReadyFilter(f)}
                  className={`rounded-xl px-3 py-1.5 font-semibold capitalize transition ${
                    readyFilter === f ? 'bg-emerald-600 text-white' : 'bg-white/5 text-slate-300 hover:bg-white/10'
                  }`}
                >
                  {f === 'shorts' ? '9:16 Shorts' : f === 'landscape' ? '16:9 Full' : f}
                </button>
              ))}
            </div>
          </div>

          {filteredReadyVideos.length === 0 ? (
            <div className="studio-well rounded-xl border border-dashed border-white/10 p-12 text-center text-slate-400">
              Abhi koi matching exported video nahi hai. AI Studio, Timeline Editor ya OBS Bridge se video render karein!
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {filteredReadyVideos.map((v: any) => (
                <div key={v.id} className="studio-well flex flex-col justify-between gap-3 rounded-2xl border border-white/10 p-3.5">
                  <div>
                    <div className="relative mb-3 aspect-video overflow-hidden rounded-xl bg-black/60">
                      {v.thumbnail_path ? (
                        <img src={apiUrl(`/api/library/videos/${v.id}/thumbnail`)} alt={v.title} className="h-full w-full object-cover" />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center text-slate-600">
                          <Clapperboard className="h-8 w-8" />
                        </div>
                      )}
                      <span
                        className={`absolute left-2 top-2 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                          v.is_short ? 'bg-pink-600/90 text-white' : 'bg-blue-600/90 text-white'
                        }`}
                      >
                        {v.is_short ? '9:16 Short' : `${v.width}×${v.height}`}
                      </span>
                      <span className="absolute bottom-2 right-2 rounded bg-black/75 px-1.5 py-0.5 font-mono text-[10px] text-white">
                        {formatDuration(Number(v.duration || 0))}
                      </span>
                    </div>

                    <div className="flex items-start justify-between gap-2">
                      <div className="line-clamp-2 font-bold text-white">{v.title}</div>
                      {v.published_url ? (
                        <a
                          href={v.published_url}
                          target="_blank"
                          rel="noreferrer"
                          className="shrink-0 rounded-full bg-rose-500/20 px-2 py-0.5 text-[10px] font-bold text-rose-200 hover:underline"
                        >
                          Published
                        </a>
                      ) : v.schedule_status ? (
                        <span className="shrink-0 rounded-full bg-violet-500/20 px-2 py-0.5 text-[10px] font-bold text-violet-200">
                          Scheduled
                        </span>
                      ) : (
                        <span className="shrink-0 rounded-full bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-300">
                          Ready
                        </span>
                      )}
                    </div>
                    <div className="mt-1 text-[11px] text-slate-400">
                      {v.category} • {v.scheduled_for ? `Drop: ${new Date(v.scheduled_for).toLocaleString()}` : new Date(v.created_at).toLocaleDateString()}
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-2 border-t border-white/[0.06] pt-2.5">
                    <button
                      type="button"
                      onClick={() => selectVideoForUpload(v, true)}
                      className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-rose-600 px-3 py-2 font-bold text-white hover:bg-rose-500"
                    >
                      <UploadCloud className="h-3.5 w-3.5" /> Upload
                    </button>
                    <button
                      type="button"
                      onClick={() => openScheduleModalFor({ video: v })}
                      className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-violet-600/85 px-3 py-2 font-bold text-white hover:bg-violet-500"
                    >
                      <CalendarClock className="h-3.5 w-3.5" /> Schedule
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {mode === 'scheduled' && (
        <div className="studio-card space-y-4 rounded-2xl p-5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="flex items-center gap-2 text-base font-bold text-white">
                <CalendarClock className="h-4 w-4 text-violet-400" /> Scheduled Uploads Queue ({scheduledItems.length})
              </h2>
              <p className="text-[11px] text-slate-400">
                Scheduled publish slots with countdown, channel target, native YouTube <code>publishAt</code> aur Auto-Queue control.
              </p>
            </div>
            <button
              type="button"
              onClick={() => openScheduleModalFor()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-violet-600 to-indigo-600 px-4 py-2 font-bold text-white hover:brightness-110"
            >
              <Plus className="h-4 w-4" /> Schedule New Video
            </button>
          </div>

          {scheduledItems.length === 0 ? (
            <div className="studio-well rounded-xl border border-dashed border-white/10 p-12 text-center text-slate-400">
              Abhi koi video scheduled nahi hai. Upar <strong>+ Schedule New Video</strong> dabayein ya Ready Videos se Schedule choose karein!
            </div>
          ) : (
            <div className="space-y-3">
              {scheduledItems.map((sc: any) => {
                const isDone = sc.status === 'uploaded' || sc.status === 'scheduled_on_youtube';
                const isFailed = sc.status === 'failed';
                return (
                  <div key={sc.id} className="studio-well flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-white/10 p-4">
                    <div className="flex min-w-0 items-center gap-3.5">
                      {sc.video_id ? (
                        <img
                          src={apiUrl(`/api/library/videos/${sc.video_id}/thumbnail`)}
                          onError={(e) => ((e.currentTarget as HTMLImageElement).style.display = 'none')}
                          alt=""
                          className="h-14 w-24 shrink-0 rounded-xl bg-black/50 object-cover"
                        />
                      ) : (
                        <div className="flex h-14 w-24 shrink-0 items-center justify-center rounded-xl bg-cyan-500/15 text-cyan-300">
                          <Loader2 className="h-5 w-5 animate-spin" />
                        </div>
                      )}
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-bold text-white">{sc.title}</span>
                          <span
                            className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase ${
                              isDone
                                ? 'bg-emerald-500/20 text-emerald-300'
                                : isFailed
                                  ? 'bg-rose-500/20 text-rose-300'
                                  : sc.status === 'waiting_for_render'
                                    ? 'bg-cyan-500/20 text-cyan-200'
                                    : 'bg-violet-500/25 text-violet-200'
                            }`}
                          >
                            {sc.status.replace(/_/g, ' ')}
                          </span>
                          <span className="rounded-full bg-white/5 px-2 py-0.5 text-[10px] text-slate-300">
                            {sc.schedule_mode === 'youtube_native' ? 'YouTube publishAt' : 'Auto-Upload Queue'}
                          </span>
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
                          <span className="inline-flex items-center gap-1 text-violet-200">
                            <Clock className="h-3 w-3" /> {new Date(sc.scheduled_for).toLocaleString()} ({formatCountdownUntil(sc.scheduled_for)})
                          </span>
                          <span>Channel: {sc.channel_title || 'Active Default'}</span>
                          <span>Privacy: {String(sc.privacy_status || 'private').toUpperCase()}</span>
                        </div>
                        {sc.error_text && <div className="mt-1 text-[11px] text-rose-400">{sc.error_text}</div>}

                        {editingSchedId === sc.id && (
                          <div className="mt-2 flex flex-wrap items-center gap-2">
                            <input
                              type="datetime-local"
                              value={editingSchedWhen}
                              onChange={(e) => setEditingSchedWhen(e.target.value)}
                              className="studio-input rounded-lg px-2.5 py-1 text-[11px]"
                            />
                            <button
                              type="button"
                              onClick={() => handleSaveReschedule(sc.id)}
                              className="rounded-lg bg-emerald-600 px-3 py-1 font-semibold text-white"
                            >
                              Save Time
                            </button>
                            <button
                              type="button"
                              onClick={() => setEditingSchedId(null)}
                              className="rounded-lg bg-white/10 px-2.5 py-1 text-slate-300"
                            >
                              Cancel
                            </button>
                          </div>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {sc.youtube_url && (
                        <a
                          href={sc.youtube_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded-xl bg-rose-500/20 px-3 py-1.5 font-semibold text-rose-200 hover:underline"
                        >
                          Open on YouTube <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                      {sc.video_id && !isDone && sc.status !== 'uploading' && (
                        <button
                          type="button"
                          onClick={() => handleRunScheduleNow(sc.id)}
                          className="inline-flex items-center gap-1 rounded-xl bg-emerald-600 px-3 py-1.5 font-bold text-white hover:bg-emerald-500"
                        >
                          <Play className="h-3 w-3" /> Upload Now
                        </button>
                      )}
                      {!String(sc.id).startsWith('ytup_') && !isDone && (
                        <button
                          type="button"
                          onClick={() => {
                            setEditingSchedId(sc.id);
                            setEditingSchedWhen(defaultLocalDatetimeValue(3));
                          }}
                          className="inline-flex items-center gap-1 rounded-xl border border-white/10 bg-white/5 px-2.5 py-1.5 text-slate-200 hover:bg-white/10"
                        >
                          <Pencil className="h-3 w-3" /> Edit
                        </button>
                      )}
                      {!String(sc.id).startsWith('ytup_') && (
                        <button
                          type="button"
                          onClick={() => handleDeleteSchedule(sc.id)}
                          className="rounded-xl border border-rose-500/25 bg-rose-500/10 p-1.5 text-rose-300 hover:bg-rose-500/25"
                          title="Delete schedule"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {mode === 'history' && (
        <div className="studio-card space-y-4 rounded-2xl p-5 text-xs">
          <div>
            <h2 className="flex items-center gap-2 text-base font-bold text-white">
              <Youtube className="h-5 w-5 text-rose-500" /> YouTube Upload History ({history.length})
            </h2>
            <p className="mt-1 text-slate-400">Audit log of OAuth private-first uploads &amp; scheduled YouTube premieres via Data API v3.</p>
          </div>
          {history.length === 0 ? (
            <div className="studio-well rounded-xl border border-dashed border-white/10 p-12 text-center text-slate-400">
              No YouTube uploads yet. All uploads default to PRIVATE until you explicitly publish.
            </div>
          ) : (
            <div className="space-y-2.5">
              {history.map((u) => (
                <div key={u.id} className="studio-well flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/10 p-4">
                  <div className="flex items-center gap-3">
                    {u.video_id && (
                      <img
                        src={apiUrl(`/api/library/videos/${u.video_id}/thumbnail`)}
                        onError={(e) => ((e.currentTarget as HTMLImageElement).style.display = 'none')}
                        alt=""
                        className="h-12 w-20 shrink-0 rounded-lg bg-black/50 object-cover"
                      />
                    )}
                    <div>
                      <div className="font-bold text-slate-100">{u.title}</div>
                      <div className="mt-1 text-slate-400">
                        Channel: {u.channel_title || 'Default'} • Privacy: {String(u.privacy_status || 'private').toUpperCase()} • Status: {u.status}
                        {u.publish_at ? ` • Publish At: ${new Date(u.publish_at).toLocaleString()}` : ''}
                      </div>
                      {u.error_text && <div className="mt-1 text-rose-400">{u.error_text}</div>}
                    </div>
                  </div>
                  {u.youtube_url && (
                    <a href={u.youtube_url} target="_blank" rel="noreferrer" className="flex items-center gap-1.5 rounded-xl bg-rose-500/20 px-3.5 py-2 font-semibold text-rose-200 hover:underline">
                      Open on YouTube <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {mode === 'publish' && (
        <div className="studio-card grid gap-5 rounded-2xl p-6 text-xs lg:grid-cols-2">
          <div className="space-y-3.5">
            <label className="block space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-300">Select Local Video to Upload or Schedule</span>
                {selectedVideo && (
                  <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${isVerticalShort ? 'bg-pink-500/20 text-pink-300' : 'bg-white/10 text-slate-300'}`}>
                    {isVerticalShort ? '9:16 YouTube Short' : `${selectedVideo.width}×${selectedVideo.height}`}
                  </span>
                )}
              </div>
              <select
                value={videoId}
                onChange={(e) => {
                  const v = usableVideos.find((x) => x.id === e.target.value);
                  setVideoId(e.target.value);
                  setReviewUseWebm(false);
                  if (v) {
                    setTitle(v.metadata?.seo?.titles?.[0] || v.title);
                    setDescription(v.metadata?.seo?.description || '');
                    setTagsText((v.metadata?.seo?.tags || []).join(', '));
                  }
                }}
                className="studio-input w-full rounded-xl px-3 py-2.5"
              >
                <option value="">Choose exported video...</option>
                {readyVideos.length > 0 && (
                  <optgroup label="Banadi Hui / Ready Exported Videos">
                    {readyVideos.map((v: any) => (
                      <option key={v.id} value={v.id}>
                        {v.title} ({v.is_short ? '9:16 Short' : `${v.width}×${v.height}`}, {formatDuration(Number(v.duration || 0))})
                      </option>
                    ))}
                  </optgroup>
                )}
                {otherVideos.length > 0 && (
                  <optgroup label="Raw / Imported Videos">
                    {otherVideos.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.title} ({v.category}, {v.width}×{v.height})
                      </option>
                    ))}
                  </optgroup>
                )}
              </select>
            </label>

            <label className="block space-y-1.5">
              <span className="font-semibold text-slate-300">YouTube Channel</span>
              <select value={channelId} onChange={(e) => handleSelectChannel(e.target.value)} className="studio-input w-full rounded-xl px-3 py-2.5">
                {channels.length === 0 && <option value="">Click &quot;Continue with Google&quot; above to choose your channel</option>}
                {channels.map((ch) => (
                  <option key={ch.id} value={ch.id}>
                    {ch.title}
                    {ch.custom_url ? ` (${ch.custom_url})` : ''}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1.5">
              <span className="font-semibold text-slate-300">Playlist (Optional)</span>
              <select value={playlistId} onChange={(e) => setPlaylistId(e.target.value)} className="studio-input w-full rounded-xl px-3 py-2.5">
                <option value="">No playlist</option>
                {playlists.map((pl) => (
                  <option key={pl.id} value={pl.id}>{pl.title} ({pl.item_count} videos)</option>
                ))}
              </select>
            </label>

            <label className="block space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-slate-300">Video Title</span>
                <button
                  type="button"
                  onClick={handleGenerateAiSeo}
                  disabled={!selectedVideo || generatingSeo}
                  className="inline-flex items-center gap-1 rounded-lg bg-indigo-500/20 px-2.5 py-1 text-[11px] font-semibold text-indigo-200 hover:bg-indigo-500/30 disabled:opacity-40"
                >
                  {generatingSeo ? <Loader2 className="h-3 w-3 animate-spin" /> : <Wand2 className="h-3 w-3" />}
                  {generatingSeo ? 'Generating SEO...' : 'AI Auto-Fill SEO'}
                </button>
              </div>
              <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={100} className="studio-input w-full rounded-xl px-3 py-2.5" />
            </label>

            <label className="block space-y-1.5">
              <span className="font-semibold text-slate-300">Description</span>
              <textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} className="studio-input w-full rounded-xl px-3 py-2.5" />
            </label>
          </div>

          <div className="space-y-3.5">
            <label className="block space-y-1.5">
              <span className="font-semibold text-slate-300">Tags (comma-separated)</span>
              <input value={tagsText} onChange={(e) => setTagsText(e.target.value)} placeholder="shorts, tutorial, workflow" className="studio-input w-full rounded-xl px-3 py-2.5" />
            </label>

            {/* Upload Right Now vs Schedule Option */}
            <div className="studio-well space-y-2.5 rounded-xl border border-white/10 p-3">
              <div className="font-semibold text-slate-200">Publish Timing</div>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setPublishTiming('now')}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-xl py-2 font-semibold transition ${
                    publishTiming === 'now' ? 'bg-rose-600 text-white' : 'bg-white/5 text-slate-300 hover:bg-white/10'
                  }`}
                >
                  <UploadCloud className="h-3.5 w-3.5" /> Upload Now
                </button>
                <button
                  type="button"
                  onClick={() => setPublishTiming('schedule')}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-xl py-2 font-semibold transition ${
                    publishTiming === 'schedule' ? 'bg-violet-600 text-white' : 'bg-white/5 text-slate-300 hover:bg-white/10'
                  }`}
                >
                  <CalendarClock className="h-3.5 w-3.5" /> Schedule Drop
                </button>
              </div>
              {publishTiming === 'schedule' && (
                <div className="grid gap-2 pt-1 sm:grid-cols-2">
                  <label className="space-y-1">
                    <span className="text-[10px] text-slate-400">Date &amp; Time</span>
                    <input
                      type="datetime-local"
                      value={scheduleDatetime}
                      onChange={(e) => setScheduleDatetime(e.target.value)}
                      className="studio-input w-full rounded-xl px-2.5 py-2 text-[11px]"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[10px] text-slate-400">Schedule Mode</span>
                    <select
                      value={scheduleMode}
                      onChange={(e) => setScheduleMode(e.target.value as any)}
                      className="studio-input w-full rounded-xl px-2.5 py-2 text-[11px]"
                    >
                      <option value="local_auto_queue">Studio Auto-Upload Queue</option>
                      <option value="youtube_native">YouTube Native publishAt</option>
                    </select>
                  </label>
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3">
              <label className="space-y-1.5">
                <span className="font-semibold text-slate-300">Visibility (Default: PRIVATE)</span>
                <select value={privacyStatus} onChange={(e) => setPrivacyStatus(e.target.value as any)} className="studio-input w-full rounded-xl px-3 py-2.5">
                  <option value="private">Private (Recommended)</option>
                  <option value="unlisted">Unlisted</option>
                  <option value="public">Public (Requires explicit review)</option>
                </select>
              </label>
              <label className="space-y-1.5">
                <span className="font-semibold text-slate-300">Category</span>
                <select value={categoryId} onChange={(e) => setCategoryId(e.target.value)} className="studio-input w-full rounded-xl px-3 py-2.5">
                  <option value="22">People &amp; Blogs</option>
                  <option value="27">Education</option>
                  <option value="28">Science &amp; Technology</option>
                  <option value="24">Entertainment</option>
                  <option value="20">Gaming</option>
                  <option value="26">Howto &amp; Style</option>
                  <option value="1">Film &amp; Animation</option>
                </select>
              </label>
            </div>

            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={madeForKids} onChange={(e) => setMadeForKids(e.target.checked)} />
              Self-declared Made for Kids
            </label>

            {selectedVideo?.thumbnail_path && (
              <div>
                <div className="mb-1.5 flex items-center gap-1.5 text-slate-400">
                  <Sparkles className="h-3.5 w-3.5 text-indigo-300" /> Attached Thumbnail Preview:
                </div>
                <img src={apiUrl(`/api/library/videos/${selectedVideo.id}/thumbnail`)} alt="" className="aspect-video w-52 rounded-xl border border-white/10 object-cover shadow" />
              </div>
            )}

            {!status?.connected && publishTiming === 'now' && (
              <div className="rounded-xl border border-amber-500/25 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-200">
                Connect your Google YouTube OAuth 2.0 account above before starting the upload.
              </div>
            )}

            <button
              onClick={() => {
                if (!selectedVideo) return onNotify('Select a video first.', 'err');
                if (publishTiming === 'now' && !status?.connected) return onNotify('Connect YouTube OAuth 2.0 first.', 'err');
                if (publishTiming === 'schedule' && scheduleMode === 'youtube_native' && !status?.connected) {
                  return onNotify('YouTube Native publishAt ke liye pehle Google account connect karein (ya Auto-Upload Queue select karein).', 'err');
                }
                setReviewUseWebm(false);
                setShowReviewGate(true);
              }}
              className={`flex items-center gap-2 rounded-xl px-5 py-2.5 text-sm font-bold text-white shadow-lg transition hover:brightness-110 ${
                publishTiming === 'schedule'
                  ? 'bg-gradient-to-r from-violet-600 to-indigo-600'
                  : 'bg-gradient-to-r from-rose-600 to-red-600'
              }`}
            >
              {publishTiming === 'schedule' ? <CalendarClock className="h-4 w-4" /> : <Lock className="h-4 w-4" />}
              {publishTiming === 'schedule' ? 'Review & Schedule Upload' : 'Review & Confirm Upload'}
            </button>
          </div>
        </div>
      )}

      {/* Review Gate Confirmation Modal */}
      {showReviewGate && selectedVideo && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 backdrop-blur-md">
          <div className="studio-card w-full max-w-2xl space-y-4 rounded-2xl p-6 text-xs shadow-2xl">
            <div className="flex items-center gap-2 text-base font-bold text-white">
              <ShieldAlert className="h-5 w-5 text-amber-400" />
              {publishTiming === 'schedule' ? 'Confirm Scheduled YouTube Publish' : 'Confirm YouTube Upload Details'}
            </div>
            <video
              src={apiUrl(reviewUseWebm ? `/api/library/videos/${selectedVideo.id}/preview-webm` : `/api/library/videos/${selectedVideo.id}/stream`)}
              onError={() => !reviewUseWebm && setReviewUseWebm(true)}
              controls
              className="max-h-56 w-full rounded-xl bg-black"
            />
            <div className="studio-well grid gap-2 rounded-xl p-3.5">
              <div><span className="text-slate-500">Channel:</span> {selectedChannel?.title || 'Authenticated Default Channel'}</div>
              <div><span className="text-slate-500">Title:</span> {title}</div>
              <div><span className="text-slate-500">Privacy:</span> <strong className="uppercase text-emerald-300">{privacyStatus}</strong></div>
              <div><span className="text-slate-500">Tags:</span> {tagsText || 'None'}</div>
              {publishTiming === 'schedule' && (
                <div>
                  <span className="text-slate-500">Scheduled For:</span>{' '}
                  <strong className="text-violet-300">{new Date(scheduleDatetime).toLocaleString()}</strong> ({scheduleMode})
                </div>
              )}
            </div>
            <div className="flex justify-end gap-2.5">
              <button onClick={() => setShowReviewGate(false)} className="rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-slate-200">
                Cancel
              </button>
              <button
                onClick={handleConfirmUploadOrScheduleFromComposer}
                className="flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 font-bold text-white"
              >
                {publishTiming === 'schedule' ? <CalendarClock className="h-4 w-4" /> : <Upload className="h-4 w-4" />}
                {publishTiming === 'schedule' ? 'Confirm & Schedule Upload' : 'Confirm & Start Resumable Upload'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Standalone Quick Schedule Modal */}
      {schedModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
          <div className="studio-card w-full max-w-lg space-y-4 rounded-2xl border border-white/15 p-6 text-xs shadow-2xl">
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-base font-bold text-white">
                <CalendarClock className="h-4 w-4 text-violet-400" /> Schedule Video to YouTube
              </h3>
              <button onClick={() => setSchedModalOpen(false)} className="rounded-lg p-1 text-slate-400 hover:bg-white/10 hover:text-white">
                <X className="h-4 w-4" />
              </button>
            </div>

            {schedJobId ? (
              <div className="studio-well rounded-xl border border-cyan-500/30 bg-cyan-500/10 p-3 text-cyan-100">
                Linked to active build job: <strong>{schedTitle}</strong> (uploads automatically after render finishes!).
              </div>
            ) : (
              <label className="block space-y-1">
                <span className="font-semibold text-slate-300">Video to Schedule</span>
                <select
                  value={schedVideoId}
                  onChange={(e) => {
                    const v = usableVideos.find((x) => x.id === e.target.value);
                    setSchedVideoId(e.target.value);
                    if (v) {
                      setSchedTitle(v.metadata?.seo?.titles?.[0] || v.title);
                      setSchedDesc(v.metadata?.seo?.description || '');
                      setSchedTags((v.metadata?.seo?.tags || []).join(', '));
                    }
                  }}
                  className="studio-input w-full rounded-xl px-3 py-2"
                >
                  <option value="">Choose video...</option>
                  {usableVideos.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.title} ({v.category}, {v.width}×{v.height})
                    </option>
                  ))}
                </select>
              </label>
            )}

            <label className="block space-y-1">
              <span className="font-semibold text-slate-300">YouTube Title</span>
              <input value={schedTitle} onChange={(e) => setSchedTitle(e.target.value)} maxLength={100} className="studio-input w-full rounded-xl px-3 py-2" />
            </label>

            <div className="grid grid-cols-2 gap-3">
              <label className="space-y-1">
                <span className="font-semibold text-slate-300">Publish Date &amp; Time</span>
                <input
                  type="datetime-local"
                  value={schedWhen}
                  onChange={(e) => setSchedWhen(e.target.value)}
                  className="studio-input w-full rounded-xl px-3 py-2"
                />
              </label>
              <label className="space-y-1">
                <span className="font-semibold text-slate-300">Privacy</span>
                <select value={schedPrivacy} onChange={(e) => setSchedPrivacy(e.target.value as any)} className="studio-input w-full rounded-xl px-3 py-2">
                  <option value="private">Private</option>
                  <option value="unlisted">Unlisted</option>
                  <option value="public">Public</option>
                </select>
              </label>
            </div>

            <label className="block space-y-1">
              <span className="font-semibold text-slate-300">Schedule Delivery Mode</span>
              <select value={schedMode} onChange={(e) => setSchedMode(e.target.value as any)} className="studio-input w-full rounded-xl px-3 py-2">
                <option value="local_auto_queue">Studio Auto-Upload Queue (runs automatically at target time)</option>
                <option value="youtube_native">YouTube Native publishAt (uploads now as Private &amp; publishes automatically on YouTube)</option>
              </select>
            </label>

            <label className="flex items-center gap-2 text-slate-300">
              <input type="checkbox" checked={schedConfirm} onChange={(e) => setSchedConfirm(e.target.checked)} />
              Confirm YouTube upload details for {selectedChannel?.title || 'connected channel'}
            </label>

            <div className="flex justify-end gap-2">
              <button onClick={() => setSchedModalOpen(false)} className="rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-slate-300">
                Cancel
              </button>
              <button
                onClick={handleSaveScheduleModal}
                disabled={schedSaving}
                className="inline-flex items-center gap-1.5 rounded-xl bg-violet-600 px-4 py-2 font-bold text-white hover:bg-violet-500 disabled:opacity-50"
              >
                {schedSaving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CalendarClock className="h-3.5 w-3.5" />}
                Save Schedule
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
