import React, { useEffect, useRef, useState } from 'react';
import { transport } from '@/adapters/transport';

type State = {
  mode: 'off' | 'on' | 'paused' | 'stopped';
  checked: number;
  covered: number;
  skipped: number;
  reused: number;
  reason: string;
  allow_new: boolean;
};
type Operation = 'start' | 'status' | 'pause' | 'resume' | 'cancel' | 'undo';
const button = 'rounded-full px-3 py-1.5 bg-[var(--soft)] text-[var(--ink)] disabled:opacity-50';

export function GalleryMaintenance({ refresh }: {refresh: () => void}) {
  const [state, setState] = useState<State>();
  const [open, setOpen] = useState(false);
  const [extra, setExtra] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const revision = useRef(0);
  const command = useRef(false);

  const request = async (op: Operation) => {
    if (command.current) return;
    const seq = ++revision.current;
    if (op !== 'status') {
      command.current = true;
      setBusy(true);
    }
    try {
      const value = await transport.request<State>('/api/v1/gallery/maintenance', {
        method: 'POST', body: JSON.stringify({ op, allow_new: op === 'start' && extra }),
      });
      if (seq !== revision.current) return;
      setState(value);
      setError(false);
      if (op === 'undo') refresh();
      if (op === 'cancel' || op === 'undo') setExtra(false);
    } catch {
      if (seq === revision.current) setError(true);
    } finally {
      if (op !== 'status') {
        command.current = false;
        setBusy(false);
      }
    }
  };
  useEffect(() => {
    if (!open) return;
    void request('status');
    const timer = window.setInterval(() => {
      if (!document.hidden) void request('status');
    }, 15000);
    return () => { window.clearInterval(timer); revision.current++; };
  }, [open]);
  const active = state?.mode === 'on';
  const paused = state?.mode === 'paused';
  return <details onToggle={e => setOpen(e.currentTarget.open)} className="my-1 leading-relaxed">
    <summary className="cursor-pointer py-1 text-[var(--ink)]">自动补齐主题</summary>
    <p>优先复用本机旧索引，先找没有主题的作品。开启一次即可，关闭页面后仍分批继续。播放和传输时让路。只对当前账号生效。</p>
    {error ? <p role="alert">暂时无法确认状态。<button className={button} onClick={() => void request('status')}>重新查看</button></p>
    : state && <>
      <p role="status" className="my-1 text-[var(--ink)]">
        {{ on: '自动补齐中', paused: '已暂停', stopped: '已停止，保留结果', off: '未开启' }[state.mode]}
        {state.reason && ' · ' + state.reason}
      </p>
      {state.checked > 0 && <p>已核对 {state.checked} 张 · 复用旧索引 {state.reused} 张 · 补齐结果含主题 {state.covered} 部 · 缺少依据 {state.skipped} 张</p>}
      {active || paused
        ? <p>{state.allow_new ? '会为无索引的新作品分析一张本地剧照' : '只用已有索引，不分析新图'}</p>
        : <label className="flex items-start gap-2 py-1">
          <input type="checkbox" className="mt-1" checked={extra} onChange={e => setExtra(e.target.checked)} />
          另允许无索引的新作品在本机分析首图，每部一张，每天最多 32 部
        </label>}
      <div className="flex flex-wrap gap-2 my-2">
        <button type="button" className={button} disabled={busy}
          onClick={() => void request(active ? 'pause' : paused ? 'resume' : 'start')}>
          {active ? '暂停补齐' : paused ? '继续补齐' : '开启自动补齐'}
        </button>
        {(active || paused) && <button type="button" className={button} disabled={busy}
          onClick={() => void request('cancel')}>停止并保留结果</button>}
        {state.checked > 0 && <button type="button" className={button} disabled={busy}
          onClick={refresh}>查看最新主题</button>}
        {state.mode === 'stopped' && state.checked > 0 &&
          <button type="button" className={button} disabled={busy}
            onClick={() => { if (window.confirm('撤回本账号的全部自动补齐结果？原索引和人工标记保留。')) void request('undo'); }}>
            撤回自动补齐
          </button>}
      </div>
    </>}
  </details>;
}
