import React, { useEffect, useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { useApp } from '@/state/appStore';
import { GlassIconButton } from '@/components/ui/GlassKit';

/** 留在全局灯箱下方，灯箱开启时把键盘操作交给它。 */
export function GalleryDialog({ title, tools, onClose, children }: {
  title: string;
  tools?: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const { lightbox, bossMode } = useApp();
  const heading = useId();
  const panel = useRef<HTMLDivElement>(null);
  const lastControl = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const previous = document.activeElement;
    panel.current?.focus({ preventScroll: true });
    return () => {
      if (previous instanceof HTMLElement) previous.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    if (!lightbox && lastControl.current?.isConnected) {
      lastControl.current.focus({ preventScroll: true });
    }
  }, [lightbox]);

  useEffect(() => {
    if (lightbox || bossMode) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      e.preventDefault();
      e.stopPropagation();
      onCloseRef.current();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [lightbox, bossMode]);

  return createPortal(
    <div className="fixed inset-0 z-[60] grid place-items-center bg-black/70 backdrop-blur-md p-3 sm:p-6"
      inert={!!lightbox} onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={panel} role="dialog" aria-modal="true" aria-labelledby={heading} tabIndex={-1}
        className="glass-card w-full max-w-3xl max-h-[90dvh] flex flex-col overflow-hidden shadow-2xl outline-none text-white"
        onFocus={e => { lastControl.current = e.target; }}
        onKeyDown={e => {
          if (lightbox || bossMode) return;
          if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            onClose();
            return;
          }
          e.stopPropagation();
          if (e.key !== 'Tab') return;
          const controls = e.currentTarget.querySelectorAll<HTMLElement>(
            'button:enabled, input:enabled, select:enabled, textarea:enabled, summary, a[href], [tabindex="0"]',
          );
          const first = controls[0], last = controls[controls.length - 1];
          if (!first || !last) return;
          if (e.shiftKey && (e.target === first || e.target === panel.current)) {
            e.preventDefault();
            last.focus();
          } else if (!e.shiftKey && e.target === last) {
            e.preventDefault();
            first.focus();
          }
        }}>
        <header className="flex items-center flex-wrap gap-2 sm:gap-4 px-4 py-3 border-b border-[var(--stroke)]">
          <h2 id={heading} className="flex-1 min-w-24 truncate font-bold" title={title}>{title}</h2>
          {tools}
          <GlassIconButton round title="关闭 (Esc)" onClick={onClose}><X className="size-4" /></GlassIconButton>
        </header>
        <div className="overflow-y-auto overscroll-contain p-4 sm:p-5">{children}</div>
      </div>
    </div>, document.body,
  );
}
