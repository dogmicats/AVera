import { AlertCircle, ArrowLeft } from 'lucide-react';
import { Component, useLayoutEffect, useRef, type ReactNode } from 'react';

type BoundaryProps = { resetKey: string; onClose: () => void; children: ReactNode };

class HostedPageBoundary extends Component<BoundaryProps, { hasError: boolean }> {
  state = { hasError: false };
  static getDerivedStateFromError() { return { hasError: true }; }

  componentDidUpdate(prevProps: BoundaryProps) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false });
    }
  }

  render() {
    if (!this.state.hasError) return this.props.children;
    return (
      <div role="alert" className="flex min-h-full w-full items-center justify-center bg-[var(--bg-root)] p-6 text-[var(--text-primary)]">
        <div className="w-full max-w-sm rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-6 text-center">
          <div className="mx-auto mb-4 flex h-11 w-11 items-center justify-center rounded-full bg-[var(--soft)] text-[var(--ink)]">
            <AlertCircle className="h-5 w-5" aria-hidden="true" />
          </div>
          <h2 className="text-base font-medium text-[var(--text-primary)]">页面暂时无法显示</h2>
          <p className="mt-2 text-sm text-[var(--text-dim)]">当前页面加载异常，请返回继续浏览。</p>
          <button
            type="button"
            autoFocus
            onClick={this.props.onClose}
            className="mt-5 inline-flex items-center justify-center gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-2.5 text-sm font-medium text-[var(--ink)] transition-opacity hover:opacity-90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink)]"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            返回订阅池
          </button>
        </div>
      </div>
    );
  }
}

export function HostedPage({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const onCloseRef = useRef(onClose);
  const restoreFocusRef = useRef<HTMLElement | null>(null);

  useLayoutEffect(() => { onCloseRef.current = onClose; }, [onClose]);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (!restoreFocusRef.current) {
      const active = document.activeElement;
      if (active instanceof HTMLElement && !dialog.contains(active)) restoreFocusRef.current = active;
    }

    const { documentElement: html, body } = document;
    const prevHtmlOverflow = html.style.overflow;
    const prevBodyOverflow = body.style.overflow;
    html.style.overflow = 'hidden';
    body.style.overflow = 'hidden';

    const handleCancel = (event: Event) => {
      event.preventDefault();
      onCloseRef.current();
    };
    const handleClose = () => {
      if (!dialog.open) onCloseRef.current();
    };

    dialog.addEventListener('cancel', handleCancel);
    dialog.addEventListener('close', handleClose);
    if (dialog.isConnected && !dialog.open && typeof dialog.showModal === 'function') dialog.showModal();

    return () => {
      dialog.removeEventListener('cancel', handleCancel);
      dialog.removeEventListener('close', handleClose);
      if (dialog.open) dialog.close();
      html.style.overflow = prevHtmlOverflow;
      body.style.overflow = prevBodyOverflow;
      const target = restoreFocusRef.current;
      if (target?.isConnected) target.focus({ preventScroll: true });
    };
  }, []);

  return (
    <dialog
      ref={dialogRef}
      tabIndex={-1}
      data-review-page=""
      aria-label={label}
      className="fixed inset-0 m-0 h-full w-full max-h-[none] max-w-none overflow-y-auto overscroll-contain border-0 bg-[var(--bg-root)] p-0 text-[var(--text-primary)] outline-none backdrop:bg-[var(--bg-root)]"
    >
      <HostedPageBoundary resetKey={label} onClose={onClose}>
        {children}
      </HostedPageBoundary>
    </dialog>
  );
}
