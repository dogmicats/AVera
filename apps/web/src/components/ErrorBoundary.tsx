import React from 'react';
import { RefreshCw } from 'lucide-react';

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(err: Error): State {
    return { hasError: true, message: err?.message || '页面渲染出现意外异常' };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-[#0B0B0F] text-[#F4F4F7] flex items-center justify-center p-6">
          <div className="glass-card p-8 max-w-md w-full text-center space-y-4">
            <img src="./app-icon.png" alt="Amane" className="w-12 h-12 rounded-2xl mx-auto" />
            <h2 className="text-lg font-bold text-white">界面遇到了一点小问题</h2>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed break-all">{this.state.message}</p>
            <button
              type="button"
              onClick={() => {
                this.setState({ hasError: false, message: '' });
                window.location.hash = '#/';
              }}
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-full cta-gem text-xs cursor-pointer"
            >
              <RefreshCw className="w-3.5 h-3.5" /> 返回首页重试
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
