import React, { useEffect, useRef, useState } from 'react';
import { Check, Copy, X } from 'lucide-react';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

export interface ConfirmOptions {
  title?: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

type PendingConfirm = {
  kind: 'confirm';
  options: ConfirmOptions;
  resolve: (accepted: boolean) => void;
};

type PendingCopy = {
  kind: 'copy';
  title: string;
  value: string;
  resolve: () => void;
};

type DialogRequest = PendingConfirm | PendingCopy;

let dispatchDialog: ((req: DialogRequest) => void) | null = null;

/**
 * In-app glass confirmation dialog replacing native `window.confirm`.
 * Falls back safely to `false` if unmounted.
 */
export function askConfirm(options: string | ConfirmOptions): Promise<boolean> {
  const normalized: ConfirmOptions = typeof options === 'string' ? { message: options } : options;
  if (!dispatchDialog) {
    return Promise.resolve(false);
  }
  return new Promise<boolean>((resolve) => {
    dispatchDialog!({ kind: 'confirm', options: normalized, resolve });
  });
}

/**
 * In-app glass manual-copy dialog replacing native `window.prompt` when Clipboard API is denied.
 */
export function showManualCopyDialog(value: string, title = '浏览器未允许自动复制，请手动复制'): Promise<void> {
  if (!dispatchDialog) {
    return Promise.resolve();
  }
  return new Promise<void>((resolve) => {
    dispatchDialog!({ kind: 'copy', title, value, resolve });
  });
}

export const GlobalConfirmHost: React.FC = () => {
  const [queue, setQueue] = useState<DialogRequest[]>([]);
  const [copied, setCopied] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const current = queue[0] ?? null;

  useEffect(() => {
    dispatchDialog = (req) => setQueue((prev) => [...prev, req]);
    return () => {
      dispatchDialog = null;
    };
  }, []);

  const closeCurrent = (accepted = false) => {
    if (!current) return;
    setCopied(false);
    if (current.kind === 'confirm') {
      current.resolve(accepted);
    } else {
      current.resolve();
    }
    setQueue((prev) => prev.slice(1));
  };

  useEffect(() => {
    if (!current) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        closeCurrent(false);
      }
    };
    window.addEventListener('keydown', onKey, true);
    if (current.kind === 'copy') {
      window.setTimeout(() => {
        inputRef.current?.focus();
        inputRef.current?.select();
      }, 30);
    }
    return () => window.removeEventListener('keydown', onKey, true);
  }, [current]);

  if (!current) return null;

  if (current.kind === 'copy') {
    return (
      <div
        className="fixed inset-0 z-[90] bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
        onClick={() => closeCurrent(false)}
      >
        <div
          role="dialog"
          aria-modal="true"
          aria-label={current.title}
          onClick={(e) => e.stopPropagation()}
          className="w-full max-w-md rounded-3xl glass-bar edge-light p-5 space-y-4 shadow-[0_24px_64px_rgba(0,0,0,0.72)]"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-white">{current.title}</h3>
            <button
              type="button"
              aria-label="关闭"
              onClick={() => closeCurrent(false)}
              className="p-1.5 rounded-full text-white/60 hover:text-white hover:bg-white/10 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <input
            ref={inputRef}
            readOnly
            value={current.value}
            onFocus={(e) => e.currentTarget.select()}
            className="w-full px-3 py-2.5 rounded-xl bg-black/50 border border-white/15 text-xs text-white font-mono select-all focus:outline-none focus:border-[var(--accent)]"
          />
          <div className="flex items-center justify-end gap-2">
            <GlassCapsule size="sm" onClick={() => closeCurrent(false)}>
              关闭
            </GlassCapsule>
            <PrimaryCta
              size="sm"
              onClick={() => {
                inputRef.current?.select();
                try {
                  document.execCommand('copy');
                  setCopied(true);
                } catch {
                  // user can press Ctrl+C
                }
              }}
            >
              {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
              {copied ? '已复制' : '全选复制'}
            </PrimaryCta>
          </div>
        </div>
      </div>
    );
  }

  const { title, message, confirmLabel, cancelLabel, danger } = current.options;
  return (
    <div
      className="fixed inset-0 z-[90] bg-black/75 backdrop-blur-md flex items-center justify-center p-4"
      onClick={() => closeCurrent(false)}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title || '请确认操作'}
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-sm rounded-3xl glass-bar edge-light p-5 space-y-4 shadow-[0_24px_64px_rgba(0,0,0,0.72)]"
      >
        <div className="space-y-1.5">
          <h3 className="text-sm font-semibold text-white">{title || '请确认操作'}</h3>
          <p className="text-xs text-[var(--text-dim)] leading-relaxed whitespace-pre-line">{message}</p>
        </div>
        <div className="flex items-center justify-end gap-2 pt-1">
          <GlassCapsule size="sm" onClick={() => closeCurrent(false)}>
            {cancelLabel || '取消'}
          </GlassCapsule>
          {danger ? (
            <button
              type="button"
              onClick={() => closeCurrent(true)}
              className="px-4 py-1.5 rounded-full text-xs font-semibold bg-[var(--danger)] text-white hover:brightness-110 transition cursor-pointer"
            >
              {confirmLabel || '确认删除'}
            </button>
          ) : (
            <PrimaryCta size="sm" onClick={() => closeCurrent(true)}>
              {confirmLabel || '确认'}
            </PrimaryCta>
          )}
        </div>
      </div>
    </div>
  );
};
