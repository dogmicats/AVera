import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowDownToLine } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { TransportError } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import {
  TRANSFERS_CHANGED, transferActivity, controlTransfer, transfersChanged,
  type TransferAction, type TransferRow, type TransferSnapshot,
} from '@/api/downloads';
import { TransferPanel } from './TransferPanel';

type Section = 'cloud' | 'local' | 'settings';

export function TransferEntry({ onShow }: { onShow: () => void }) {
  const { authUser, captureSession } = useApp();
  const navigate = useNavigate();
  const location = useLocation();
  const client = useQueryClient();
  const uid = Number(authUser?.id ?? authUser?.user_id);
  const anchor = useRef<HTMLButtonElement>(null);
  const [route, setRoute] = useState<string>();
  const open = route === location.key;
  const [visible, setVisible] = useState(!document.hidden);
  const [data, setData] = useState<TransferSnapshot | null>(null);
  const [badge, setBadge] = useState({ active: 0, failed: 0 });
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');
  const busyRef = useRef(false);
  const generation = useRef(0);

  const close = () => {
    generation.current += 1;
    setRoute(undefined);
    setData(null);
    setError('');
    setNotice('');
  };
  useLayoutEffect(() => {
    if (route !== undefined && route !== location.key) close();
  }, [route, location.key]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden) {
        close();
        setBadge({ active: 0, failed: 0 });
      }
      setVisible(!document.hidden);
    };
    const onChange = () => setRefresh(n => n + 1);
    // Coalesce invalidations of the item and manager after a single local save.
    let queued = false;
    const unsubscribe = client.getQueryCache().subscribe(event => {
      if (event.type !== 'updated' || event.action.type !== 'invalidate' ||
          event.query.queryKey[0] !== 'local-copies' || queued || busyRef.current || document.hidden) return;
      queued = true;
      queueMicrotask(() => { queued = false; onChange(); });
    });
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener(TRANSFERS_CHANGED, onChange);
    return () => {
      generation.current += 1;
      unsubscribe();
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener(TRANSFERS_CHANGED, onChange);
    };
  }, [client]);

  // No item payload for a closed tray, no requests in background. Don't retain
  // a list in query caches after dismissing the tray or leaving the account.
  useEffect(() => {
    if (!visible || !uid || busy) return;
    const current = captureSession();
    let stopped = false;
    let timer: number | undefined;
    const load = async () => {
      if (stopped || !current() || document.hidden || busyRef.current) return;
      const turn = ++generation.current;
      const valid = () => !stopped && turn === generation.current && current() && !document.hidden;
      if (open) setLoading(true);
      let wait = 60000;
      try {
        const next = await transferActivity(open);
        if (!valid()) return;
        if (next.user_id !== uid || !Array.isArray(next.items)) {
          setBadge({ active: 0, failed: 0 });
          setData(null);
          setError('账号已变化，请重新登录后查看。');
          return;
        }
        const failedCount = typeof next.failed_count === 'number' ? Math.max(0, next.failed_count) : 0;
        setBadge({ active: next.active, failed: failedCount });
        if (open) {
          setData(next);
          setError('');
        }
        wait = open ? next.active ? 3500 : 15000 : next.active ? 15000 : 60000;
      } catch (err) {
        if (!valid()) return;
        const code = err instanceof TransportError ? err.status : 0;
        if (code === 401 || code === 403 || code === 404) {
          setBadge({ active: 0, failed: 0 });
          setData(null);
          if (open) setError(code === 404 ? '当前服务不支持快捷查看，请打开完整列表。' : '请重新登录后查看自己的任务。');
          return;
        }
        if (open) setError('暂时无法更新，点刷新重新查看。');
        wait = open ? 15000 : 60000;
      } finally {
        if (open && valid()) setLoading(false);
      }
      if (valid()) timer = window.setTimeout(load, wait);
    };
    void load();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [open, visible, refresh, uid, captureSession, busy]);

  const change = async (row: TransferRow, action: TransferAction) => {
    if (!open || !visible || document.hidden || busyRef.current || data?.user_id !== uid ||
        !data.items.includes(row) || !row.actions.includes(action) || error) return;
    const current = captureSession();
    const turn = ++generation.current;
    busyRef.current = true;
    setLoading(false);
    setBusy(row.kind + ':' + row.id);
    setNotice('');
    try {
      const msg = await controlTransfer(row, action);
      if (current() && turn === generation.current) setNotice(msg);
    } catch (err) {
      if (current() && turn === generation.current) {
        setNotice(err instanceof TransportError && err.status === 409
          ? '任务状态已经变化，正在核对原记录。'
          : '未能确认结果，请查看原任务。不会自动重发。');
      }
    } finally {
      if (current()) {
        setBusy('');
        if (row.kind === 'local') void client.invalidateQueries({ queryKey: ['local-copies'] });
        transfersChanged();
      }
      busyRef.current = false;
    }
  };
  const show = (section: Section) => {
    const path = section === 'local' ? '/downloads?tab=local'
      : section === 'settings' ? '/downloads?settings=1' : '/downloads';
    close();
    const samePage = path === location.pathname + location.search;
    if (!samePage || section === 'settings') navigate(path, { replace: location.pathname === '/downloads' });
    else transfersChanged();
  };

  const count = badge.failed;
  return <>
    <button type="button" ref={anchor} title={count > 0 ? `${count} 笔下载失败待处理` : '下载中心'} aria-label="下载中心" aria-haspopup="dialog"
      aria-expanded={open} data-testid="transfers-toggle"
      onClick={() => {
        if (open) { close(); return; }
        onShow();
        setLoading(true);
        setRoute(location.key);
      }}
      className="w-9 h-9 shrink-0 relative inline-flex items-center justify-center rounded-full glass-capsule text-[var(--text-primary)] hover:text-[var(--ink)] focus-visible:outline-2 focus-visible:outline-[var(--gold)] cursor-pointer">
      <ArrowDownToLine className="size-[17px]" />
      {count > 0 && <span className="absolute -top-1 -right-1 rounded-full min-w-4 px-1 text-[10px] leading-4 tabular-nums font-semibold bg-[var(--danger)] text-white">
        {count > 99 ? '99+' : count}
      </span>}
    </button>
    {open && visible && anchor.current && <TransferPanel anchor={anchor.current} data={data} loading={loading}
      error={error} busy={busy} notice={notice} onRefresh={() => setRefresh(n => n + 1)}
      onClose={close} onOpen={show} onAction={change} />}
  </>;
}
