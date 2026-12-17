/// <reference types="vite/client" />
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Layers } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { fetchPlugins, runPluginAction } from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { GlassCapsule } from '@/components/ui/GlassKit';
import { HostedPage } from './HostedPage';

type Body = Record<string, unknown>;
type Mode = 'shadow' | 'live' | 'selection';
export type ReviewRegistration = {
  pluginId: string;
  version: string;
  label: string;
  /** No direct dispatch from selection actions. A separate authorized service may read opt-ins. */
  selectionOnly?: true;
  forwardWanted?: true;
  expectedSize?: number;
  page: React.ComponentType<{
    run: (action: string, payload: Body) => Promise<Body>;
    onClose: () => void;
    onOpenDownloads?: () => void;
  }>;
};

// Only modules compiled into this client are trusted. Manifests cannot supply
// code, URLs, module paths, HTML or routing callbacks.
const linked = Object.values(import.meta.glob<{ default: ReviewRegistration }>(
  './trusted/*.review.tsx', { eager: true },
)).map(entry => entry.default);
const operations = ['overview', 'browse', 'check', 'decide', 'manage'];
const writable = new Set(['decide', 'manage']);

function matches(result: Body, item: ReviewRegistration, userId: number): result is Body & { mode: Mode } {
  if (result.ready !== true || result.owner !== userId || result.version !== item.version) return false;
  if (item.selectionOnly) {
    return result.mode === 'selection' && result.dispatch === false &&
      (item.forwardWanted ? result.forward_wanted === true : (result.forward_wanted === undefined || result.forward_wanted === false)) &&
      (item.expectedSize === undefined || item.expectedSize === result.total);
  }
  return result.mode === 'shadow' || result.mode === 'live';
}

function ReviewEntry({ item, uid }: { item: ReviewRegistration; uid: number }) {
  const navigate = useNavigate();
  const { capabilities, captureSession, pushToast } = useApp();
  const session = useMemo(() => captureSession(), [captureSession]);
  const [mode, setMode] = useState<Mode | null>(null);
  const [open, setOpen] = useState(false);
  const active = useRef(false);
  const dirty = useRef(false);
  const client = useQueryClient();
  const close = useCallback(() => {
    setOpen(false);
    if (!dirty.current || !session()) return;
    dirty.current = false;
    void client.invalidateQueries({ queryKey: ['v1-pool-items'] });
    void client.invalidateQueries({ queryKey: ['v1-pool-tombstones'] });
    void client.invalidateQueries({ queryKey: ['v1-pool-channels'] });
  }, [client, session]);

  const request = useCallback(async (action: string, payload: Body) => {
    if (!active.current || !session() || !operations.includes(action)) throw new Error('请重新打开页面');
    const reply = await runPluginAction(item.pluginId, action, payload, {
      expected_version: item.version, expected_user_id: uid,
    });
    if (!active.current || !session() || reply.ok !== true ||
        !reply.result || typeof reply.result !== 'object' || Array.isArray(reply.result)) {
      throw new Error('未能确认操作结果，请刷新列表核对');
    }
    return reply.result as Body;
  }, [item, uid, session]);

  useEffect(() => {
    active.current = true;
    let latest = 0;
    const check = async () => {
      const seq = ++latest;
      let next: Mode | null = null;
      try {
        const { items } = await fetchPlugins();
        if (seq !== latest || !session()) return;
        const plugin = items.find(p => p.id === item.pluginId);
        if (plugin?.enabled === true && plugin.status === 'loaded' && plugin.version === item.version &&
            operations.every(id => plugin.actions?.some(a => a.id === id && a.requires_admin === true))) {
          const status = await request('overview', {});
          if (matches(status, item, uid)) next = status.mode;
        }
      } catch { /* An optional page must not interrupt the subscription pool. */ }
      if (seq !== latest || !session()) return;
      if (!next) close();
      setMode(next);
    };
    const visible = () => { if (!document.hidden) void check(); };
    void check();
    document.addEventListener('visibilitychange', visible);
    return () => { active.current = false; latest++; document.removeEventListener('visibilitychange', visible); };
  }, [item, uid, session, request, capabilities?.plugins, close]);

  const run = useCallback(async (action: string, payload: Body) => {
    if (writable.has(action)) {
      if (item.selectionOnly ? mode !== 'selection' : mode !== 'live') {
        throw new Error('当前只能查看，原任务仍负责处理');
      }
      dirty.current = !item.selectionOnly || item.forwardWanted === true;
    }
    try {
      const result = await request(action, payload);
      if ((action === 'browse' || action === 'overview') &&
          (!matches(result, item, uid) || result.mode !== mode)) {
        close();
        setMode(null);
        pushToast('队列状态有变化，请重新进入订阅池', 'info');
        throw new Error('请重新进入订阅池');
      }
      return result;
    } catch {
      throw new Error(writable.has(action) ? '未能确认结果，请先刷新队列核对' : '当前无法读取，请刷新页面再试');
    }
  }, [mode, request, uid, item, close, pushToast]);
  if (!mode || !session()) return null;
  const Page = item.page;
  return <>
    <GlassCapsule size="sm" onClick={() => setOpen(true)} aria-haspopup="dialog">
      <Layers className="size-3.5" /> {item.label}{mode === 'shadow' ? ' · 只读' : ''}
    </GlassCapsule>
    {open && <HostedPage label={item.label} onClose={close}>
      <Page run={run} onClose={close} onOpenDownloads={item.selectionOnly && !item.forwardWanted ? undefined : () => {
        if (active.current && session()) { close(); navigate('/downloads'); }
      }} />
    </HostedPage>}
  </>;
}

export function SubscriptionReviewEntries({ sessionKey }: { sessionKey: string }) {
  const { authUser, bossMode, transportCfg } = useApp();
  const uid = authUser?.id ?? authUser?.user_id;
  if (!uid || authUser?.role !== 'admin' || bossMode || !linked.length ||
      typeof HTMLDialogElement === 'undefined' || !HTMLDialogElement.prototype.showModal) return null;
  return <>{linked.map(item => (
    <ReviewEntry key={JSON.stringify([sessionKey, transportCfg.serverBase, uid, item.pluginId])}
      item={item} uid={uid} />
  ))}</>;
}
