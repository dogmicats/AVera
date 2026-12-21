import React from 'react';
import { RefreshCw } from 'lucide-react';

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(err: Error): State {
    const stale = /dynamically imported|module script|loading chunk|preload css/i.test(err?.message ?? '');
    return { hasError: true, message: stale
      ? '页面资源未能加载。请检查网络后刷新，或返回首页。'
      : '当前页面暂时无法显示，请刷新重试，或返回首页打开其他页面。' };
  }

  private handleHashChange = () => {
    if (this.state.hasError) {
      this.setState({ hasError: false, message: '' });
    }
  };

  componentDidMount() {
    window.addEventListener('hashchange', this.handleHashChange);
  }

  componentWillUnmount() {
    window.removeEventListener('hashchange', this.handleHashChange);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-[#0B0B0F] text-[#F4F4F7] flex items-center justify-center p-6">
          <div className="glass-card p-8 max-w-md w-full text-center space-y-4">
            <img src="./app-icon.png" alt="AVera" className="w-12 h-12 rounded-2xl mx-auto" />
            <h2 className="text-lg font-bold text-white">界面遇到了一点小问题</h2>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed break-all">{this.state.message}</p>
            <div className="flex flex-wrap items-center justify-center gap-2.5">
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="inline-flex items-center gap-2 px-5 py-2.5 rounded-full cta-gem text-xs cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" /> 刷新页面
              </button>
              <button
                type="button"
                onClick={() => {
                  this.setState({ hasError: false, message: '' });
                  window.location.hash = '#/';
                }}
                className="inline-flex items-center gap-2 px-4 py-2.5 rounded-full bg-white/[0.08] border border-[var(--stroke)] text-xs text-white/90 hover:bg-white/[0.14] cursor-pointer"
              >
                返回首页
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
