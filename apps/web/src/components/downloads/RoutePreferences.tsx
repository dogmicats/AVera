import { useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronUp, Loader2 } from 'lucide-react';
import { chooseRoute } from '@/api/downloads';
import type { DownloadProtocol, DownloadProvider, Routing } from '@/api/downloads';

export interface RoutePreferencesProps {
  providers: DownloadProvider[];
  routes: Routing;
  onRefresh: () => void;
}

const PROTOCOLS: { key: DownloadProtocol; label: string }[] = [
  { key: 'magnet', label: '磁力' },
  { key: 'ed2k', label: 'ED2K' },
];
const isUnavailable = (p?: DownloadProvider) => !p || p.state.trim().toLowerCase() === 'unavailable';
const tint = (v: '--gold' | '--danger') => ({
  color: `var(${v})`,
  borderColor: `color-mix(in srgb, var(${v}) 40%, transparent)`,
  backgroundColor: `color-mix(in srgb, var(${v}) 12%, transparent)`,
});

export function RoutePreferences({ providers, routes, onRefresh }: RoutePreferencesProps) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Partial<Record<DownloadProtocol, string>>>({});
  const [saving, setSaving] = useState<DownloadProtocol | null>(null);
  const [feedback, setFeedback] = useState<{ tone: 'error' | 'ok'; text: string } | null>(null);
  const mountedRef = useRef(true);
  const lockRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);

  const savedRoutes: Record<DownloadProtocol, string> = {
    magnet: (routes.magnet ?? '').trim(),
    ed2k: (routes.ed2k ?? '').trim(),
  };
  const configured = PROTOCOLS.filter(({ key }) => Boolean(savedRoutes[key])).length;
  if (providers.length === 0 && configured === 0) return null;

  const hasUnavailable = PROTOCOLS.some(({ key }) => savedRoutes[key] && isUnavailable(providers.find((p) => p.id === savedRoutes[key])));
  const clearDraft = (protocol: DownloadProtocol) => setDraft((prev) => { const next = { ...prev }; delete next[protocol]; return next; });

  const handleConfirm = async (protocol: DownloadProtocol) => {
    const previous = savedRoutes[protocol];
    const next = draft[protocol] !== undefined ? draft[protocol] : previous;
    if (lockRef.current || next === previous) return;
    lockRef.current = true;
    setSaving(protocol);
    setFeedback(null);
    try {
      await chooseRoute(protocol, next, previous);
      if (!mountedRef.current) return;
      clearDraft(protocol);
      setFeedback({ tone: 'ok', text: '分流偏好已保存，仅影响下次订阅池确认。' });
      onRefresh();
    } catch {
      if (mountedRef.current) setFeedback({ tone: 'error', text: '未确认保存结果，请刷新核对。' });
    } finally {
      lockRef.current = false;
      if (mountedRef.current) setSaving(null);
    }
  };

  return (
    <section aria-label="我的分流偏好" className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] overflow-hidden">
      <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-[-2px]">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="text-sm font-semibold text-[var(--ink)]">我的分流偏好</span>
          <span className="rounded-full border px-2 py-0.5 text-xs" style={hasUnavailable ? tint('--gold') : { color: 'var(--text-dim)', borderColor: 'var(--stroke)', backgroundColor: 'var(--soft)' }}>
            {configured === 0 ? '每次选择' : hasUnavailable ? `已设 ${configured} 项（含停用）` : `已设 ${configured} 项`}
          </span>
        </div>
        <span className="inline-flex shrink-0 items-center gap-1 text-xs text-[var(--text-dim)]">
          <span>{open ? '收起' : '展开'}</span>
          {open ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </span>
      </button>
      {open && (
        <div className="border-t border-[var(--stroke)] p-4 space-y-3">
          <p className="text-xs text-[var(--text-dim)]">在订阅池选择新链接时优先使用以下服务。已排队的任务保持原样。</p>
          {feedback && <p role={feedback.tone === 'error' ? 'alert' : 'status'} className="rounded-lg border px-3 py-2 text-xs" style={tint(feedback.tone === 'error' ? '--danger' : '--gold')}>{feedback.text}</p>}
          <div className="space-y-2.5">
            {PROTOCOLS.map(({ key, label }) => {
              const saved = savedRoutes[key];
              const selected = draft[key] !== undefined ? draft[key] : saved;
              const matched = saved ? providers.find((p) => p.id === saved) : undefined;
              const savedOff = Boolean(saved) && isUnavailable(matched);
              const dirty = selected !== saved;
              return (
                <div key={key} className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 space-y-2">
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                    <label htmlFor={`route-pref-${key}`} className="text-xs font-medium text-[var(--ink)] sm:w-14 shrink-0">{label}</label>
                    <select id={`route-pref-${key}`} disabled={saving !== null} value={selected} onChange={(e) => { setDraft((prev) => ({ ...prev, [key]: e.target.value })); setFeedback(null); }} className="min-h-[36px] flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)]">
                      <option value="">每次选择</option>
                      {saved && !matched && <option value={saved}>原接收服务（已停用）</option>}
                      {providers.map((p) => <option key={p.id} value={p.id} disabled={isUnavailable(p) && p.id !== saved}>{p.name || p.id}{isUnavailable(p) ? '（已停用）' : ''}</option>)}
                    </select>
                    {dirty && (
                      <div className="flex items-center gap-1.5 shrink-0">
                        <button type="button" disabled={saving !== null} onClick={() => void handleConfirm(key)} className="inline-flex min-h-[34px] items-center gap-1 rounded-lg bg-[var(--gold)] px-3 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50">
                          {saving === key && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                          <span>{saving === key ? '保存中' : '确认保存'}</span>
                        </button>
                        <button type="button" disabled={saving !== null} onClick={() => clearDraft(key)} className="min-h-[34px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)] disabled:opacity-50">取消</button>
                      </div>
                    )}
                  </div>
                  {savedOff && !dirty && <p className="text-xs text-[var(--gold)]">原服务已停用。可等它恢复，或选「每次选择」清除偏好。</p>}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
