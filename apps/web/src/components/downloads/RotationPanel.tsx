import { useState } from 'react';
import { compareLinks, type Alternatives, type DownloadTask, changeRotation, type Schedule, type RotationLane } from '../../api/downloads';

const sections = [
  ['action', '需要处理'], ['running', '执行中'], ['stalled', '长时间无进展'],
  ['waiting', '服务排队'], ['local', '等待提交'], ['quota', '等额度'],
  ['checking', '自动核对中'], ['import', '等待入库'], ['held', '已暂停或保留'],
] as const;

function Lane({ lane, busy, refresh }: { lane: RotationLane; busy: boolean; refresh: () => void }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  if (lane.unsupported) return (
    <p className="text-sm text-[var(--text-dim)]">
      {lane.name} · 接收器未接通自动让位。请在服务设置核对接收器和回执来源，系统会保留原单，不会自动改投。
    </p>
  );
  async function save(enable: boolean, backup: boolean) {
    if (busy || saving) return;
    if (!window.confirm(enable
      ? '仅适用于此后新确认的任务。执行满 60 分钟仍为零进度、有任务等待且复查无变化时，允许逐笔请求释放中转位置，不删除文件。' +
        (backup ? '仅原任务明确停止后，才按该单原授权使用备用网盘。' : '不自动转交备用网盘。')
      : '停止此后的自动让位与改投。已发出的请求仍会核对结果。')) return;
    setSaving(true);
    setError('');
    try {
      await changeRotation(lane, enable, backup);
      refresh();
    } catch {
      setError('设置未能确认，请刷新核对服务连接和权限。');
    } finally {
      setSaving(false);
    }
  }
  return <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm leading-relaxed">
    <strong className="break-all">{lane.name}</strong>
    <span>{lane.busy == null ? '正在等待中转队列回执' :
      '中转服务里此账号共执行 ' + lane.busy + ' · 排队 ' + lane.waiting + '，含本页任务以外的记录'}</span>
    <details className="min-w-0 text-[var(--text-dim)]">
      <summary className="cursor-pointer text-[var(--ink)]">
        {lane.halted ? '连续让位后未见进展，已暂停自动让位' : lane.checking ? '正在核对空位' :
          !lane.enabled ? '自动让位未开启' : lane.backup ? '自动让位 · 按原单兜底' : '只让位'}
      </summary>
      <p className="mt-2 max-w-prose">只处理开启后新确认的任务。看到后续任务在原服务开始执行，才会继续让位。只有原网盘确认停止、该单已授权备用去向时，才允许转交这一笔。额度不足会单独等待。</p>
      <div className="mt-2 flex flex-wrap gap-2">
        {(lane.enabled ? ['关闭自动让位'] : ['只让位', '让位并按原单兜底']).map((name,i) =>
          <button type="button" key={name} disabled={saving || busy || (!lane.enabled && !lane.available)}
            className="rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-[var(--ink)] disabled:opacity-50"
            onClick={() => void save(!lane.enabled,i===1)}>{name}</button>)}
      </div>
      {error && <p role="alert">{error}</p>}
    </details>
  </div>;
}

export function RotationPanel({ schedule, active, onPick, clear, refresh, busy }: {
  schedule: Schedule; active: string | null; onPick: (key: string) => void;
  clear: () => void; refresh: () => void; busy: boolean;
}) {
  const counts = schedule.groups;
  const filtered = active?.startsWith('group-');
  const current = sections.find(([key]) => active === 'group-' + key);
  return <section aria-label="下载概览" className="space-y-3 rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4">
    <div className="flex items-center justify-between gap-3">
      <h2 className="text-base font-semibold">{current ? current[1] + ' · ' + (counts[current[0]] || 0) + ' 笔' : counts.action ? counts.action + ' 笔需要处理' : counts.stalled ? '有任务进展缓慢' : '暂时无需操作'}</h2>
      {filtered && <button type="button" className="text-sm text-[var(--accent)]" disabled={busy} onClick={clear}>返回完整队列</button>}
    </div>
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-3 2xl:grid-cols-6">
      {sections.map(([key,label]) => {
        const value = counts[key] || 0;
        const selected = active === 'group-' + key;
        if (!selected && !value && key !== 'running' && key !== 'waiting' && key !== 'action') return null;
        return <button key={key} type="button" aria-pressed={selected}
          disabled={busy || (!value && !selected)}
          className={'flex min-h-12 items-center justify-between gap-2 rounded-xl border px-3 text-left text-sm disabled:opacity-60 ' +
            (selected ? 'border-[var(--accent)] bg-[var(--soft)]' : 'border-[var(--stroke)]') +
            (value && key==='action' ? ' text-[var(--gold)]' : '')}
          onClick={() => selected ? clear() : onPick('group-'+key)}>
          {label}<b className="text-lg tabular-nums">{value}</b>
        </button>;
      })}
    </div>
    {schedule.lanes.map(lane => <Lane key={lane.provider} lane={lane} busy={busy} refresh={refresh} />)}
    {(counts.stalled || counts.quota) ? <p className="text-sm text-[var(--text-dim)]">
      {counts.stalled ? '无进展的任务将继续核对，请勿重复提交。' : ''}
      {counts.quota ? ' 等额度的任务会按原去向等待，不占用其他服务的位置。' : ''}
    </p> : null}
  </section>;
}


export function AlternateLinks({ task, refresh }: { task: DownloadTask; refresh: () => void }) {
  const [result, setResult] = useState<Alternatives>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const check = async (choice = '') => {
    if (pending) return;
    setError('');
    setPending(true);
    try {
      const data = await compareLinks(task, choice);
      setResult(data);
      if (data.confirmed) refresh();
    } catch {
      setResult(undefined);
      setError('无法确认当前选择，请刷新后核对原任务。');
    } finally { setPending(false); }
  };
  if (result?.confirmed) return <p role="status">已更换资源，本单将重新核对片库后再提交。</p>;
  return <div className="space-y-2 text-sm">
    <button type="button" className="py-2 font-semibold text-[var(--accent)]" disabled={pending}
      onClick={() => void check()}>核对同版备选资源</button>
    {error && <p role="alert">{error}</p>}
    {result && (result.items.length ? <>
      <p>沿用本单备用去向 · {result.service} → {result.folder}。仅可替换一次。</p>
      {result.items.map(item => <button type="button" key={item.choice} disabled={pending}
        className="block break-all rounded-lg border border-[var(--stroke)] p-2 text-left"
        onClick={() => { if (window.confirm('确认用 ' + item.name + ' 替换这笔失败的资源，提交到 ' +
          result.service + ' → ' + result.folder + '？')) void check(item.choice); }}>改用 {item.name}</button>)}
    </> : <p>暂未找到其他符合原版本要求的资源，未重新发送。</p>)}
  </div>;
}
