import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { FolderOpen, RotateCcw } from 'lucide-react';
import {
  previewDownloads,
  saveLink,
  selectDownload,
  transfersChanged,
  type Destination,
  type DownloadChoices,
  type SelectionPreview,
} from '@/api/downloads';
import { type PoolItem, type ReceivingTool, batchDecidePoolItems } from '@/api/averaV1';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { TaskFolderPicker } from './downloads/TaskFolderPicker';
import { TransferIntent } from './downloads/TransferIntent';
import { getAccountSessionKey, useApp } from '@/state/appStore';

type Candidate = NonNullable<PoolItem['links']>[number];

function serviceStateBadge(state?: string): { label: string; danger: boolean } | null {
  switch ((state || '').trim().toLowerCase()) {
    case 'waiting_quota':
      return { label: '等待额度', danger: false };
    case 'waiting_space':
      return { label: '等待空间', danger: false };
    case 'waiting_login':
      return { label: '等待连接', danger: false };
    case 'waiting_destination':
      return { label: '未选文件夹', danger: false };
    case 'unavailable':
      return { label: '服务暂不可用', danger: true };
    default:
      return null;
  }
}

export function describeResource(link: Candidate) {
  const ed = /^ed2k:/i.test(link.uri);
  try {
    const name = link.label || (ed ? decodeURIComponent(link.uri.split('|')[2]) : new URL(link.uri).searchParams.get('dn'));
    if (name && !/(?:https?|ed2k|magnet):/i.test(name)) return name.slice(0, 180);
  } catch { /* A missing filename does not invalidate a usable link. */ }
  return ed ? 'ED2K' : '磁力链接';
}

export function PoolHandoff({ item, links, tools, choices, busy, loading, failed, retry, onChange, refresh, triggerLabel }: {
  choices?: DownloadChoices; loading: boolean; failed: boolean; retry: () => void;
  item: PoolItem; links: Candidate[]; tools: ReceivingTool[]; busy: boolean;
  onChange: (sending: boolean) => void; refresh: () => Promise<unknown>; triggerLabel?: string;
}) {
  const { authUser, transportCfg, pushToast, captureSession, bossMode } = useApp();
  const navigate = useNavigate();
  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    return `${accountKey}|${transportCfg.serverBase}`;
  }, [authUser, transportCfg]);
  const [open, setOpen] = useState(false);
  const [more, setMore] = useState(false);
  const [external, setExternal] = useState('');
  const [spec, setSpec] = useState('');
  const [link, setLink] = useState('');
  const [folderKey, setFolderKey] = useState('');
  const [onceFolder, setOnceFolder] = useState<Destination | null>(null);
  const [folderPickerOpen, setFolderPickerOpen] = useState(false);
  const [preview, setPreview] = useState<SelectionPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState('');
  const [previewNonce, setPreviewNonce] = useState(0);
  const [savingShelf, setSavingShelf] = useState(false);
  const [manualCopy, setManualCopy] = useState<string | null>(null);
  const sending = useRef(false);
  const previewSeq = useRef(0);
  const prevSessionRef = useRef(sessionKey);
  const form = useRef<HTMLDivElement>(null);
  const reviewed = useRef('');
  const [changed, setChanged] = useState(false);

  useLayoutEffect(() => {
    // Keep confirmation clear of the sticky search and bottom navigation.
    if (!open || !form.current) return;
    const pane = form.current;
    const { top, bottom } = pane.getBoundingClientRect();
    if (top < 76 || bottom > window.innerHeight - 94) {
      pane.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }, [open, more, external, link, choices, loading, changed, preview, manualCopy, onceFolder]);

  useEffect(() => {
    if (prevSessionRef.current !== sessionKey) {
      prevSessionRef.current = sessionKey;
      previewSeq.current += 1;
      setFolderPickerOpen(false);
      setOnceFolder(null);
      setFolderKey('');
      setPreview(null);
      setManualCopy(null);
      setOpen(false);
    }
  }, [sessionKey]);

  useEffect(() => {
    if (bossMode) {
      previewSeq.current += 1;
      setFolderPickerOpen(false);
      setOnceFolder(null);
      setFolderKey('');
      setPreview(null);
      setManualCopy(null);
      setOpen(false);
    }
  }, [bossMode]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden) {
        previewSeq.current += 1;
        setFolderPickerOpen(false);
        setPreviewLoading(false);
        setManualCopy(null);
      }
    };
    const onPageHide = () => {
      previewSeq.current += 1;
      setFolderPickerOpen(false);
      setPreviewLoading(false);
      setManualCopy(null);
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', onPageHide);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', onPageHide);
    };
  }, []);

  const destinations = tools.map(tool => ({ ...tool, spec: `${tool.plugin_id}:${tool.id}` }));
  const protocol = (uri: string) => /^ed2k:/i.test(uri) ? 'ed2k' : 'magnet';
  const preferred = (uri: string) => uri && !choices?.restricted ? choices?.routes[protocol(uri)] : undefined;
  const soleServiceId = !choices?.restricted && choices?.services.length === 1 ? choices.services[0].id : '';
  const defaultSpecFor = (uri: string) => {
    if (preferred(uri)) return 'preferred';
    if (uri && soleServiceId) return 'service/' + soleServiceId;
    return '';
  };
  const resetPreview = () => {
    previewSeq.current += 1;
    setFolderKey('');
    setOnceFolder(null);
    setFolderPickerOpen(false);
    setPreview(null);
    setPreviewLoading(false);
    setPreviewError('');
  };
  const choose = (uri: string) => {
    setChanged(false);
    setLink(uri);
    setMore(false);
    setExternal('');
    setManualCopy(null);
    resetPreview();
    setSpec(defaultSpecFor(uri));
  };
  const route = preferred(link);
  const assigned = choices?.services.find(s => s.id === route);
  const rule = link && choices?.restricted ? choices.selection?.routes[protocol(link)] : undefined;
  const destination = more ? destinations.find(d => d.spec === external) : undefined;
  const service = external ? undefined : choices?.restricted ? (rule?.available ? rule.provider : undefined)
    : spec === 'preferred' ? route : choices?.services.find(s => 'service/' + s.id === spec)?.id;
  const activeServiceName =
    choices?.services.find(s => s.id === service)?.name ||
    (choices?.restricted && rule && rule.provider === service ? rule.name : '') ||
    '';
  const n = links.findIndex(v => v.uri === link);
  const policy = choices && !failed ? JSON.stringify([choices.restricted, choices.dispatch_enabled,
    choices.selection, choices.routes, choices.services]) : '';
  useLayoutEffect(() => {
    if (!open) {
      reviewed.current = '';
      return;
    }
    if (!policy || loading) return;
    if (reviewed.current && reviewed.current !== policy) {
      // Real changes require attention. The initial reply is not a change:
      // remounting on it used to close the form under a fast user's finger.
      setChanged(true);
      setSpec('');
      setMore(false);
      setExternal('');
      resetPreview();
    } else if (!reviewed.current && !external && !spec) {
      if (route) {
        setSpec('preferred');
      } else if (link && soleServiceId) {
        setSpec('service/' + soleServiceId);
      }
    }
    reviewed.current = policy;
  }, [open, policy, loading, external, spec, route, link, soleServiceId]);

  const needsPreview = Boolean(choices?.intent_preview && !external && service);
  const selectionRevision = rule ? choices?.selection?.revision : undefined;
  const usePreferredRoute = spec === 'preferred';

  useEffect(() => {
    if (!open || !needsPreview || !service || n < 0 || changed || loading || failed || bossMode) {
      previewSeq.current += 1;
      setPreview(null);
      setPreviewLoading(false);
      setPreviewError('');
      return;
    }
    const current = captureSession();
    const seq = ++previewSeq.current;
    setPreviewLoading(true);
    setPreviewError('');
    setPreview(null);
    void (async () => {
      try {
        const res = await previewDownloads([{
          item_id: item.id,
          selected_uri: link,
          provider: service,
          use_route: usePreferredRoute,
          selection_revision: selectionRevision,
          ...(onceFolder
            ? { once_folder_id: onceFolder.id }
            : folderKey
              ? { folder_key: folderKey }
              : {}),
        }]);
        if (!current() || seq !== previewSeq.current || document.hidden) return;
        const first = Array.isArray(res.items) ? res.items[0] : undefined;
        if (!first) {
          setPreviewError('未能生成去向预览，请稍后重试。');
        } else {
          setPreview(first);
        }
      } catch {
        if (!current() || seq !== previewSeq.current) return;
        setPreviewError('生成去向预览失败，请检查服务状态后重试。');
      } finally {
        if (current() && seq === previewSeq.current) setPreviewLoading(false);
      }
    })();
  }, [
    open, needsPreview, service, n, link, item.id, usePreferredRoute,
    selectionRevision, folderKey, onceFolder, changed, loading, failed, bossMode,
    previewNonce, captureSession,
  ]);

  const previewReady = !needsPreview || Boolean(
    preview && !previewLoading && !previewError && preview.can_confirm && !folderPickerOpen,
  );
  const available = !changed && n >= 0 && Boolean(destination || (service && !loading && !failed && previewReady));
  const disabled = busy || savingShelf || !available;
  const queueOnly = !choices?.dispatch_enabled && !rule;
  const linkShelfEnabled = Boolean(choices?.link_shelf);
  const hasUsableDownload = Boolean(
    destination ||
    (choices && !failed && (choices.restricted ? rule?.available : choices.services.length > 0 || route)),
  );
  if (!links.length || item.state === 'fulfilled' || item.state === 'deferred' ||
      item.delivery && item.delivery.state !== 'failed') return null;

  const handleSaveToShelf = async () => {
    if (sending.current || busy || savingShelf || n < 0 || !link || !linkShelfEnabled) return;
    const current = captureSession();
    sending.current = true;
    setSavingShelf(true);
    onChange(true);
    try {
      const res = await saveLink({ item_id: item.id, selected_uri: link, origin: 'discovery' });
      if (!current()) return;
      transfersChanged();
      const action = {
        label: '查看已存链接',
        run: () => { if (current()) navigate('/downloads?tab=links'); },
      };
      pushToast(
        res.created ? '链接已保存，尚未下载。' : '该链接已在下载中心保存。',
        res.created ? 'accent' : 'info',
        action,
      );
      setOpen(false);
    } catch {
      if (current()) pushToast('保存链接失败，请稍后重试。', 'danger');
    } finally {
      sending.current = false;
      setSavingShelf(false);
      onChange(false);
    }
  };

  const handleCopyNow = async () => {
    if (n < 0 || !link) return;
    setManualCopy(null);
    try {
      await navigator.clipboard.writeText(link);
      pushToast('已复制链接', 'accent');
    } catch {
      setManualCopy(link);
      pushToast('浏览器阻止自动复制，请在下方手动复制', 'info');
    }
  };

  const send = async () => {
    if (sending.current || disabled) return;
    const current = captureSession();
    sending.current = true; onChange(true);
    try {
      if (service) {
        const { task, created } = await selectDownload(
          item.id,
          link,
          service,
          usePreferredRoute,
          selectionRevision,
          needsPreview ? preview?.revision : undefined,
          needsPreview && !onceFolder ? (folderKey || preview?.folder_key || '') : undefined,
          needsPreview && onceFolder ? onceFolder.id : undefined,
        );
        if (!current()) return;
        transfersChanged();
        const setup = task.state === 'waiting_login' || task.state === 'waiting_destination';
        const action = { label: setup ? '去连接' : '查看任务', run: () => {
          if (current()) navigate(setup ? '/downloads?settings=1' : task.state === 'needs_review' ? '/downloads?tab=review' : '/downloads');
        }};
        if (!created) pushToast('下载中心已有记录，保留原选择和排位。', 'info', action);
        else if (task.state === 'needs_review') pushToast('已留待核实，不会重发。', 'info', action);
        else pushToast(queueOnly ? '已加入下载中心，当前只排队。' : setup ? '已排队，等你连接账号和选好目录。' :
          '已加入下载中心，一分钟内可撤回。', 'accent', action);
        return;
      }
      if (!destination) return;
      const result = await batchDecidePoolItems({ item_ids: [item.id], decision: 'want', trigger_action: destination.spec, selected_uri: link });
      if (!current()) return;
      if (result.failed) pushToast('条目或链接已变化，请刷新后重新选择。', 'danger');
      else if (result.delivery_failed) pushToast('对方没有接收，想看已保留。可复制或重新交付。', 'danger');
      else if (result.delivery_unknown) pushToast('未收到明确回执，请到工具核对，避免重复添加。', 'info');
      else pushToast('工具已接收，等片库发现文件后再标记入库。', 'accent');
    } catch {
      if (current()) {
        if (service) retry();
        pushToast(service ? '未确认加入结果，请先在下载中心核对原任务。' : '未确认交付结果。请先到工具核对，系统不会自动重发。', 'danger');
      }
    } finally {
      setOpen(false);
      resetPreview();
      try { if (current()) await refresh(); } finally { sending.current = false; onChange(false); }
    }
  };
  return <>
    <button type="button" aria-expanded={open} disabled={busy} className="text-xs text-[var(--ink)] cursor-pointer py-1.5"
      onClick={() => {
        setOpen(!open);
        choose(links.length === 1 ? links[0].uri : '');
      }}>{open ? '收起下载方式' : (triggerLabel || '下载')}</button>
    {open && <div ref={form} className="scroll-mt-24 scroll-mb-28 space-y-2 text-xs rounded-xl bg-[var(--bg-root)]/50 p-2.5" data-download-form="">
      {changed && <div role="alert" className="text-[var(--gold)]">
        下载设置已变化，请核对新的服务和目录。
        <button type="button" className="underline ml-2" onClick={() => choose(n >= 0 ? link : '')}>重新选择</button>
      </div>}
      {(links.length > 1 || n < 0) && <label className="block">选择一条链接
        <select className="mt-1 block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2" aria-label="选择一条链接"
          value={n} onChange={e => choose(links[Number(e.target.value)]?.uri ?? '')} disabled={busy || savingShelf}>
          <option value={-1}>请选择要交付的文件</option>
          {links.map((v, i) => <option key={i} value={i}>{i + 1}. {describeResource(v)} {v.size_text}</option>)}
        </select>
      </label>}
      {n >= 0 && <p className="break-all text-[var(--text-dim)]">{describeResource(links[n])}</p>}
      {external ? null : failed ? (
        <button type="button" onClick={retry} className="text-[var(--ink)]">暂时无法获取下载服务，点此重试</button>
      ) : !choices ? <p role="status">正在查看可用服务…</p> : choices.restricted ? (
        n >= 0 && (rule ? needsPreview ? null : <p className="text-[var(--text-primary)] break-words">
          {rule.name} · {rule.label}{rule.folder && ` → ${rule.folder}`}{!rule.available && ' · 暂不可用，请检查原服务。'}
        </p> : <p>此链接暂未开放手动下载，{linkShelfEnabled ? '可先保存链接或复制。' : '可先加入想看或复制链接。'}</p>)
      ) : (choices.services.length || route) ? (
        <select className="block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2" aria-label="下载服务"
          value={spec} onChange={e => { setChanged(false); setSpec(e.target.value); setExternal(''); resetPreview(); }} disabled={busy || savingShelf || n < 0}>
          <option value="">请选择下载服务</option>
          {route && <option value="preferred">我的偏好 · {assigned?.name || route + '（等服务恢复）'}</option>}
          {choices.services.filter(s => s.id !== route).map(s =>
            <option key={s.id} value={'service/' + s.id}>{s.name}</option>)}
        </select>
      ) : <p>{linkShelfEnabled ? '未接入下载服务，可先保存链接到下载中心或直接复制。' : '未接入下载服务，可先加入想看或复制链接。'}</p>}

      {/* Intent preview & temporary destination override */}
      {needsPreview && n >= 0 && !changed && (
        <div className="rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-2.5 space-y-2">
          {previewLoading ? (
            <p role="status" className="text-[var(--text-dim)]">正在核对去向与目录…</p>
          ) : previewError ? (
            <div role="alert" className="flex items-center justify-between gap-2 text-[var(--danger)]">
              <span>{previewError}</span>
              <button type="button" className="underline shrink-0" onClick={() => setPreviewNonce(v => v + 1)}>重试</button>
            </div>
          ) : preview ? (
            <>
              {(() => {
                const badge = serviceStateBadge(preview.service_state);
                if (!badge && !onceFolder) return null;
                return (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {badge && (
                      <span
                        className="rounded-full border px-2 py-0.5 text-[11px] font-medium"
                        style={
                          badge.danger
                            ? {
                                color: 'var(--danger)',
                                borderColor: 'color-mix(in srgb, var(--danger) 42%, transparent)',
                                backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                              }
                            : {
                                color: 'var(--gold)',
                                borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                                backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                              }
                        }
                      >
                        {badge.label}
                      </span>
                    )}
                    {onceFolder && (
                      <span className="rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]">
                        仅本次指定
                      </span>
                    )}
                  </div>
                );
              })()}
              <TransferIntent value={preview} />
              {preview.note && <p className="text-[11px] text-[var(--gold)] break-words">{preview.note}</p>}

              {(preview.destinations.length > 0 || preview.can_choose_folder) && (
                <div className="space-y-1.5 pt-0.5">
                  {preview.destinations.length > 0 && (
                    <label className="block text-[11px] text-[var(--text-dim)]">
                      本次保存目录
                      <select
                        aria-label="本次保存目录"
                        disabled={busy || savingShelf || previewLoading}
                        value={onceFolder ? '' : (folderKey || preview.folder_key || '')}
                        onChange={(e) => {
                          setOnceFolder(null);
                          setFolderKey(e.target.value);
                        }}
                        className="mt-1 block w-full min-w-0 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] p-1.5 text-xs text-[var(--text-primary)]"
                      >
                        {(onceFolder || !(folderKey || preview.folder_key)) && (
                          <option value="">
                            {onceFolder ? '已指定本次位置' : '请选择保存位置'}
                          </option>
                        )}
                        {preview.destinations.map((d) => (
                          <option key={d.key} value={d.key}>
                            {d.label || d.key}{d.name ? `（${d.name}）` : '（未选文件夹）'}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}

                  <div className="flex flex-wrap items-center gap-2">
                    {preview.can_choose_folder && service && (
                      <button
                        type="button"
                        disabled={busy || savingShelf || previewLoading}
                        onClick={() => setFolderPickerOpen(true)}
                        className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium text-[var(--gold)] disabled:opacity-45"
                        style={{
                          borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                          backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                        }}
                      >
                        <FolderOpen className="h-3.5 w-3.5" />
                        <span>{onceFolder ? '换文件夹' : '只为这次选文件夹'}</span>
                      </button>
                    )}

                    {(onceFolder || folderKey) && (
                      <button
                        type="button"
                        disabled={busy || savingShelf || previewLoading}
                        onClick={() => {
                          setOnceFolder(null);
                          setFolderKey('');
                        }}
                        className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-[11px] text-[var(--text-dim)] hover:text-[var(--text-primary)] disabled:opacity-45"
                      >
                        <RotateCcw className="h-3 w-3" />
                        <span>恢复默认</span>
                      </button>
                    )}
                  </div>
                </div>
              )}
            </>
          ) : null}
        </div>
      )}

      {!external && service && <p className="text-[var(--text-dim)] leading-relaxed">
        {item.state === 'wanted' ? '' : '仅点「想看」不会下载。确认下载也会加入想看。'}
        {!preview?.note && (queueOnly ? '当前仅排队。' : '一分钟内可撤回。')}
        {!preview?.note && !queueOnly ? '未连接或未选目录会原地等待。' : ''}
      </p>}

      {manualCopy !== null && (
        <div className="space-y-1 rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-2">
          <div className="flex items-center justify-between text-[11px] text-[var(--text-dim)]">
            <span>手动全选复制（关闭后清除）</span>
            <button type="button" className="underline" onClick={() => setManualCopy(null)}>关闭</button>
          </div>
          <textarea
            readOnly
            rows={2}
            value={manualCopy}
            onFocus={e => e.currentTarget.select()}
            className="w-full rounded-lg border border-[var(--stroke)] bg-[var(--soft)] p-1.5 font-mono text-[11px] text-[var(--text-primary)]"
          />
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <Link className="py-1 text-[var(--ink)] underline" to="/downloads">下载中心</Link>
          {linkShelfEnabled && (
            <Link className="py-1 text-[var(--gold)] underline" to="/downloads?tab=links">已存链接</Link>
          )}
        </div>
        {(destinations.length > 0 || more) && <button type="button" disabled={busy || savingShelf} aria-expanded={more}
          className="py-1 text-[var(--text-dim)]" onClick={() => { setMore(!more); setExternal(''); }}>
          {more ? '收起更多方式' : '更多方式'}
        </button>}
      </div>
      {more && !destinations.length && <p>之前的接收工具暂不可用。请收起更多方式后重新选择。</p>}
      {more && destinations.length > 0 && <div className="space-y-1.5 border-t border-[var(--stroke)] pt-2">
        <label>改用外部接收工具
          <select className="mt-1 block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2"
            value={destination?.spec ?? ''} disabled={busy || savingShelf || n < 0} onChange={e => { setChanged(false); setExternal(e.target.value); }}>
            <option value="">不使用外部工具</option>
            {destinations.map(d => <option key={d.spec} value={d.spec}>{d.label}</option>)}
          </select>
        </label>
        {destination && <p>确认后将本条链接和作品编号直接发给所选工具，无法在下载中心撤回。</p>}
      </div>}
      <div className="flex gap-1.5 flex-wrap">
        {linkShelfEnabled && !hasUsableDownload ? (
          <>
            <PrimaryCta size="sm" disabled={busy || savingShelf || n < 0} onClick={() => void handleSaveToShelf()}>
              {savingShelf ? '正在保存…' : '保存链接到下载中心'}
            </PrimaryCta>
            {n >= 0 && (
              <GlassCapsule size="sm" disabled={busy || savingShelf} onClick={() => void handleCopyNow()}>
                复制链接
              </GlassCapsule>
            )}
          </>
        ) : (
          <>
            {(service || destination || (!choices?.restricted && !!choices?.services.length)) &&
              <PrimaryCta size="sm" disabled={disabled} onClick={() => void send()}>
                {sending.current && !savingShelf ? '正在确认…' : destination ? '确认交给工具' : queueOnly ? '加入下载中心（仅排队）' : !preview?.folder && preview ? '先排队' : '确认下载'}
              </PrimaryCta>}
            {linkShelfEnabled && n >= 0 && (
              <GlassCapsule size="sm" disabled={busy || savingShelf} onClick={() => void handleSaveToShelf()}>
                {savingShelf ? '保存中…' : '保存链接到下载中心'}
              </GlassCapsule>
            )}
            {linkShelfEnabled && n >= 0 && (
              <GlassCapsule size="sm" disabled={busy || savingShelf} onClick={() => void handleCopyNow()}>
                复制链接
              </GlassCapsule>
            )}
          </>
        )}
        <GlassCapsule size="sm" disabled={busy || savingShelf} onClick={() => { setOpen(false); setManualCopy(null); resetPreview(); }}>取消</GlassCapsule>
      </div>
    </div>}

    {open && service && preview?.can_choose_folder && (
      <TaskFolderPicker
        open={folderPickerOpen && !bossMode}
        providerId={service}
        providerName={preview.service || activeServiceName}
        title="只为这次选文件夹"
        subtitle="仅用于本次提交，不会改动默认保存目录。"
        confirmLabel="用于本次预览"
        busy={busy || savingShelf || previewLoading}
        onSelect={(folder) => {
          setFolderKey('');
          setOnceFolder(folder);
          setFolderPickerOpen(false);
        }}
        onClose={() => setFolderPickerOpen(false)}
      />
    )}
  </>;
}
