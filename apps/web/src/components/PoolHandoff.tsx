import { useRef, useState } from 'react';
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

export function PoolHandoff({ item, links, tools, busy, onChange, refresh }: {
  item: PoolItem; links: Candidate[]; tools: ReceivingTool[]; busy: boolean;
  onChange: (sending: boolean) => void; refresh: () => Promise<unknown>;
}) {
  const { pushToast } = useApp();
  const [open, setOpen] = useState(false);
  const [spec, setSpec] = useState('');
  const [link, setLink] = useState('');
  const sending = useRef(false);
  const destinations = tools.map(tool => ({ ...tool, spec: `${tool.plugin_id}:${tool.id}` }));
  const destination = destinations.find(d => d.spec === spec);
  const n = links.findIndex(v => v.uri === link);
  const available = !!destination && n >= 0;
  if (!destinations.length || !links.length || item.state === 'fulfilled' || item.state === 'deferred' ||
      item.delivery && item.delivery.state !== 'failed') return null;
  const send = async () => {
    if (sending.current || busy || !available) return;
    sending.current = true; onChange(true);
    try {
      const result = await batchDecidePoolItems({ item_ids: [item.id], decision: 'want', trigger_action: spec, selected_uri: link });
      if (result.failed) pushToast('条目或链接已变化，请刷新后重新选择。', 'danger');
      else if (result.delivery_failed) pushToast('对方没有接收，想看已保留。可复制或重新交付。', 'danger');
      else if (result.delivery_unknown) pushToast('未收到明确回执，请到工具核对，避免重复添加。', 'info');
      else pushToast('工具已接收，等片库发现文件后再标记入库。', 'accent');
    } catch {
      pushToast('未确认交付结果。请先到工具核对，系统不会自动重发。', 'danger');
    } finally {
      setOpen(false);
      try { await refresh(); } finally { sending.current = false; onChange(false); }
    }
  };
  return <>
    <button type="button" aria-expanded={open} disabled={busy} className="text-xs text-[var(--ink)] cursor-pointer py-1.5"
      onClick={() => {
        setOpen(!open);
        setSpec(destinations.length === 1 ? destinations[0].spec : '');
        setLink(links.length === 1 ? links[0].uri : '');
      }}>交给下载工具 {open ? '−' : '+'}</button>
    {open && <div className="space-y-2 text-xs rounded-xl bg-[var(--bg-root)]/50 p-2.5" onKeyDown={e => e.stopPropagation()}>
      <label className="block">选择一条链接
        <select className="mt-1 block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2" aria-label="选择一条链接"
          value={n} onChange={e => setLink(links[Number(e.target.value)]?.uri ?? '')} disabled={busy}>
          <option value={-1}>请选择要交付的文件</option>
          {links.map((v, i) => <option key={i} value={i}>{i + 1}. {describeResource(v)} {v.size_text}</option>)}
        </select>
      </label>
      {n >= 0 && <p className="break-all text-[var(--text-dim)]">{describeResource(links[n])}</p>}
      <select className="block w-full min-w-0 rounded-xl bg-[var(--bg-raised)] p-2" aria-label="接收工具"
        value={destination?.spec ?? ''} onChange={e => setSpec(e.target.value)} disabled={busy}>
        <option value="">请选择接收工具</option>
        {destinations.map(d => <option key={d.spec} value={d.spec}>{d.label}</option>)}
      </select>
      <p className="text-[var(--text-dim)] leading-relaxed">确认后加入想看，把这条链接和作品编号发给所选工具。文件入库后再核对版本。</p>
      <div className="flex gap-1.5 flex-wrap">
        <PrimaryCta size="sm" disabled={!available || busy} onClick={send}>{sending.current ? '等待回执…' : '确认交给工具'}</PrimaryCta>
        <GlassCapsule size="sm" disabled={busy} onClick={() => setOpen(false)}>取消</GlassCapsule>
      </div>
    </div>}
  </>;
}
