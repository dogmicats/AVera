import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Download } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { resolveDefaultDownloadRoute } from './defaultRoute';
import type { CreatorSniffItem } from '@/api/averaV1';
import { downloadChoices, confirmSelection, previewDownloads, saveLink, transfersChanged,
  type DownloadChoices, type DownloadTask, type SelectionDraft, type SelectionPreview } from '@/api/downloads';
import { GlassCapsule } from '@/components/ui/GlassKit';
import { SaveResource } from './SaveResource';

type Status = Pick<DownloadTask, 'state' | 'progress' | 'receipt_uncertain' | 'migration_hold' | 'paused'>;
type Route = { provider: string; useRoute: boolean; selectionRevision?: string; serviceName: string; folderName: string };
type Plan = { draft: SelectionDraft; item: SelectionPreview };
const locks = new Set<string>();

function statusLabel(task: Status) {
  if (task.receipt_uncertain || task.migration_hold || ['failed', 'needs_review'].includes(task.state)) return '核对下载状态';
  if (task.paused) return '已暂停';
  if (task.state === 'running') return '下载中' + (task.progress == null ? '' : ' ' + Math.round(task.progress) + '%');
  if (task.state === 'completed') return '已入库';
  if (task.state === 'downloaded') return '已下载 · 待入库';
  return '已加入下载';
}

export function CreatorDownload({ item }: {item: CreatorSniffItem}) {
  const { authUser, bossMode, transportCfg } = useApp();
  const enabled = !!authUser && !bossMode && !transport.isDemoMode() &&
    (authUser.role === 'admin' || authUser.can_download !== false);
  const {data, isError} = useQuery({
    queryKey: ['download-choices', authUser ? getAccountSessionKey(authUser, transportCfg) : '', transportCfg.serverBase],
    queryFn: downloadChoices, enabled: enabled && !!item.download_ticket, staleTime: 30000, retry: false,
  });
  if (!enabled) return null;
  if (!item.download_ticket || !data || isError) return <SaveResource compact resource={{
    selected_uri: item.uri, title: item.title?.slice(0, 240), origin:'discovery',
  }}/>;
  return <RadarDownload key={item.download_ticket} discovery={item} uri={item.uri} number=""
    choices={data} route={resolveDefaultDownloadRoute(data, item.uri)} />;
}

export function RadarDownload({ number, uri, owned, multiple, route, choices, discovery }: {
  discovery?: CreatorSniffItem;
  number: string; uri: string; owned?: boolean; multiple?: boolean; route: Route | null; choices?: DownloadChoices;
}) {
  const { authUser, bossMode, captureSession, transportCfg, pushToast } = useApp();
  const navigate = useNavigate();
  const cache = useQueryClient();
  const allowed = !!authUser && !bossMode && !transport.isDemoMode() &&
    (authUser.role === 'admin' || authUser.can_download !== false) && /^(magnet:\?|ed2k:\/\/\|file\|)/i.test(uri);
  const key = ['radar-work-task', authUser ? getAccountSessionKey(authUser, transportCfg) : '', discovery?.download_ticket ?? number];
  const lock = JSON.stringify(key);
  const [busy, setBusy] = useState(false);
  const [plan, setPlan] = useState<Plan>();
  const [uncertain, setUncertain] = useState(false);
  const [service, setService] = useState('');
  const [options, setOptions] = useState(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const status = useQuery({
    queryKey: key, enabled: allowed && !owned && !discovery, retry: false, gcTime: 0,
    queryFn: () => discovery ? Promise.resolve({task:null}) : transport.request<{task: Status | null}>('/api/v1/downloads/work-status',
      {method: 'POST', body: JSON.stringify({number})}),
    refetchInterval: q => q.state.data?.task && q.state.data.task.state !== 'completed' ? 15000 : false,
  });
  if (!allowed) return null;
  const resource = discovery ? { selected_uri: uri, title: discovery.title?.slice(0,240), origin:'discovery' as const } : { selected_uri: uri, canonical_key: number, origin: 'sniff' as const };
  const task = status.data?.task;
  const canSelect = !!choices && !choices.restricted && choices.services.length > 0;
  const selected = canSelect && service ? choices.services.find(x => x.id === service) : undefined;
  const provider = selected?.id || route?.provider;
  const check = () => navigate('/downloads');
  const run = async (confirm = false, folder?: string) => {
    if (locks.has(lock) || task || uncertain || !provider || !choices || status.isError || (!discovery && !status.data)) return;
    const current = captureSession();
    locks.add(lock);
    setBusy(true);
    let submitting = false;
    try {
      let next = plan;
      if (!confirm) {
        const linkId = plan?.draft.link_id;
        next = undefined;
        setPlan(undefined);
        const id = folder !== undefined && linkId !== undefined ? linkId : (await saveLink({...resource, download_ticket: discovery?.download_ticket})).id;
        if (!current() || !live.current) return;
        const draft: SelectionDraft = {link_id: id, provider, use_route: !selected && route?.useRoute,
          selection_revision: selected ? undefined : route?.selectionRevision, folder_key: folder};
        const item = (await previewDownloads([draft])).items[0];
        if (!current() || !live.current) return;
        if (!item || (discovery ? !item.number && !item.resource_only : !item.number || item.number !== number) || item.existing || !item.can_confirm) {
          setPlan(undefined);
          pushToast(!discovery && item && item.number !== number ? '链接归属与当前作品不符，未提交。' : item?.note || '请先核对资源和关联任务，未提交。', 'info', {label:'查看下载中心', run:check});
          void status.refetch();
          return;
        }
        next = {draft, item};
        if (discovery || options || !item.auto_submit || !item.folder || item.service_state?.startsWith('waiting') || item.fallback) {
          setPlan(next);
          return;
        }
      }
      if (!next || !current() || !live.current || next.draft.provider !== provider) return;
      submitting = true;
      const reply = await confirmSelection(next.draft, next.item.revision);
      if (!current()) return;
      cache.setQueryData(key, {task: reply.task});
      setPlan(undefined);
      transfersChanged();
      void cache.invalidateQueries({queryKey:['v1-pool-items']});
      pushToast(reply.created ? '已加入下载中心 · ' + [next.item.service, next.item.folder].filter(Boolean).join(' / ') : '已有任务，保留原排位', 'info', { label: '查看任务', run: check });
    } catch {
      if (!current()) return;
      if (submitting) {
        setUncertain(true);
        void status.refetch();
      }
      pushToast(submitting ? '未确认提交结果，请先核对下载中心。不会自动重试。' : '未提交，请重新查找资源或检查下载设置。', 'danger', {label:'查看下载中心', run:check});
    } finally {
      locks.delete(lock);
      if (live.current) setBusy(false);
    }
  };
  return <>
    {owned ? <span>已拥有</span> : task || uncertain || status.isError ?
      <GlassCapsule size="sm" onClick={check} title={multiple && task ? '仅表示本片已有下载任务，点开核对具体链接' : undefined}>{task ? (multiple ? `本片 · ${statusLabel(task)}` : statusLabel(task)) : '核对下载状态'}</GlassCapsule> :
      !choices?.intent_preview || !choices.link_shelf || (!provider && !canSelect) ?
        <GlassCapsule size="sm" onClick={check}>设置下载器</GlassCapsule> :
      <>
        <GlassCapsule size="sm" active disabled={busy || (!discovery && !status.data)} title={route ? [route.serviceName,route.folderName].filter(Boolean).join(' / ') : '选择去向'}
          onClick={() => provider ? void run(!!plan) : setOptions(true)}>
          <Download className="size-4" />{busy ? '核对中…' : plan ? '确认加入' : options || !provider ? '选择去向' : '下载'}
        </GlassCapsule>
        <GlassCapsule size="sm" disabled={busy} onClick={() => {setPlan(undefined); setService(''); setOptions(!(options || plan));}}>
          {options || plan ? '收起' : '更多'}
        </GlassCapsule>
      </>}
    {(!discovery || options) && <SaveResource resource={resource} compact />}
    {!task && !owned && (options || plan) && <div className="flex w-full flex-wrap items-center gap-2 py-1">
      {options && canSelect && <select className="max-w-full rounded-xl bg-[var(--bg-root)] p-2" aria-label="本次下载器" value={service} disabled={busy}
        onChange={e => {setPlan(undefined);setService(e.target.value);}}>
        <option value="">{route?.serviceName || '请选择下载器'}</option>
        {choices.services.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
      </select>}
      {plan ? <>
        <span>{[plan.item.service, plan.item.folder, plan.item.note, plan.item.fallback].filter(Boolean).join(' · ')}</span>
        {plan.item.destinations?.length > 1 && <select className="max-w-full rounded-xl bg-[var(--bg-root)] p-2" aria-label="本次目标目录" disabled={busy} value={plan.item.folder_key}
          onChange={e => void run(false,e.target.value)}>
          {plan.item.destinations.map(x => <option key={x.key} value={x.key}>{x.name || x.label}</option>)}
        </select>}
      </> : <span>只更改本次去向，预览时会保存此链接。确认后才加入下载。</span>}
    </div>}
  </>;
}
