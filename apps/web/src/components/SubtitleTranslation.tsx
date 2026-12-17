import { useCallback, useEffect, useRef, useState } from 'react';
import { transport } from '@/adapters/transport';

interface Track { revision:string; sid: string; label: string; language: string; count: number; reason: string; recommended: boolean; }
interface Job {
  state: 'queued' | 'running' | 'partial' | 'complete' | 'failed';
  source_sid: string; mode: string; done: number; required: number; exempt: number; hint: string; subtitle_id?: string;
}
interface TranslationState { tracks: Track[]; configured: boolean; job?: Job; }
interface Props { itemId: number; selected: string; onReady: () => void; }

const LABELS: Record<Job['state'], string> = { queued: '排队中', running: '翻译中', partial: '部分完成', complete: '已完成', failed: '失败' };
const IN_FLIGHT = (s?: Job['state']) => s === 'queued' || s === 'running';

function toErr(err: unknown): { text: string; denied: boolean } {
  const e = err as { status?: number; statusCode?: number; message?: string } | null;
  const msg = typeof e?.message === 'string' ? e.message : '';
  if ([e?.status, e?.statusCode].some((c) => c === 401 || c === 403) || /401|403|forbidden|unauthor|权限/i.test(msg)) {
    return { text: '暂无字幕翻译权限，请登录后重试或联系管理员。', denied: true };
  }
  if ((typeof navigator !== 'undefined' && !navigator.onLine) || !msg || /network|fetch|timeout|abort|load failed/i.test(msg)) {
    return { text: '网络连接异常，暂时无法获取翻译状态，请检查网络后重试。', denied: false };
  }
  return { text: '暂时无法处理，请重新核对字幕、权限和翻译额度。', denied: false };
}

export function SubtitleTranslation({ itemId, selected, onReady }: Props) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<TranslationState | null>(null);
  const [busy, setBusy] = useState<'load' | 'post' | null>(null);
  const [err, setErr] = useState<{ text: string; denied: boolean } | null>(null);
  const [sourceSid, setSourceSid] = useState('');
  const [mode, setMode] = useState<'zh' | 'bilingual'>('zh');
  const [autoRetry, setAutoRetry] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const aliveRef = useRef(true);
  const seqRef = useRef(0);
  const notifiedRef = useRef<string | null>(null);
  const sourceSidRef = useRef('');
  const selectedRef = useRef(selected);
  const onReadyRef = useRef(onReady);
  selectedRef.current = selected;
  onReadyRef.current = onReady;

  const url = `/api/v1/subtitles/translation/${itemId}`;
  const job = data?.job;
  const running = IN_FLIGHT(job?.state);

  const apply = useCallback((res: TranslationState) => {
    const tracks = res.tracks ?? [];
    setData({ ...res, tracks });
    setErr(null);
    const cur = sourceSidRef.current;
    if (!cur || !tracks.some((t) => t.sid === cur)) {
      const activeJob = res.job && (IN_FLIGHT(res.job.state) || res.job.state === 'partial') ? res.job : null;
      if (activeJob && (activeJob.mode === 'zh' || activeJob.mode === 'bilingual')) setMode(activeJob.mode);
      const next =
        (activeJob && tracks.find((t) => t.sid === activeJob.source_sid)?.sid) ||
        tracks.find((t) => t.recommended)?.sid ||
        tracks.find((t) => t.sid === selectedRef.current)?.sid ||
        tracks[0]?.sid ||
        '';
      sourceSidRef.current = next;
      setSourceSid(next);
    }
    if (res.job?.state === 'complete') {
      const key = `${itemId}:${res.job.subtitle_id ?? `${res.job.source_sid}:${res.job.mode}:${res.job.done}`}`;
      if (notifiedRef.current !== key) { notifiedRef.current = key; onReadyRef.current(); }
    }
  }, [itemId]);

  const load = useCallback(async (silent = false) => {
    const seq = ++seqRef.current;
    if (!silent) { setBusy('load'); setErr(null); }
    try {
      const res = await transport.request<TranslationState>(url);
      if (aliveRef.current && seq === seqRef.current) apply(res);
    } catch (e) {
      if (aliveRef.current && seq === seqRef.current) setErr(toErr(e));
    } finally {
      if (aliveRef.current && seq === seqRef.current && !silent) setBusy(null);
    }
  }, [url, apply]);

  const start = async () => {
    if (!sourceSid || busy === 'post' || running) return;
    const seq = ++seqRef.current;
    setBusy('post');
    setErr(null);
    try {
      const res = await transport.request<TranslationState>(url, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source_sid: sourceSid, mode, auto_retry: autoRetry, revision: track?.revision }),
      });
      if (aliveRef.current && seq === seqRef.current) { setConfirming(false); setAutoRetry(false); apply(res); }
    } catch (e) {
      if (aliveRef.current && seq === seqRef.current) setErr(toErr(e));
    } finally {
      if (aliveRef.current && seq === seqRef.current) setBusy(null);
    }
  };

  useEffect(() => { aliveRef.current = true; return () => { aliveRef.current = false; seqRef.current += 1; }; }, []);
  useEffect(() => {
    seqRef.current += 1; notifiedRef.current = null; sourceSidRef.current = '';
    setData(null); setErr(null); setSourceSid(''); setMode('zh'); setAutoRetry(false); setConfirming(false); setBusy(null);
  }, [itemId]);
  useEffect(() => { if (open) void load(false); else setConfirming(false); }, [open, itemId, load]);
  useEffect(() => {
    if (!open || !running || busy === 'post' || err) return;
    const id = window.setTimeout(() => void load(true), 2000);
    return () => window.clearTimeout(id);
  }, [open, running, busy, err, data, load]);

  const track = data?.tracks.find((t) => t.sid === sourceSid);
  const missing = job ? Math.max(0, job.required - job.done) : 0;
  const pct = job && job.required > 0 ? job.state === 'complete' ? 100 : Math.min(99, Math.floor((job.done / job.required) * 100)) : 0;
  const locked = running || !!busy;
  const action = job?.state === 'partial' && job.source_sid === sourceSid ? '仅补缺失' : job?.state === 'failed' && job.source_sid === sourceSid ? '重试生成' : '生成翻译字幕';

  return (
    <div className="mt-2 border-t border-[var(--stroke)] pt-2 text-xs text-[var(--ink)]">
      <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} className="flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left hover:bg-[var(--soft)]">
        <span className="font-medium">字幕翻译</span>
        <span className="shrink-0 text-[var(--text-dim)]">{job ? `${LABELS[job.state]} · ` : ''}{open ? '收起' : '展开'}</span>
      </button>
      {open && (
        <div className="mt-2 space-y-2 px-1">
          {err && (
            <div className="flex items-start justify-between gap-2 rounded border border-[var(--stroke)] bg-[var(--soft)] p-2">
              <span className="break-words">{err.text}</span>
              {!err.denied && <button type="button" onClick={() => void load(false)} className="shrink-0 rounded border border-[var(--stroke)] px-2 py-0.5 text-[var(--ink)]">重试</button>}
            </div>
          )}
          {busy === 'load' && !data && !err && <p className="text-[var(--text-dim)]">正在加载翻译状态…</p>}
          {data && !data.configured && <p className="rounded border border-[var(--stroke)] bg-[var(--soft)] p-2 text-[var(--text-dim)]">尚未配置字幕翻译服务，请在设置中配置后再试。</p>}
          {data?.configured && (
            <>
              {job && (
                <div className="space-y-1.5 rounded border border-[var(--stroke)] bg-[var(--soft)] p-2">
                  <div className="flex flex-wrap items-center justify-between gap-1">
                    <span className="font-medium">{LABELS[job.state]}（{job.mode === 'bilingual' ? '双语' : '中文'}）</span>
                    <span className="text-[var(--text-dim)]">{job.done}/{job.required}{job.exempt > 0 ? ` · 免翻${job.exempt}` : ''}{missing > 0 && !running ? ` · 缺${missing}` : ''}</span>
                  </div>
                  <div className="h-1 w-full overflow-hidden rounded bg-[var(--stroke)]"><div className="h-full bg-[var(--ink)] transition-all" style={{ width: `${pct}%` }} /></div>
                  {job.hint && <p className="break-words text-[var(--text-dim)]">{job.hint}</p>}
                  {running && <p className="text-[var(--text-dim)]">离开此页后仍在后台继续，稍后可回到此处查看进度。</p>}
                  {job.state === 'complete' && <p>翻译已完成，请在上方字幕列表手动选择新轨道。</p>}
                  {job.state === 'partial' && <p className="text-[var(--text-dim)]">存在未译缺口，可点击“仅补缺失”继续补全。</p>}
                </div>
              )}
              {data.tracks.length === 0 ? (
                <p className="text-[var(--text-dim)]">当前视频暂无可用于翻译的原文字幕轨。</p>
              ) : (
                <div className="space-y-2">
                  <label className="block space-y-1">
                    <span className="text-[var(--text-dim)]">原语字幕轨（仅新增独立轨，不覆盖原轨）</span>
                    <select value={sourceSid} disabled={locked} onChange={(e) => { sourceSidRef.current = e.target.value; setSourceSid(e.target.value); setConfirming(false); }} className="w-full min-w-0 rounded border border-[var(--stroke)] bg-[var(--soft)] px-2 py-1 text-xs text-[var(--ink)] disabled:opacity-50">
                      {data.tracks.map((t) => <option key={t.sid} value={t.sid}>{t.label}（{t.language} · {t.count}条{t.recommended ? ' · 推荐' : ''}{t.sid === selected ? ' · 当前' : ''}）</option>)}
                    </select>
                  </label>
                  {track?.reason && <p className="break-words text-[var(--text-dim)]">覆盖说明：{track.reason}</p>}
                  <div className="flex gap-1.5">
                    {(['zh', 'bilingual'] as const).map((m) => (
                      <button key={m} type="button" disabled={locked} onClick={() => { setMode(m); setConfirming(false); }} className={`flex-1 rounded border px-2 py-1 disabled:opacity-50 ${mode === m ? 'border-[var(--ink)] bg-[var(--soft)] font-medium text-[var(--ink)]' : 'border-[var(--stroke)] text-[var(--text-dim)]'}`}>
                        {m === 'zh' ? '仅中文' : '双语（复用已有译文）'}
                      </button>
                    ))}
                  </div>
                  <p className="text-[var(--text-dim)]">已有翻译可直接复用生成双语，且不会覆盖原轨。</p>
                  <label className="flex items-center gap-1.5 text-[var(--text-dim)]">
                    <input type="checkbox" checked={autoRetry} disabled={locked} onChange={(e) => { setAutoRetry(e.target.checked); setConfirming(false); }} className="accent-[var(--ink)]" />
                    <span>自动补缺（仅限本次，默认关）</span>
                  </label>
                  {!confirming ? (
                    <button type="button" disabled={locked || !data.configured || !sourceSid || track?.language === '中文或汉字为主' || track?.language === '未识别对白'} onClick={() => setConfirming(true)} className="w-full rounded border border-[var(--ink)] bg-[var(--soft)] px-2.5 py-1.5 font-medium text-[var(--ink)] disabled:opacity-50">
                      {running && job ? `${LABELS[job.state]}…` : action}
                    </button>
                  ) : (
                    <div className="space-y-1.5 rounded border border-[var(--stroke)] bg-[var(--soft)] p-2">
                      <p className="break-words">确认{action}？将外发原轨字幕文本并消耗翻译预算，仅生成新轨不覆盖原轨{mode === 'bilingual' ? '，双语将优先复用已有翻译' : ''}，自动补缺本次{autoRetry ? '开启' : '关闭'}。</p>
                      <div className="flex gap-1.5">
                        <button type="button" disabled={busy === 'post'} onClick={() => void start()} className="flex-1 rounded border border-[var(--ink)] bg-[var(--soft)] px-2 py-1 font-medium text-[var(--ink)] disabled:opacity-50">{busy === 'post' ? '提交中…' : '确认开始'}</button>
                        <button type="button" disabled={busy === 'post'} onClick={() => setConfirming(false)} className="rounded border border-[var(--stroke)] px-2.5 py-1 text-[var(--text-dim)] disabled:opacity-50">取消</button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
