import { SiteRepairLink } from '@/components/SiteRepairLink';
import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  CheckCircle2,
  ExternalLink,
  ListChecks,
  RefreshCw,
  Search,
  ShieldCheck,
  Subtitles,
  Trash2,
  XCircle,
  Zap,
} from 'lucide-react';
import { compareSubtitleScores } from '@/api/client';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

interface HealthFilmItem {
  metadata_id: number;
  content_type?: string;
  canonical_key: string;
  number: string;
  title: string;
  status: string;
  detail: string;
  queue_state?: string;
}

interface HealthResp {
  total?: number;
  with_sub?: number;
  native_cn?: number;
  missing?: number;
  matched_total?: number;
  items?: HealthFilmItem[];
  meta?: { total?: number; counts?: { ok?: number; none?: number; foreign?: number } };
}

interface SubAutoTask {
  id: number;
  state: string;
  scope: string;
  total: number;
  done: number;
  ok_count: number;
  note?: string;
  error?: string;
  created_at?: string;
}

interface OwnedSubItem {
  canonical_key: string;
  filename: string;
  display_name?: string;
  source: string;
  provider: string;
  created_at: string;
  exists: boolean;
  lang: string;
}

interface OnlineSubCandidate {
  provider: string;
  name: string;
  lang?: string;
  lang_tag?: string;
  score: number;
  score_kind?: string;
  reasons?: string[];
  ref: string;
}

interface SubProviderError {
  provider: string;
  error: string;
  captcha?: boolean;
}

const TASK_STATE_LABEL: Record<string, { label: string; cls: string }> = {
  running: { label: '寻字中…', cls: 'text-[var(--ink)]' },
  queued: { label: '排队中', cls: 'text-sky-300' },
  done: { label: '已完成', cls: 'text-emerald-300' },
  cancelled: { label: '已取消', cls: 'text-[var(--text-faint)]' },
  failed: { label: '失败', cls: 'text-rose-300' },
};

export const SubtitleWorkbenchPanel: React.FC = () => {
  const navigate = useNavigate();
  const { pushToast } = useApp();

  const [tab, setTab] = useState<'none' | 'missing' | 'tasks' | 'owned' | 'sources'>('none');
  const [searchQ, setSearchQ] = useState('');
  const [contentType, setContentType] = useState('');
  const filter = tab === 'missing' ? contentType : '';
  const [ownedQ, setOwnedQ] = useState('');
  const [selectedCks, setSelectedCks] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  // 单部在线搜字幕弹层状态
  const [searchModal, setSearchModal] = useState<{
    ck: string;
    number: string;
    loading: boolean;
    scoring: boolean;
    items: OnlineSubCandidate[];
    errors: SubProviderError[];
  } | null>(null);

  // JavZimu 验证码状态
  const [captchaId, setCaptchaId] = useState('');
  const [captchaImg, setCaptchaImg] = useState('');
  const [captchaCode, setCaptchaCode] = useState('');

  const { data: health, isError: healthFailed, isLoading: checking, refetch: refetchHealth } = useQuery({
    queryKey: ['v1-sub-health', filter, tab === 'missing' ? searchQ : ''],
    queryFn: async () => {
      const sp = new URLSearchParams({ status: 'none', limit: '60', offset: '0' });
      if (filter) sp.set('content_type', filter);
      if (tab === 'missing' && searchQ.trim()) sp.set('q', searchQ.trim());
      const result = await transport.request<HealthResp>(`/api/v1/subtitles/health?${sp}`);
      // 旧版 v1 忽略分类参数时，使用支持同一参数的兼容路由，避免跨分类批量补字。
      if (filter && result.items?.some(({ content_type: type }) =>
        type !== undefined && (type === 'fc2' || !type ? 'jav' : type) !== filter)) {
        return transport.request<HealthResp>(`/api/user/subtitles/health?${sp}`);
      }
      return result;
    },
  });

  const { data: tasksResp, refetch: refetchTasks } = useQuery({
    queryKey: ['v1-sub-auto-tasks'],
    queryFn: () => transport.request<{ items?: SubAutoTask[]; active?: number }>('/api/v1/subtitles/auto/tasks?limit=20'),
    refetchInterval: tab === 'tasks' ? 3000 : 15000,
  });

  const { data: queueResp, refetch: refetchQueue } = useQuery({
    queryKey: ['v1-sub-queue'],
    queryFn: () =>
      transport.request<{ items?: Array<Record<string, unknown>>; counts?: Record<string, number> }>('/api/v1/subtitles/queue'),
    enabled: tab === 'tasks',
  });

  const { data: ownedResp, refetch: refetchOwned } = useQuery({
    queryKey: ['v1-sub-owned', ownedQ],
    queryFn: () => {
      const sp = new URLSearchParams({ limit: '100' });
      if (ownedQ.trim()) sp.set('q', ownedQ.trim());
      return transport.request<{ total?: number; items?: OwnedSubItem[] }>(`/api/v1/subtitles/owned?${sp.toString()}`);
    },
    enabled: tab === 'owned',
  });

  const { data: providersResp, refetch: refetchProviders } = useQuery({
    queryKey: ['v1-sub-providers'],
    queryFn: () =>
      transport.request<{
        providers?: Array<{ id?: string; provider_id?: string; name?: string; label?: string; note?: string; enabled?: boolean }>;
        items?: Array<{ id?: string; provider_id?: string; name?: string; label?: string; note?: string; enabled?: boolean }>;
      }>('/api/v1/subtitles/providers'),
    enabled: tab === 'sources',
  });

  const { data: jzStatus, refetch: refetchJz } = useQuery({
    queryKey: ['v1-sub-javzimu-status'],
    queryFn: () => transport.request<Record<string, unknown>>('/api/v1/subtitles/javzimu/status'),
    enabled: tab === 'sources',
  });

  const nativeCn = Number(health?.native_cn ?? 0);
  const withSub = Number(health?.with_sub ?? health?.meta?.counts?.ok ?? 0);
  const missingSub = Number(health?.missing ?? health?.meta?.counts?.none ?? 0);
  const missingItems = health?.items || [];
  const tasks = tasksResp?.items || [];
  const activeTasks = Number(tasksResp?.active || 0);
  const queueItems = queueResp?.items || [];
  const ownedItems = ownedResp?.items || [];
  const providers = providersResp?.providers || providersResp?.items || [];

  const allMissingSelected =
    missingItems.length > 0 && missingItems.every((it) => selectedCks.includes(it.canonical_key));

  const startBatchAutoMatch = async (cks: string[]) => {
    if (cks.length === 0) {
      pushToast('没有可处理的缺字幕影片', 'info');
      return;
    }
    setBusy(true);
    try {
      await transport.request('/api/v1/subtitles/auto', {
        method: 'POST',
        body: JSON.stringify({ canonical_keys: cks.slice(0, 200), min_score: 65, lang: 'chs' }),
      });
      pushToast(`已提交 ${Math.min(cks.length, 200)} 部影片后台自动寻字`, 'accent');
      setSelectedCks([]);
      setTab('tasks');
      await refetchTasks();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '启动自动寻字失败', 'danger');
    } finally {
      setBusy(false);
    }
  };

  const openSingleSearch = async (ck: string, num: string) => {
    setSearchModal({ ck, number: num, loading: true, scoring: false, items: [], errors: [] });
    try {
      const res = await transport.request<{ items?: OnlineSubCandidate[]; errors?: SubProviderError[] }>(
        `/api/v1/subtitles/search?canonical_key=${encodeURIComponent(ck)}&q=${encodeURIComponent(num)}`,
        { timeoutMs: 30000 },
      );
      const list = Array.isArray(res.items) ? res.items : [];
      const errs = Array.isArray(res.errors) ? res.errors : [];
      setSearchModal({ ck, number: num, loading: false, scoring: list.length > 0, items: list, errors: errs });
      if (list.length > 0) {
        try {
          const scRes = await transport.request<{
            scores?: Record<string, { score: number; score_kind?: string; reasons?: string[] }>;
          }>('/api/v1/subtitles/score', {
            method: 'POST',
            body: JSON.stringify({ canonical_key: ck, items: list.slice(0, 14) }),
            timeoutMs: 40000,
          });
          const scores = scRes.scores || {};
          setSearchModal((prev) => {
            if (!prev || prev.ck !== ck) return prev;
            const merged = prev.items
              .map((it) => {
                const hit = scores[it.ref];
                return hit ? { ...it, score: hit.score, score_kind: hit.score_kind || 'meta', reasons: hit.reasons || it.reasons } : it;
              })
              .sort(compareSubtitleScores);
            return { ...prev, scoring: false, items: merged };
          });
        } catch {
          setSearchModal((prev) => (prev && prev.ck === ck ? { ...prev, scoring: false } : prev));
        }
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '在线搜索字幕失败', 'danger');
      setSearchModal({ ck, number: num, loading: false, scoring: false, items: [], errors: [] });
    }
  };

  return (
    <section className="glass-card p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2 text-sm font-bold text-white">
            <Subtitles className="w-4 h-4 text-[var(--ink)]" />
            <span>全库字幕管理工作台</span>
            {activeTasks > 0 && <span className="text-xs text-[var(--ink)]">寻字中 {activeTasks}</span>}
          </div>
          <div className="text-[11px] text-[var(--text-faint)]">
            在线下载的中文字幕全部独立托管，绝不改动原盘文件；支持批量寻字、单部挑字与已存字幕管理。
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <PrimaryCta
            size="sm"
            disabled={busy || missingItems.length === 0}
            onClick={() => void startBatchAutoMatch(missingItems.slice(0, 50).map((i) => i.canonical_key))}
          >
            <Zap className="w-3.5 h-3.5" /> 一键补全 50 部缺字幕
          </PrimaryCta>
          <GlassCapsule
            size="sm"
            active={tab === 'missing'}
            onClick={() => setTab((v) => (v === 'missing' ? 'none' : 'missing'))}
          >
            缺字幕影片 ({missingSub.toLocaleString()})
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={tab === 'tasks'}
            onClick={() => setTab((v) => (v === 'tasks' ? 'none' : 'tasks'))}
          >
            <ListChecks className="w-3.5 h-3.5" /> 寻字任务 {activeTasks > 0 ? `(${activeTasks})` : ''}
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={tab === 'owned'}
            onClick={() => setTab((v) => (v === 'owned' ? 'none' : 'owned'))}
          >
            已存字幕台账
          </GlassCapsule>
          <GlassCapsule
            size="sm"
            active={tab === 'sources'}
            onClick={() => setTab((v) => (v === 'sources' ? 'none' : 'sources'))}
          >
            <ShieldCheck className="w-3.5 h-3.5" /> 字幕源
          </GlassCapsule>
          <GlassCapsule size="sm" title="刷新字幕体检" onClick={() => { void refetchHealth(); void refetchTasks(); }}>
            <RefreshCw className="w-3.5 h-3.5" />
          </GlassCapsule>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 text-xs tabular-nums">
        {health ? <>
          <span className="rounded-xl bg-white/5 px-3 py-2">已有字幕 <b className="ml-1 text-emerald-300">{withSub.toLocaleString()}</b></span>
          <span className="rounded-xl bg-white/5 px-3 py-2">真正缺字幕 <b className="ml-1 text-amber-200">{missingSub.toLocaleString()}</b></span>
          {nativeCn > 0 && <span className="rounded-full bg-white/5 px-3 py-1 text-[var(--text-dim)]">已自动排除 {nativeCn} 部原生中文（国产/网黄/漫剧）免补字</span>}
        </> : healthFailed ? '无法读取字幕状态，请刷新重试' : '正在读取字幕状态…'}
      </div>

      {/* Tab 1: 缺字幕影片列表（搜索 + 勾选批量寻字 + 单部在线挑字） */}
      {tab === 'missing' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          <div className="flex flex-wrap gap-2">
            {[['', '全部需补字'], ['jav', '日本影片 (JAV/FC2)'], ['anime', '里番动漫'], ['western', '欧美影片']].map(([value, label]) => (
              <GlassCapsule key={value} size="sm" active={filter === value}
                onClick={() => { setContentType(value); setSelectedCks([]); }}>{label}</GlassCapsule>
            ))}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="relative flex-1 min-w-[200px] max-w-md">
              <Search className="w-3.5 h-3.5 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                value={searchQ}
                onChange={(e) => { setSearchQ(e.target.value); setSelectedCks([]); }}
                placeholder="按番号或片名搜索缺字幕影片…"
                className="w-full pl-8 pr-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-white">
                <input
                  type="checkbox"
                  checked={allMissingSelected}
                  onChange={() =>
                    setSelectedCks(allMissingSelected ? [] : missingItems.map((i) => i.canonical_key))
                  }
                  className="accent-[var(--accent)]"
                />
                全选当前 ({missingItems.length})
              </label>
              <PrimaryCta
                size="sm"
                disabled={busy || selectedCks.length === 0}
                onClick={() => void startBatchAutoMatch(selectedCks)}
              >
                <Zap className="w-3.5 h-3.5" /> 批量自动寻字 ({selectedCks.length})
              </PrimaryCta>
              <GlassCapsule
                size="sm"
                disabled={busy || selectedCks.length === 0}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await transport.request('/api/v1/subtitles/queue/add', {
                      method: 'POST',
                      body: JSON.stringify({ canonical_keys: selectedCks, lang: 'chs' }),
                    });
                    pushToast(`已将 ${selectedCks.length} 部加入待配队列`, 'accent');
                    setSelectedCks([]);
                    await refetchHealth();
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                加入待配队列
              </GlassCapsule>
            </div>
          </div>

          <div className="space-y-1.5 max-h-[380px] overflow-y-auto pr-1">
            {missingItems.map((it) => {
              const checked = selectedCks.includes(it.canonical_key);
              return (
                <div
                  key={it.canonical_key}
                  className="px-3 py-2.5 rounded-xl bg-black/30 border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2"
                >
                  <label className="flex items-center gap-2.5 min-w-0 flex-1 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setSelectedCks((prev) =>
                          prev.includes(it.canonical_key)
                            ? prev.filter((x) => x !== it.canonical_key)
                            : [...prev, it.canonical_key],
                        )
                      }
                      className="accent-[var(--accent)] shrink-0"
                    />
                    <span className="font-mono font-semibold text-[var(--ink)] shrink-0">{it.number}</span>
                    <span className="text-white/90 truncate">{it.title || it.number}</span>
                    {it.queue_state ? (
                      <span className="px-1.5 py-0.5 rounded bg-white/[0.08] text-[10px] text-[var(--text-dim)] shrink-0">
                        队列：{it.queue_state}
                      </span>
                    ) : null}
                  </label>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <GlassCapsule size="sm" onClick={() => void openSingleSearch(it.canonical_key, it.number)}>
                      <Search className="w-3 h-3" /> 在线找字
                    </GlassCapsule>
                    <GlassCapsule size="sm" onClick={() => navigate(`/item/${it.metadata_id}`)}>
                      <ExternalLink className="w-3 h-3" /> 详情
                    </GlassCapsule>
                  </div>
                </div>
              );
            })}
            {missingItems.length === 0 ? (
              <div className="py-6 text-center text-[var(--text-dim)]">{checking ? '正在检查…' : healthFailed ? '请刷新后重试' : '没有符合条件的缺字幕影片'}</div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Tab 2: 自动寻字任务进度与队列 */}
      {tab === 'tasks' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-4 text-xs">
          <div className="space-y-2">
            <div className="font-semibold text-white">批量自动寻字任务 ({tasks.length})</div>
            {tasks.length === 0 ? (
              <div className="py-4 text-center text-[var(--text-dim)]">暂无后台寻字记录，可在上方点击「一键补全 50 部缺字幕」启动。</div>
            ) : (
              <div className="space-y-2 max-h-[260px] overflow-y-auto pr-1">
                {tasks.map((t) => {
                  const st = TASK_STATE_LABEL[t.state] || { label: t.state, cls: 'text-[var(--text-dim)]' };
                  const pct = t.total > 0 ? Math.min(100, Math.round((t.done / t.total) * 100)) : 0;
                  return (
                    <div key={t.id} className="p-3 rounded-xl bg-black/30 border border-[var(--stroke)] space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-white">任务 #{t.id}（{t.scope}）</span>
                          <span className={`font-semibold ${st.cls}`}>{st.label}</span>
                          <span className="text-[var(--text-dim)] tabular-nums">
                            进度 {t.done}/{t.total} · 成功命中 {t.ok_count} 部
                          </span>
                        </div>
                        {(t.state === 'running' || t.state === 'queued') ? (
                          <GlassCapsule
                            size="sm"
                            onClick={async () => {
                              await transport.request('/api/v1/subtitles/auto/task/cancel', {
                                method: 'POST',
                                body: JSON.stringify({ id: t.id }),
                              });
                              pushToast(`已取消任务 #${t.id}`, 'info');
                              await refetchTasks();
                            }}
                          >
                            <XCircle className="w-3.5 h-3.5" /> 取消任务
                          </GlassCapsule>
                        ) : null}
                      </div>
                      <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
                        <div
                          className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--ink)] transition-all"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      {t.note ? <div className="text-[11px] text-[var(--text-faint)]">{t.note}</div> : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="pt-3 border-t border-[var(--stroke)] space-y-2">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-white">待配字幕队列 ({queueItems.length})</span>
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  const r = await transport.request<{ removed?: number }>('/api/v1/subtitles/queue/clear-dead', { method: 'POST' });
                  pushToast(`已清理 ${r.removed ?? 0} 条失败/跳过项`, 'accent');
                  await refetchQueue();
                }}
              >
                清理失败/跳过项
              </GlassCapsule>
            </div>
            {queueItems.length === 0 ? (
              <div className="text-[var(--text-dim)]">队列清爽，暂无积压。</div>
            ) : (
              <div className="flex flex-wrap gap-2">
                {queueItems.slice(0, 30).map((q, i) => (
                  <span
                    key={`${String(q.canonical_key)}-${i}`}
                    className="px-2.5 py-1 rounded-full bg-white/[0.05] border border-[var(--stroke)] text-[11px] text-white/90"
                  >
                    {String(q.canonical_key)} · <span className="text-[var(--ink)]">{String(q.state || '')}</span>
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}

      {/* Tab 3: 已存字幕台账（全库检索与安全移除） */}
      {tab === 'owned' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <input
              value={ownedQ}
              onChange={(e) => setOwnedQ(e.target.value)}
              placeholder="按番号或字幕文件名筛选已托管字幕…"
              className="flex-1 min-w-[200px] max-w-md px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <span className="text-[var(--text-dim)] tabular-nums">
              全库已托管 {(ownedResp?.total ?? ownedItems.length).toLocaleString()} 份字幕
            </span>
          </div>
          <div className="space-y-1.5 max-h-[360px] overflow-y-auto pr-1">
            {ownedItems.map((o) => (
              <div
                key={`${o.canonical_key}-${o.filename}`}
                className="px-3 py-2 rounded-xl bg-black/30 border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2"
              >
                <div className="min-w-0 flex-1 flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-[var(--ink)]">{o.canonical_key}</span>
                  <span className="text-white/90 truncate">{o.display_name || o.filename}</span>
                  <span className="px-1.5 py-0.5 rounded bg-white/[0.07] text-[10px] text-[var(--text-dim)]">
                    {o.provider || o.source || '已托管'}
                  </span>
                  <span className="text-[10px] text-[var(--text-faint)]">{o.lang}</span>
                </div>
                <button
                  type="button"
                  title="安全删除这份托管字幕（不碰原盘）"
                  onClick={async () => {
                    if (!window.confirm(`确认删除 ${o.canonical_key} 的托管字幕 ${o.filename}？`)) return;
                    await transport.request(
                      `/api/v1/subtitles/owned?canonical_key=${encodeURIComponent(o.canonical_key)}&filename=${encodeURIComponent(o.filename)}`,
                      { method: 'DELETE' },
                    );
                    pushToast('已安全移除托管字幕', 'accent');
                    await Promise.all([refetchOwned(), refetchHealth()]);
                  }}
                  className="text-[var(--text-faint)] hover:text-rose-300 cursor-pointer p-1"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
            {ownedItems.length === 0 ? (
              <div className="py-5 text-center text-[var(--text-dim)]">未找到符合条件的托管字幕</div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Tab 4: 字幕源状态与 JavZimu 验证码 */}
      {tab === 'sources' ? (
        <div className="pt-3 border-t border-[var(--stroke)] space-y-3 text-xs">
          <div className="flex flex-wrap gap-2">
            {providers.map((p, idx) => (
              <div
                key={p.id || p.provider_id || idx}
                className="px-3 py-2 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center gap-2"
              >
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                <span className="text-white font-medium">{p.label || p.name || p.provider_id || p.id}</span>
              </div>
            ))}
          </div>

          <div className="p-3.5 rounded-xl bg-black/25 border border-[var(--stroke)] space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-white">JavZimu 在线字幕源验证状态</div>
                <div className="text-[11px] text-[var(--text-dim)] mt-0.5">
                  {jzStatus?.verified ? '当前已通过验证，可正常高速抓字' : '若遇到人机验证拦截，点右侧获取验证码图完成一次验证即可'}
                </div>
              </div>
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  try {
                    const r = await transport.request<{ captchaId?: string; image?: string; captcha?: string }>('/api/v1/subtitles/captcha');
                    setCaptchaId(r.captchaId || '');
                    setCaptchaImg(r.image || r.captcha || '');
                  } catch (e) {
                    pushToast(e instanceof Error ? e.message : '获取验证码失败', 'danger');
                  }
                }}
              >
                获取验证码
              </GlassCapsule>
            </div>
            {captchaImg ? (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <img src={captchaImg} alt="验证码" className="h-10 rounded-lg bg-white p-1" />
                <input
                  value={captchaCode}
                  onChange={(e) => setCaptchaCode(e.target.value)}
                  placeholder="输入图中字符"
                  className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-36"
                />
                <PrimaryCta
                  size="sm"
                  disabled={!captchaCode.trim()}
                  onClick={async () => {
                    try {
                      const res = await transport.request<{ ok?: boolean; remaining?: number }>('/api/v1/subtitles/captcha', {
                        method: 'POST',
                        body: JSON.stringify({ captchaId, answer: captchaCode.trim(), code: captchaCode.trim() }),
                      });
                      setCaptchaCode('');
                      setCaptchaImg('');
                      setCaptchaId('');
                      pushToast(res?.ok ? `验证通过（可用配额 ${res.remaining ?? 20} 次）` : '验证码校验未通过，请重试', res?.ok ? 'accent' : 'danger');
                      await Promise.all([refetchJz(), refetchProviders()]);
                    } catch (e) {
                      pushToast(e instanceof Error ? e.message : '验证码提交失败', 'danger');
                    }
                  }}
                >
                  提交验证
                </PrimaryCta>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* 单部在线搜字幕挑选弹窗 */}
      {searchModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
          onClick={() => setSearchModal(null)}
        >
          <div
            className="w-full max-w-2xl max-h-[82vh] rounded-3xl glass-bar edge-light flex flex-col overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-3.5 border-b border-[var(--stroke)] flex items-center justify-between shrink-0">
              <div className="text-sm font-bold text-white">在线挑选字幕 · {searchModal.number}</div>
              <GlassCapsule size="sm" onClick={() => setSearchModal(null)}>关闭</GlassCapsule>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-2.5 text-xs">
              {searchModal.errors.length > 0 ? (
                <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-400/30 space-y-1.5">
                  {searchModal.errors.some(err => !err.captcha) && <SiteRepairLink group="字幕"/>}
                  {searchModal.errors.map((err, ei) => (
                    <div key={`${err.provider}-${ei}`} className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-amber-200">
                      <span>
                        <strong className="uppercase">{err.provider}</strong>：{err.error}
                      </span>
                      {err.captcha ? (
                        <GlassCapsule
                          size="sm"
                          onClick={() => {
                            setSearchModal(null);
                            setTab('sources');
                          }}
                        >
                          去完成验证
                        </GlassCapsule>
                      ) : null}
                    </div>
                  ))}
                </div>
              ) : null}
              {searchModal.scoring ? (
                <div className="text-[11px] text-[var(--ink)]">正在核验前 {Math.min(searchModal.items.length, 14)} 条字幕正文，核验后将自动排序…</div>
              ) : null}
              {searchModal.loading ? (
                <div className="py-8 text-center text-[var(--text-dim)]">正在全网检索匹配字幕…</div>
              ) : searchModal.items.length === 0 ? (
                <div className="py-8 text-center text-[var(--text-dim)]">暂未搜到可用在线字幕，可去影片详情页手动上传本地 .srt / .ass 字幕。</div>
              ) : (
                searchModal.items.map((c, i) => (
                  <div
                    key={`${c.provider}-${c.ref}-${i}`}
                    className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-start justify-between gap-3"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="text-white font-medium truncate">{c.name}</div>
                      <div className="text-[11px] text-[var(--text-faint)] flex flex-wrap items-center gap-2">
                        <span>来源：{c.provider}</span>
                        <span>· 语言：{c.lang_tag || c.lang || '中文'}</span>
                        <span className="text-[var(--ink)] font-semibold tabular-nums">
                          {c.score} 分 <span className={`rounded-full px-1.5 py-0.5 font-normal text-[10px] ${c.score_kind === 'full' ? 'bg-emerald-400/10 text-emerald-300' : 'bg-white/5 text-[var(--text-dim)]'}`}>
                              {c.score_kind === 'full' ? '正文已验' : '仅标题初筛'}
                            </span>
                        </span>
                      </div>
                      {Array.isArray(c.reasons) && c.reasons.length > 0 ? (
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {c.reasons.map((rs, ri) => (
                            <span
                              key={ri}
                              className="px-1.5 py-0.5 rounded bg-white/[0.06] text-[10px] text-[var(--text-dim)]"
                            >
                              {rs}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                    <PrimaryCta
                      size="sm"
                      onClick={async () => {
                        await transport.request('/api/v1/subtitles/save', {
                          method: 'POST',
                          body: JSON.stringify({
                            canonical_key: searchModal.ck,
                            provider: c.provider,
                            ref: c.ref,
                            lang: c.lang_tag || c.lang || 'chs',
                            name: c.name,
                          }),
                        });
                        pushToast(`已保存字幕并挂载到 ${searchModal.number}`, 'accent');
                        setSearchModal(null);
                        await refetchHealth();
                      }}
                    >
                      保存使用
                    </PrimaryCta>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
};
