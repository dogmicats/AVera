import React, { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { transport } from '@/adapters/transport';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

type Stage = 'idle' | 'checking' | 'downloading' | 'reading' | 'indexing' | 'verifying' | 'failed' | 'cancelled';
type Action = 'download' | 'cancel' | 'auto_on' | 'auto_off' | 'remove';
interface State {
  ready: boolean; enabled: boolean; version: string; total: number; auto_update: boolean;
  stage: Stage; running: boolean; percent?: number | null; message: string; checked_at: string;
}

const API = '/api/v1/scraper/r18-offline';
const STAGE: Record<Stage, string> = {
  idle: '空闲', checking: '检查更新中', downloading: '下载离线包中', reading: '读取数据中',
  indexing: '建立索引中', verifying: '校验索引中', failed: '未完成', cancelled: '已取消',
};
const isForbidden = (err: unknown) => {
  const e = err as { status?: number; code?: number; response?: { status?: number }; message?: string } | null;
  const s = e?.status ?? e?.code ?? e?.response?.status;
  return s === 401 || s === 403 || /\b(401|403)\b|forbidden|unauthorized|无权限/i.test(String(e?.message || ''));
};
const fmtTime = (v: string) => { const d = v ? new Date(v) : null; return !d ? '' : Number.isNaN(d.getTime()) ? v : d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }); };

export function R18OfflinePanel() {
  const scopeKey = useMemoryAccess().scope || 'default';
  const qc = useQueryClient();
  const genRef = useRef(0);
  const lockRef = useRef(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<'' | 'action' | 'upload'>('');
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [notice, setNotice] = useState('');
  const [forbiddenScope, setForbiddenScope] = useState('');
  const [pollScope, setPollScope] = useState('');

  useEffect(() => {
    genRef.current += 1; lockRef.current = false;
    setBusy(''); setConfirmRemove(false); setNotice('');
    if (fileRef.current) fileRef.current.value = '';
  }, [scopeKey]);

  const query = useQuery<State>({
    queryKey: ['r18-offline', scopeKey], queryFn: () => transport.request<State>(API),
    refetchInterval: pollScope === scopeKey ? 4000 : false, refetchOnWindowFocus: false, retry: false,
  });
  useEffect(() => { setPollScope(query.data?.running ? scopeKey : ''); if (query.data?.running) setConfirmRemove(false); }, [query.data?.running, scopeKey]);

  const run = async (fn: () => Promise<State>, failText: string, kind: 'action' | 'upload' = 'action') => {
    if (lockRef.current) return;
    const gen = genRef.current;
    const key = ['r18-offline', scopeKey] as const;
    lockRef.current = true; setBusy(kind); setNotice('');
    try {
      const next = await fn();
      if (gen !== genRef.current) return;
      if (next && typeof next.ready === 'boolean') qc.setQueryData(key, next);
      else void qc.invalidateQueries({ queryKey: key });
      setPollScope(next?.running ? scopeKey : '');
      setConfirmRemove(false);
    } catch (err) {
      if (gen !== genRef.current) return;
      if (isForbidden(err)) setForbiddenScope(scopeKey); else setNotice(failText);
    } finally {
      if (gen === genRef.current) { lockRef.current = false; setBusy(''); }
    }
  };

  const post = (action: Action) => run(
    () => transport.request<State>(API, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }) }),
    '操作未完成，请稍后重试。',
  );
  const onPickFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; e.target.value = '';
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.sql.gz')) { setNotice('请选择 .sql.gz 离线资料文件。'); return; }
    const fd = new FormData(); fd.append('file', file);
    void run(() => transport.request<State>(`${API}/file`, { method: 'POST', body: fd, timeoutMs: 600000 }), '上传导入未完成，建议直连服务器后重试。', 'upload');
  };

  if (forbiddenScope === scopeKey || isForbidden(query.error)) return null;
  if (query.isError && !query.data) return (
    <div className="glass-card p-4 flex items-center justify-between gap-3">
      <span className="text-xs text-[var(--text-dim)]">R18.dev 离线资料状态暂不可用，请重试。</span>
      <GlassCapsule size="sm" onClick={() => void query.refetch()}>重试</GlassCapsule>
    </div>
  );
  const s = query.data;
  if (!s) return null;

  const uploading = busy === 'upload', locked = Boolean(busy);
  const pct = typeof s.percent === 'number' && Number.isFinite(s.percent) ? Math.min(100, Math.max(0, Math.round(s.percent))) : null;
  const stageText = STAGE[s.stage] || '处理中', checked = fmtTime(s.checked_at), indet = pct === null || uploading;
  const badge = uploading ? '上传导入中' : s.running ? stageText : s.ready ? '已就绪' : '未安装';

  return (
    <div className="glass-card p-4 space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="text-sm font-semibold text-[var(--text-primary)]">R18.dev 离线资料</span>
          <span className="px-2 py-0.5 text-[11px] rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.26)]">{badge}</span>
          <span className="text-[11px] text-[var(--text-dim)]">在线刮削{s.enabled ? '已开启' : '未开启'}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {s.running ? <GlassCapsule size="sm" disabled={locked} onClick={() => void post('cancel')}>取消</GlassCapsule> : (
            <>
              <PrimaryCta size="sm" disabled={locked} onClick={() => void post('download')}>{s.ready ? (s.stage === 'failed' ? '重试更新' : '检查更新') : (s.stage === 'failed' ? '重试下载' : '一键下载离线资料')}</PrimaryCta>
              {s.ready || s.auto_update ? <GlassCapsule size="sm" active={s.auto_update} disabled={locked} onClick={() => void post(s.auto_update ? 'auto_off' : 'auto_on')}>每周自动更新 {s.auto_update ? '开' : '关'}</GlassCapsule> : null}
              <GlassCapsule size="sm" dim disabled={locked} onClick={() => fileRef.current?.click()}>{uploading ? '上传中…' : '手动导入 .sql.gz'}</GlassCapsule>
              {s.ready && !confirmRemove ? <GlassCapsule size="sm" dim disabled={locked} onClick={() => setConfirmRemove(true)}>移除离线索引</GlassCapsule> : null}
            </>
          )}
        </div>
      </div>
      <p className="text-xs text-[var(--text-dim)] leading-relaxed">命中后直接读取本地资料。图片和其他来源仍需联网。建立索引时可以继续使用片库。{!s.ready ? '下载约 280MB 并自动建索引，首次建议至少预留 4GB 可用空间。' : ''}</p>
      {s.ready ? <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--text-dim)]"><span>收录 {(s.total ?? 0).toLocaleString()} 条</span>{s.version ? <span>版本 {s.version}</span> : null}{checked ? <span>最近检查 {checked}</span> : null}</div> : null}
      {s.running || uploading ? (
        <div className="space-y-1">
          <div className="flex justify-between gap-2 text-[11px] text-[var(--text-dim)]"><span>{uploading ? '正在上传约 280MB 离线包，建议保持直连…' : `${stageText}，刷新或退出不会中断服务端${s.ready ? '，旧版离线资料仍可用' : ''}`}</span>{!indet ? <span>{pct}%</span> : null}</div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--soft)]"><div className={indet ? 'h-full w-1/3 rounded-full bg-[var(--accent)] glass-shimmer' : 'h-full rounded-full bg-[var(--accent)] transition-all duration-300'} style={indet ? undefined : { width: `${pct}%` }} /></div>
        </div>
      ) : s.stage === 'failed' || s.stage === 'cancelled' ? (
        <div className="text-xs text-[var(--ink)]">{s.message || (s.stage === 'failed' ? '离线资料准备未完成，请重试。' : '已取消。')}</div>
      ) : null}
      {confirmRemove && s.ready && !s.running ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--soft)] px-3 py-2 text-xs">
          <span className="text-[var(--text-primary)]">确认移除离线索引？不会清理媒体或片库，在线刮削设置保持原样。</span>
          <div className="flex items-center gap-2"><GlassCapsule size="sm" active disabled={locked} onClick={() => void post('remove')}>确认移除</GlassCapsule><GlassCapsule size="sm" dim disabled={locked} onClick={() => setConfirmRemove(false)}>返回</GlassCapsule></div>
        </div>
      ) : null}
      <div className="flex items-center justify-between gap-2 text-[11px]">
        <span className={notice || query.isError ? 'text-[var(--ink)]' : 'text-[var(--text-dim)]'}>{notice || (query.isError ? '状态刷新未完成，可点击重试。' : '手动导入需上传约 280MB，建议直连服务器，且不会自动开启联网。')}</span>
        {query.isError ? <GlassCapsule size="sm" dim onClick={() => void query.refetch()}>重试</GlassCapsule> : null}
      </div>
      <input ref={fileRef} type="file" accept=".sql.gz,.gz" className="hidden" onChange={onPickFile} />
    </div>
  );
}

export function OfflineSourceNotice({ onOpen }: { onOpen: () => void }) {
  const { scope } = useMemoryAccess();
  // Only persist an opaque account scope. Legacy connections stay in memory.
  const key = scope.startsWith('scope:') ? 'avera.r18.notice.v1.' + scope : '';
  const [hidden, setHidden] = useState(() => {
    try { return Boolean(key) && localStorage.getItem(key) === 'ignored'; }
    catch { return false; }
  });
  const state = useQuery<State>({
    queryKey: ['r18-offline', scope], queryFn: () => transport.request<State>(API),
    enabled: Boolean(scope) && !hidden && !transport.isDemoMode(),
    retry: false, refetchOnWindowFocus: false,
  });
  if (!scope || hidden || transport.isDemoMode() || !state.data || state.isFetching || state.isError ||
      state.data.ready !== false || state.data.running) return null;
  return <aside aria-label="离线资料建议" className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--stroke)] p-4">
    <div className="grow basis-64 space-y-1">
      <h3 className="text-sm font-medium">可选 · R18 离线资料</h3>
      <p className="text-xs leading-5 text-[var(--text-dim)]">在本地补充影片资料和演员作品，供刮削与追更共用。需要时可在「刮削与来源」中安装。</p>
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <GlassCapsule size="sm" onClick={onOpen}>查看资料来源</GlassCapsule>
      <GlassCapsule size="sm" dim onClick={() => {
        setHidden(true);
        try { if (key) localStorage.setItem(key, 'ignored'); }
        catch { /* Storage unavailable. Keep dismissed for this view. */ }
      }}>忽略提醒</GlassCapsule>
    </div>
  </aside>;
}
