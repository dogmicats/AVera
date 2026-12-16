import React, { useEffect, useId, useRef } from 'react';

export interface MetadataRemovalProps {
  title: string;
  number: string;
  origin: string;
  busy: boolean;
  error: string;
  onConfirm: () => void;
  onCancel: () => void;
}

const FOCUSABLE = 'button:not([disabled]),[href],input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
const BTN = 'glass-capsule px-4 py-2 text-[13px] rounded-full cursor-pointer select-none disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent)]';

export function MetadataRemoval({
  title, number, origin, busy, error, onConfirm, onCancel,
}: MetadataRemovalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const escRef = useRef(false);
  const titleId = useId();
  const descId = useId();

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    const prev = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!el.open) {
      if (typeof el.showModal === 'function') el.showModal();
      else el.setAttribute('open', '');
    }
    cancelRef.current?.focus();
    return () => {
      if (el.open) {
        if (typeof el.close === 'function') el.close();
        else el.removeAttribute('open');
      }
      if (prev?.isConnected) prev.focus();
    };
  }, []);

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;
    if (busy) el.focus();
    else if (!el.contains(document.activeElement) || document.activeElement === el) {
      cancelRef.current?.focus();
    }
  }, [busy]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDialogElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      if (busy) return;
      escRef.current = true;
      queueMicrotask(() => { escRef.current = false; });
      onCancel();
      return;
    }
    const el = dialogRef.current;
    if (e.key !== 'Tab' || !el) return;
    const items = Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE));
    if (!items.length) { e.preventDefault(); el.focus(); return; }
    const [first, last, active] = [items[0], items[items.length - 1], document.activeElement];
    if (active === el || !el.contains(active) || (e.shiftKey ? active === first : active === last)) {
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    }
  };

  const [num, name, src, err] = [number.trim(), title.trim(), origin.trim(), error.trim()];

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      aria-labelledby={titleId}
      aria-describedby={descId}
      aria-busy={busy || undefined}
      onCancel={(e) => { e.preventDefault(); if (!busy && !escRef.current) onCancel(); }}
      onClick={(e) => { if (!busy && e.target === dialogRef.current) onCancel(); }}
      onKeyDown={handleKeyDown}
      className="fixed inset-0 m-auto w-[min(28rem,calc(100vw-2rem))] max-w-none p-0 border-0 rounded-2xl bg-transparent overflow-visible outline-none text-[var(--text-primary)] backdrop:backdrop-blur-sm backdrop:backdrop-brightness-50"
    >
      <div className="glass-card edge-light rounded-2xl max-h-[calc(100dvh-2rem)] overflow-y-auto p-5 sm:p-6 flex flex-col gap-4">
        <h2 id={titleId} className="text-base font-semibold tracking-tight text-[var(--text-primary)]">删除元数据</h2>
        <div className="rounded-xl bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.26)] px-3.5 py-2.5 space-y-1 min-w-0">
          {num ? <div className="text-xs font-mono font-semibold text-[var(--ink)] break-all">{num}</div> : null}
          {name || !num ? <div className="text-sm font-medium text-[var(--text-primary)] break-words line-clamp-2">{name || '当前影片'}</div> : null}
          <div className="text-xs text-[var(--text-dim)] break-words">{src || '来源未记录'}</div>
        </div>
        <p id={descId} className="text-xs leading-relaxed text-[var(--text-dim)]">
          所有账号的片库都会移除这条资料。影片文件、个人收藏和评分会保留。如果已有片源，删除会自动取消。
        </p>
        {err ? (
          <p role="alert" className="rounded-xl px-3 py-2 text-xs leading-relaxed bg-[var(--soft)] text-[color:var(--danger,var(--ink))] border border-[color:var(--danger,rgba(var(--ink-rgb),0.26))] break-words">{err}</p>
        ) : null}
        <div className="flex flex-wrap justify-end gap-2.5 pt-1">
          <button ref={cancelRef} type="button" disabled={busy} onClick={() => { if (!busy) onCancel(); }} className={`${BTN} edge-light-subtle font-medium text-[var(--text-primary)]`}>取消</button>
          <button type="button" disabled={busy} onClick={() => { if (!busy) onConfirm(); }} className={`${BTN} glass-capsule-active edge-light edge-light-accent font-semibold text-[color:var(--danger,var(--ink))] border border-[color:var(--danger,rgba(var(--ink-rgb),0.26))]`}>{busy ? '删除中…' : '确认删除'}</button>
        </div>
      </div>
    </dialog>
  );
}
