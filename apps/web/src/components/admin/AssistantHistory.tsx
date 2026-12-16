import { useState } from 'react';
import { ChevronDown, ChevronRight, History, RefreshCw, Undo2 } from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { useApp } from '@/state/appStore';

type HistoryKind = 'favorite' | 'later' | 'rating';
interface HistoryItem {
  id: number;
  title: string;
  canonical_key: string;
  kind: HistoryKind;
  before: number;
  after: number;
  created_at: string;
  can_undo: boolean;
  undone: boolean;
}

const KIND_LABEL: Record<HistoryKind, string> = { favorite: '收藏', later: '稍后看', rating: '评分' };
const normCode = (s: string) => s.replace(/[\s_-]+/g, '').toLowerCase();

function formatValue(kind: HistoryKind, value: number): string {
  if (kind === 'favorite') return value > 0 ? '已收藏' : '未收藏';
  if (kind === 'later') return value > 0 ? '已加入' : '未加入';
  return value > 0 ? `${value} 分` : '未评分';
}

function splitSubject(title: string, canonicalKey: string): [string, string] {
  const t = (title ?? '').trim();
  const k = (canonicalKey ?? '').trim();
  if (!t) return [k || '未命名影片', ''];
  if (!k || (k.length >= 2 && normCode(t).includes(normCode(k)))) return [t, ''];
  return [t, k];
}

function formatTime(raw: string): string {
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return raw;
  const opts: Intl.DateTimeFormatOptions = { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false };
  if (d.getFullYear() !== new Date().getFullYear()) opts.year = 'numeric';
  return d.toLocaleString('zh-CN', opts);
}

export function AssistantHistory() {
  const { captureSession, pushToast } = useApp();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<HistoryItem[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [undoingId, setUndoingId] = useState<number | null>(null);

  async function loadHistory() {
    const current = captureSession();
    setLoading(true);
    setError('');
    setConfirmId(null);
    try {
      const res = await transport.request<{ items?: HistoryItem[] }>('/api/v1/mcp/history');
      if (!current()) return;
      setItems(Array.isArray(res?.items) ? res.items.slice(0, 20) : []);
      setLoaded(true);
    } catch {
      if (!current()) return;
      setError('暂时无法读取助手改动记录，请检查连接后刷新重试。');
    } finally {
      if (current()) setLoading(false);
    }
  }

  function handleToggle() {
    if (open) { setOpen(false); setConfirmId(null); return; }
    setOpen(true);
    void loadHistory();
  }

  async function handleConfirmUndo(id: number) {
    if (undoingId !== null) return;
    const current = captureSession();
    setUndoingId(id);
    setError('');
    try {
      const res = await transport.request<{ ok?: boolean }>(`/api/v1/mcp/history/${id}/undo`, { method: 'POST', body: '{}' });
      if (!current()) return;
      setConfirmId(null);
      setUndoingId(null);
      if (res?.ok === true) {
        pushToast('已撤销该条助手改动');
        await loadHistory();
        return;
      }
      setError('未能完成撤销，当前状态可能已变化，请重新核对并刷新。');
      pushToast('未能完成撤销，请重新核对并刷新');
    } catch (error) {
      if (!current()) return;
      setConfirmId(null);
      setUndoingId(null);
      if (error instanceof TransportError && error.status === 409) {
        setItems(prev => prev.map(entry => entry.id === id ? { ...entry, can_undo: false } : entry));
        pushToast('原记录已变化，已保留你后来的选择。');
        await loadHistory();
      } else {
        setError('未收到撤销结果，请刷新后核对。');
        pushToast('未收到撤销结果，请刷新后核对。');
      }
    }
  }

  return (
    <section className="rounded-xl border border-[var(--stroke)] bg-[var(--card)] text-[var(--text-primary)]">
      <button type="button" onClick={handleToggle} aria-expanded={open} className="flex w-full flex-wrap items-center justify-between gap-2 px-4 py-3 text-left transition-colors hover:bg-[var(--soft)]">
        <span className="flex min-w-0 flex-wrap items-center gap-2 text-sm font-medium">
          <History className="h-4 w-4 shrink-0 text-[var(--gold)]" />
          <span className="break-words">助手最近改动</span>
          <span className="rounded border border-[var(--stroke)] bg-[var(--soft)] px-1.5 py-0.5 text-xs font-normal text-[var(--text-dim)]">仅当前账号</span>
        </span>
        <span className="flex shrink-0 items-center gap-1 text-xs text-[var(--text-dim)]">
          {open ? '收起' : '展开查看'}
          {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </span>
      </button>

      {open && (
        <div className="space-y-3 border-t border-[var(--stroke)] px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
            <p className="min-w-0 break-words">仅展示当前账号最近 20 条由助手改过的收藏、稍后看和评分，不支持撤回其他操作。</p>
            <button type="button" onClick={() => void loadHistory()} disabled={loading || undoingId !== null} className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />刷新
            </button>
          </div>
          {error && <div className="rounded-lg border border-[var(--danger)] bg-[var(--soft)] px-3 py-2 text-xs text-[var(--danger)]">{error}</div>}
          {loading && !loaded && <p className="py-4 text-center text-xs text-[var(--text-dim)]">正在读取最近改动…</p>}
          {loaded && !loading && items.length === 0 && !error && (
            <p className="py-4 text-center text-xs text-[var(--text-dim)]">当前账号最近没有由助手改过的收藏、稍后看或评分记录。</p>
          )}
          {items.length > 0 && (
            <ul className="space-y-2">
              {items.map((item) => {
                const [primary, code] = splitSubject(item.title, item.canonical_key);
                return (
                  <li key={item.id} className="space-y-2 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] p-3">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
                        <span className="break-words text-sm font-medium text-[var(--text-primary)]">{primary}</span>
                        {code && <span className="break-all font-mono text-xs text-[var(--text-dim)]">{code}</span>}
                      </div>
                      <span className="shrink-0 text-xs text-[var(--text-dim)]">{formatTime(item.created_at)}</span>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="rounded border border-[var(--stroke)] bg-[var(--card)] px-1.5 py-0.5 text-[var(--text-primary)]">{KIND_LABEL[item.kind] ?? '状态'}</span>
                        <span className="text-[var(--text-dim)]">{formatValue(item.kind, item.before)}</span>
                        <span className="text-[var(--text-dim)]">→</span>
                        <span className={item.undone ? 'text-[var(--text-dim)]' : 'font-medium text-[var(--gold)]'}>{formatValue(item.kind, item.after)}</span>
                      </div>
                      <div className="flex shrink-0 flex-wrap items-center gap-2">
                        {item.undone ? <span className="text-[var(--text-dim)]">已撤销</span> : !item.can_undo ? <span className="text-[var(--text-dim)]">当前不可撤销</span> : confirmId === item.id ? (
                          <>
                            <span className="text-[var(--danger)]">确认撤销？</span>
                            <button type="button" disabled={undoingId !== null} onClick={() => void handleConfirmUndo(item.id)} className="rounded-md border border-[var(--danger)] bg-[var(--card)] px-2 py-1 text-[var(--danger)] disabled:opacity-50">{undoingId === item.id ? '撤销中…' : '确认'}</button>
                            <button type="button" disabled={undoingId !== null} onClick={() => setConfirmId(null)} className="rounded-md border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-[var(--text-dim)] disabled:opacity-50">取消</button>
                          </>
                        ) : (
                          <button type="button" disabled={undoingId !== null} onClick={() => { setError(''); setConfirmId(item.id); }} className="inline-flex items-center gap-1 rounded-md border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-[var(--text-primary)] hover:border-[var(--gold)] hover:text-[var(--gold)] disabled:opacity-50">
                            <Undo2 className="h-3.5 w-3.5" />撤销
                          </button>
                        )}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
