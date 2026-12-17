import { useLayoutEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { selectDownload, transfersChanged, type DownloadChoices } from '@/api/downloads';
import { type PoolItem, type ReceivingTool, batchDecidePoolItems } from '@/api/averaV1';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

type Candidate = NonNullable<PoolItem['links']>[number];

export function describeResource(link: Candidate) {
  const ed = /^ed2k:/i.test(link.uri);
  try {
    const name = link.label || (ed ? decodeURIComponent(link.uri.split('|')[2]) : new URL(link.uri).searchParams.get('dn'));
    if (name && !/(?:https?|ed2k|magnet):/i.test(name)) return name.slice(0, 180);
  } catch { /* A missing filename does not invalidate a usable link. */ }
  return ed ? 'ED2K' : '磁力链接';
}

export function PoolHandoff({ item, links, tools, choices, busy, loading, failed, retry, onChange, refresh }: {
  choices?: DownloadChoices; loading: boolean; failed: boolean; retry: () => void;
  item: PoolItem; links: Candidate[]; tools: ReceivingTool[]; busy: boolean;
  onChange: (sending: boolean) => void; refresh: () => Promise<unknown>;
}) {
  const { pushToast, captureSession } = useApp();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [more, setMore] = useState(false);
  const [external, setExternal] = useState('');
  const [spec, setSpec] = useState('');
  const [link, setLink] = useState('');
  const sending = useRef(false);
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
  }, [open, more, external, link, choices, loading, changed]);
  const destinations = tools.map(tool => ({ ...tool, spec: `${tool.plugin_id}:${tool.id}` }));
  const protocol = (uri: string) => /^ed2k:/i.test(uri) ? 'ed2k' : 'magnet';
  const preferred = (uri: string) => uri && !choices?.restricted ? choices?.routes[protocol(uri)] : undefined;
  const choose = (uri: string) => {
    setChanged(false);
    setLink(uri);
    setMore(false);
    setExternal('');
    setSpec(preferred(uri) ? 'preferred' : '');
  };
  const route = preferred(link);
  const assigned = choices?.services.find(s => s.id === route);
  const rule = link && choices?.restricted ? choices.selection?.routes[protocol(link)] : undefined;
  const destination = more ? destinations.find(d => d.spec === external) : undefined;
  const service = external ? undefined : choices?.restricted ? (rule?.available ? rule.provider : undefined)
    : spec === 'preferred' ? route : choices?.services.find(s => 'service/' + s.id === spec)?.id;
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
    } else if (!reviewed.current && !external && !spec && route) {
      setSpec('preferred');
    }
    reviewed.current = policy;
  }, [open, policy, loading, external, spec, route]);
  const available = !changed && n >= 0 && Boolean(destination || (service && !loading && !failed));
  const disabled = busy || !available;
  const queueOnly = !choices?.dispatch_enabled && !rule;
  if (!links.length || item.state === 'fulfilled' || item.state === 'deferred' ||
      item.delivery && item.delivery.state !== 'failed') return null;
  const send = async () => {
    if (sending.current || disabled) return;
    const current = captureSession();
    sending.current = true; onChange(true);
    try {
      if (service) {
        const { task, created } = await selectDownload(item.id, link, service, spec === 'preferred',
          rule ? choices?.selection?.revision : undefined);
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
      try { if (current()) await refresh(); } finally { sending.current = false; onChange(false); }
    }
  };
  return <>
    <button type="button" aria-expanded={open} disabled={busy} className="text-xs text-[var(--ink)] cursor-pointer py-1.5"
      onClick={() => {
        setOpen(!open);
        choose(links.length === 1 ? links[0].uri : '');
      }}>{open ? '收起下载方式' : '下载'}</button>
    {open && <div ref={form} className="scroll-mt-24 scroll-mb-28 space-y-2 text-xs rounded-xl bg-[var(--bg-root)]/50 p-2.5" data-download-form="">
      {changed && <div role="alert" className="text-[var(--gold)]">
        下载设置已变化，请核对新的服务和目录。
        <button type="button" className="underline ml-2" onClick={() => choose(n >= 0 ? link : '')}>重新选择</button>
      </div>}
      {(links.length > 1 || n < 0) && <label className="block">选择一条链接
        <select className="mt-1 block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2" aria-label="选择一条链接"
          value={n} onChange={e => choose(links[Number(e.target.value)]?.uri ?? '')} disabled={busy}>
          <option value={-1}>请选择要交付的文件</option>
          {links.map((v, i) => <option key={i} value={i}>{i + 1}. {describeResource(v)} {v.size_text}</option>)}
        </select>
      </label>}
      {n >= 0 && <p className="break-all text-[var(--text-dim)]">{describeResource(links[n])}</p>}
      {external ? null : failed ? (
        <button type="button" onClick={retry} className="text-[var(--ink)]">暂时无法获取下载服务，点此重试</button>
      ) : !choices ? <p role="status">正在查看可用服务…</p> : choices.restricted ? (
        n >= 0 && (rule ? <p className="text-[var(--text-primary)] break-words">
          {rule.name} · {rule.label}{rule.folder && ` → ${rule.folder}`}{!rule.available && ' · 暂不可用，请检查原服务。'}
        </p> : <p>此链接暂未开放手动下载，可先加入想看或复制链接。</p>)
      ) : (choices.services.length || route) ? (
        <select className="block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2" aria-label="下载服务"
          value={spec} onChange={e => { setChanged(false); setSpec(e.target.value); setExternal(''); }} disabled={busy || n < 0}>
          <option value="">请选择下载服务</option>
          {route && <option value="preferred">我的偏好 · {assigned?.name || route + '（等服务恢复）'}</option>}
          {choices.services.filter(s => s.id !== route).map(s =>
            <option key={s.id} value={'service/' + s.id}>{s.name}</option>)}
        </select>
      ) : <p>未接入下载服务，可先加入想看或复制链接。</p>}
      {!external && service && <p className="text-[var(--text-dim)] leading-relaxed">
        {item.state === 'wanted' ? '' : '同时加入想看。'}{queueOnly ? '当前只排队。' : '一分钟内可撤回。未连接或未选目录会原地等待。'}
      </p>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link className="py-1 text-[var(--ink)] underline" to="/downloads">下载中心</Link>
        {(destinations.length > 0 || more) && <button type="button" disabled={busy} aria-expanded={more}
          className="py-1 text-[var(--text-dim)]" onClick={() => { setMore(!more); setExternal(''); }}>
          {more ? '收起更多方式' : '更多方式'}
        </button>}
      </div>
      {more && !destinations.length && <p>之前的接收工具暂不可用。请收起更多方式后重新选择。</p>}
      {more && destinations.length > 0 && <div className="space-y-1.5 border-t border-[var(--stroke)] pt-2">
        <label>改用外部接收工具
          <select className="mt-1 block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2"
            value={destination?.spec ?? ''} disabled={busy || n < 0} onChange={e => { setChanged(false); setExternal(e.target.value); }}>
            <option value="">不使用外部工具</option>
            {destinations.map(d => <option key={d.spec} value={d.spec}>{d.label}</option>)}
          </select>
        </label>
        {destination && <p>确认后将本条链接和作品编号直接发给所选工具，无法在下载中心撤回。</p>}
      </div>}
      <div className="flex gap-1.5 flex-wrap">
        {(service || destination || (!choices?.restricted && !!choices?.services.length)) &&
          <PrimaryCta size="sm" disabled={disabled} onClick={send}>
            {sending.current ? '正在确认…' : destination ? '确认交给工具' : queueOnly ? '加入下载中心（仅排队）' : '加入下载中心'}
          </PrimaryCta>}
        <GlassCapsule size="sm" disabled={busy} onClick={() => setOpen(false)}>取消</GlassCapsule>
      </div>
    </div>}
  </>;
}
