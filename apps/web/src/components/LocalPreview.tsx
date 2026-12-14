import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronUp, Film, Play, RefreshCw } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { SkeletonBlock } from '@/components/ui/GlassKit';

export interface LocalPreviewProps { itemId: number; sourceId: number; onPlay?: () => void }
interface SampleFrame { t: number; url: string }
interface SampleResponse {
  ok: boolean; reason?: string; source_id: number; revision: string; label: string; frames: SampleFrame[];
}
interface PreviewState {
  open: boolean; loading: boolean; data: SampleResponse | null; error: string;
  notice: string; loaded: Record<number, boolean>; broken: Record<number, boolean>; verifyingIdx: number | null; fetchKey: number;
}
const INIT: PreviewState = {
  open: false, loading: false, data: null, error: '', notice: '', loaded: {}, broken: {}, verifyingIdx: null, fetchKey: 0,
};

function formatTime(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function mapFallback(reason?: string, err?: unknown): string {
  const r = err && typeof err === 'object' ? (err as { status?: unknown; name?: unknown; message?: unknown }) : null;
  const st = typeof r?.status === 'number' ? r.status : 0;
  if (reason?.startsWith('片源已变化')) return '片源已变化或当前不可用，请刷新后重新选择本地版本。';
  if (reason?.startsWith('服务器缺少')) return '服务器缺少 FFmpeg 或 FFprobe。安装后重试，也可以直接播放。';
  if (reason?.startsWith('本机正在')) return '本机正在处理其他画面。稍后再试，也可以直接播放。';
  const raw = `${reason ?? ''} ${typeof r?.name === 'string' ? r.name : ''} ${typeof r?.message === 'string' ? r.message : ''}`.toLowerCase();
  if (st === 401 || st === 403 || /401|403|unauth|forbid|denied|perm|hidden|access/.test(raw)) return '当前账号无法查看此文件，请检查登录状态和片库权限。';
  if (/timeout|timed|abort/.test(raw)) return '取样超时，请稍后重试，仍可直接播放。';
  if (st === 404 || /404|not_found|missing|offline|unavail|cloud|remote|unsupport/.test(raw)) return '该本地文件暂不可取样，仍可直接播放。';
  return '暂时没有可用的正片取样，仍可直接播放。';
}

export const LocalPreview: React.FC<LocalPreviewProps> = ({ itemId, sourceId, onPlay }) => {
  const navigate = useNavigate();
  const { authUser, connected, bossMode, transportCfg } = useApp();
  const scopeKey = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const canUse = Boolean(
    connected && !transport.isDemoMode() && !bossMode && scopeKey &&
    Number.isInteger(itemId) && itemId > 0 && Number.isInteger(sourceId) && sourceId > 0,
  );
  const scopeSig = `${itemId}:${sourceId}:${scopeKey}:${canUse ? 1 : 0}`;
  const [st, setSt] = useState<PreviewState>(INIT);
  const panel = useRef<HTMLDivElement>(null);
  const seqRef = useRef(0);
  const mountedRef = useRef(true);
  const scopeRef = useRef(scopeSig);
  scopeRef.current = scopeSig;

  const isStale = (seq: number, sig: string) => !mountedRef.current || seqRef.current !== seq || scopeRef.current !== sig;
  const resetPanel = useCallback(() => { seqRef.current += 1; setSt(INIT); }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; seqRef.current += 1; };
  }, []);
  useLayoutEffect(() => { resetPanel(); }, [scopeSig, resetPanel]);

  useLayoutEffect(() => {
    if (st.open && !st.loading) panel.current?.scrollIntoView({ block: 'nearest' });
  }, [st.open, st.loading]);

  const fetchSamples = useCallback(async () => {
    if (!canUse) return;
    const seq = ++seqRef.current;
    const sig = scopeRef.current;
    setSt((p) => ({ ...INIT, open: true, loading: true, fetchKey: p.fetchKey }));
    try {
      const res = await transport.request<SampleResponse>('/api/v1/discovery/samples/' + itemId, {
        method: 'POST', body: JSON.stringify({ source_id: sourceId, inline: transportCfg.mode === 'direct' }), timeoutMs: 30000,
      });
      if (isStale(seq, sig)) return;
      const frames = Array.isArray(res?.frames)
        ? res.frames.filter((f) => f && typeof f.t === 'number' && Number.isFinite(f.t) && f.t >= 0 && typeof f.url === 'string' && f.url.trim()).slice(0, 4)
        : [];
      if (!res?.ok || res.source_id !== sourceId || !res.revision || frames.length === 0) {
        setSt((p) => ({ ...p, loading: false, data: null, error: mapFallback(res?.reason) }));
      } else {
        setSt((p) => ({ ...p, loading: false, data: { ...res, frames }, error: '', fetchKey: p.fetchKey + 1 }));
      }
    } catch (err) {
      if (isStale(seq, sig)) return;
      setSt((p) => ({ ...p, loading: false, data: null, error: mapFallback(undefined, err) }));
    }
  }, [canUse, itemId, sourceId, transportCfg.mode]);

  const handleFrameClick = useCallback(async (frame: SampleFrame, idx: number) => {
    const rev = st.data?.revision;
    if (!canUse || !rev || st.data?.source_id !== sourceId || !st.loaded[idx] || st.broken[idx] || st.verifyingIdx !== null || !transport.resolveMediaUrl(frame.url)) return;
    const seq = ++seqRef.current;
    const sig = scopeRef.current;
    setSt((p) => ({ ...p, verifyingIdx: idx, notice: '' }));
    try {
      const res = await transport.request<SampleResponse>('/api/v1/discovery/samples/' + itemId, {
        method: 'POST', body: JSON.stringify({ source_id: sourceId, verify: rev }), timeoutMs: 30000,
      });
      if (isStale(seq, sig)) return;
      if (res?.ok && res.source_id === sourceId && res.revision === rev) {
        onPlay?.();
        navigate('/play/' + itemId + '?key=f' + sourceId + '&t=' + Math.floor(frame.t));
        return;
      }
      setSt((p) => ({ ...p, verifyingIdx: null, notice: '画面或文件已变动，请刷新取样后再跳转。' }));
    } catch {
      if (isStale(seq, sig)) return;
      setSt((p) => ({ ...p, verifyingIdx: null, notice: '校验未通过，请刷新取样后再试，仍可直接播放。' }));
    }
  }, [canUse, itemId, navigate, onPlay, sourceId, st.loaded, st.broken, st.data, st.verifyingIdx]);

  if (!canUse) return null;
  if (!st.open) {
    return (
      <div onClick={(e) => e.stopPropagation()} className="inline-flex max-w-full">
        <button type="button" onClick={() => void fetchSamples()} className="inline-flex items-center gap-1.5 h-7 px-2.5 rounded-full text-[11px] font-medium text-[var(--text-dim)] hover:text-[var(--text-primary)] bg-white/[0.04] hover:bg-white/[0.08] border border-[var(--stroke)] transition-colors cursor-pointer">
          <Film className="w-3 h-3 text-[var(--ink)] shrink-0" /><span>看正片画面</span>
        </button>
      </div>
    );
  }

  const frames = st.data && st.data.source_id === sourceId ? st.data.frames : [];
  const label = st.data?.label?.trim() || '';
  const hasPlayable = frames.some((f, i) => !st.broken[i] && Boolean(transport.resolveMediaUrl(f.url)));

  return (
    <div ref={panel} data-samples="" onClick={(e) => e.stopPropagation()} className="scroll-mt-20 scroll-mb-24 w-full max-w-xl rounded-xl bg-white/[0.03] border border-[var(--stroke)] p-2 space-y-1.5">
      <div className="flex items-center justify-between gap-1.5 min-w-0">
        <div className="flex items-center gap-1.5 min-w-0">
          <Film className="w-3 h-3 text-[var(--ink)] shrink-0" />
          <span className="text-[11px] font-semibold text-[var(--text-primary)] shrink-0">正片取样</span>
          {label ? <span title={label} className="px-1.5 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] font-medium truncate">{label}</span> : null}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {!st.loading ? <button type="button" onClick={() => void fetchSamples()} aria-label="刷新正片取样" title="刷新正片取样" className="p-1 rounded-md text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-white/[0.08] transition-colors cursor-pointer"><RefreshCw className="w-3 h-3" /></button> : null}
          <button type="button" onClick={resetPanel} aria-label="收起正片取样" className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-[10px] text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-white/[0.08] transition-colors cursor-pointer"><ChevronUp className="w-3 h-3" />收起</button>
        </div>
      </div>
      {st.loading ? (
        <div className="space-y-1.5">
          <div className="text-[10px] text-[var(--text-dim)]">正在取样本地正片画面…</div>
          <div className="grid grid-cols-2 gap-1.5">{[0, 1, 2, 3].map((i) => <SkeletonBlock key={i} className="w-full aspect-video rounded-lg" />)}</div>
        </div>
      ) : st.error ? (
        <div className="py-1 space-y-1.5">
          <p className="text-[11px] text-[var(--text-dim)] leading-relaxed">{st.error}</p>
          <button type="button" onClick={() => void fetchSamples()} className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-[10px] font-medium text-[var(--ink)] bg-[var(--soft)] hover:bg-white/10 transition-colors cursor-pointer"><RefreshCw className="w-3 h-3" />重新取样</button>
        </div>
      ) : (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2 text-[10px]">
            <span className={st.notice || !hasPlayable ? 'text-[var(--ink)]' : 'text-[var(--text-dim)]'}>{st.notice || (hasPlayable ? '点画面从这里播放' : '取样画面已失效，请刷新，仍可直接播放。')}</span>
            {st.notice || !hasPlayable ? <button type="button" onClick={() => void fetchSamples()} className="text-[var(--ink)] hover:underline shrink-0 cursor-pointer">刷新取样</button> : null}
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            {frames.map((frame, idx) => {
              const url = transport.resolveMediaUrl(frame.url);
              const ts = formatTime(frame.t);
              if (st.broken[idx] || !url) {
                return <div key={`${st.fetchKey}-${idx}`} className="aspect-video rounded-lg bg-[var(--card)] border border-[var(--stroke)] flex flex-col items-center justify-center gap-0.5 text-[var(--text-faint)] select-none"><Film className="w-3.5 h-3.5 opacity-60" /><span className="text-[10px]">画面已失效</span></div>;
              }
              return (
                <button key={`${st.fetchKey}-${idx}`} type="button" disabled={!st.loaded[idx] || st.verifyingIdx !== null} onClick={() => void handleFrameClick(frame, idx)} aria-label={`从 ${ts} 播放`} className="group relative aspect-video rounded-lg overflow-hidden bg-[var(--card)] border border-[var(--stroke)] hover:border-[var(--ink)] transition-colors cursor-pointer disabled:cursor-wait text-left">
                  <img src={url} alt={`正片取样 ${ts}`} loading="lazy" onLoad={() => setSt((p) => p.data !== st.data ? p : ({ ...p, loaded: { ...p.loaded, [idx]: true } }))} onError={() => { if (st.verifyingIdx === idx) seqRef.current += 1; setSt((p) => p.data !== st.data ? p : ({ ...p, verifyingIdx: p.verifyingIdx === idx ? null : p.verifyingIdx, broken: { ...p.broken, [idx]: true } })); }} className="w-full h-full object-contain" />
                  <span className="absolute inset-0 bg-black/0 group-hover:bg-black/30 transition-colors flex items-center justify-center"><Play className="w-4 h-4 text-white fill-current opacity-0 group-hover:opacity-95 transition-opacity" /></span>
                  {st.verifyingIdx === idx ? <span className="absolute inset-0 bg-black/60 flex items-center justify-center text-[10px] font-medium text-white">校验中…</span> : null}
                  <span className="absolute bottom-1 right-1 px-1 py-0.5 rounded bg-black/75 text-white text-[10px] font-semibold tabular-nums leading-none">{ts}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};

export default LocalPreview;
