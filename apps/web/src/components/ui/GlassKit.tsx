import React from 'react';
import { useApp } from '@/state/appStore';

interface GlassCapsuleProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  active?: boolean;
  dim?: boolean;
  edgeLight?: boolean;
  size?: 'sm' | 'md' | 'lg';
}

export const GlassCapsule: React.FC<GlassCapsuleProps> = ({
  active = false,
  dim = false,
  edgeLight = false,
  size = 'md',
  className = '',
  children,
  ...rest
}) => {
  const pad =
    size === 'sm'
      ? 'px-2.5 py-1 text-xs'
      : size === 'lg'
        ? 'px-4 py-2 text-sm'
        : 'px-3 py-1.5 text-[13px]';
  return (
    <button
      type="button"
      className={[
        'inline-flex items-center justify-center gap-1.5 rounded-full font-medium select-none cursor-pointer',
        'glass-capsule',
        active ? 'glass-capsule-active' : '',
        dim && !active ? 'text-[var(--text-dim)]' : '',
        edgeLight ? (active ? 'edge-light edge-light-accent' : 'edge-light') : '',
        pad,
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {children}
    </button>
  );
};

interface GlassIconButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  active?: boolean;
  round?: boolean;
  edgeLight?: boolean;
}

export const GlassIconButton: React.FC<GlassIconButtonProps> = ({
  active = false,
  round = false,
  edgeLight = true,
  className = '',
  children,
  ...rest
}) => (
  <button
    type="button"
    className={[
      'inline-flex items-center justify-center w-9 h-9 cursor-pointer select-none',
      round ? 'rounded-full' : 'rounded-xl',
      'glass-capsule',
      active ? 'glass-capsule-active' : '',
      edgeLight ? (active ? 'edge-light edge-light-accent' : 'edge-light-subtle edge-light') : '',
      className,
    ]
      .filter(Boolean)
      .join(' ')}
    {...rest}
  >
    {children}
  </button>
);

interface PrimaryCtaProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  size?: 'sm' | 'md' | 'lg';
}

export const PrimaryCta: React.FC<PrimaryCtaProps> = ({
  size = 'md',
  className = '',
  children,
  ...rest
}) => {
  const pad =
    size === 'sm'
      ? 'px-3.5 py-1.5 text-xs'
      : size === 'lg'
        ? 'px-6 py-3 text-sm'
        : 'px-5 py-2.5 text-[13px]';
  return (
    <button
      type="button"
      className={[
        'inline-flex items-center justify-center gap-2 rounded-full cta-gem cursor-pointer select-none',
        pad,
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      {...rest}
    >
      {children}
    </button>
  );
};

export interface AmbientBackdropProps {
  dominant?: string;
  secondary?: string;
  className?: string;
}

/**
 * Dynamic Ambient Glass — 详情页 / 演员页 / 故事模式 / 首页底层动态氛围光
 * 在 #0B0B0F 底层铺 2 团低透明径向柔光色斑 (dominant 16% + secondary 12%)，450ms 平滑切换
 */
export const AmbientBackdrop: React.FC<AmbientBackdropProps> = ({
  dominant,
  secondary,
  className = '',
}) => {
  const { prefs } = useApp();
  if (!prefs.ambientGlow) return null;
  const dom = dominant || 'var(--accent)';
  const sec = secondary || 'var(--accent-2)';
  return (
    <div
      aria-hidden="true"
      className={`pointer-events-none fixed inset-0 overflow-hidden z-0 ${className}`}
    >
      <div
        className="ambient-orb absolute -top-36 -left-24 w-[680px] h-[560px] rounded-full blur-[120px]"
        style={{
          background: `radial-gradient(circle, ${dom} 0%, transparent 70%)`,
          opacity: 0.16,
        }}
      />
      <div
        className="ambient-orb absolute top-[18%] -right-28 w-[620px] h-[520px] rounded-full blur-[130px]"
        style={{
          background: `radial-gradient(circle, ${sec} 0%, transparent 72%)`,
          opacity: 0.12,
        }}
      />
    </div>
  );
};

export const SectionHeader: React.FC<{
  title: string;
  subtitle?: string;
  badge?: string;
  action?: React.ReactNode;
}> = ({ title, subtitle, badge, action }) => (
  <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2.5 mb-4 min-w-0 max-w-full">
    <div className="min-w-[min(100%,11rem)] flex-1">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
        <h2 className="text-lg font-bold tracking-tight text-[var(--text-primary)] break-words sm:whitespace-nowrap">
          {title}
        </h2>
        {badge ? (
          <span className="px-2 py-0.5 text-[11px] font-medium rounded-full bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.26)] whitespace-nowrap shrink-0">
            {badge}
          </span>
        ) : null}
      </div>
      {subtitle ? (
        <p className="text-xs text-[var(--text-dim)] mt-0.5 leading-relaxed break-words">{subtitle}</p>
      ) : null}
    </div>
    {action ? <div className="shrink-0 flex flex-wrap items-center gap-2 max-w-full">{action}</div> : null}
  </div>
);

export const SkeletonBlock: React.FC<{ className?: string }> = ({ className = '' }) => (
  <div className={`glass-shimmer rounded-xl ${className}`} />
);

export const EmptyGlassState: React.FC<{
  icon?: React.ReactNode;
  title: string;
  desc?: string;
  action?: React.ReactNode;
}> = ({ icon, title, desc, action }) => (
  <div className="glass-card p-10 flex flex-col items-center justify-center text-center gap-3 my-4">
    {icon ? (
      <div className="w-12 h-12 rounded-2xl bg-[var(--soft)] text-[var(--ink)] flex items-center justify-center">
        {icon}
      </div>
    ) : null}
    <div className="text-base font-semibold text-[var(--text-primary)]">{title}</div>
    {desc ? <p className="text-xs text-[var(--text-dim)] max-w-md leading-relaxed">{desc}</p> : null}
    {action ? <div className="mt-1">{action}</div> : null}
  </div>
);
