import { Link } from 'react-router-dom';
import { useApp } from '@/state/appStore';
import { useMemoryAccess } from '@/components/PersonalMemory';

export function SiteRepairLink({ group, site }: {
  group: '刮削' | '字幕' | '追更查缺' | '资源嗅探' | '站外网红' | '演员';
  site?: string;
}) {
  const { authUser } = useApp();
  const { enabled } = useMemoryAccess();
  if (!enabled || authUser?.role !== 'admin') return null;
  const params = new URLSearchParams({ tab: 'plugins', sub: 'sites', group });
  if (site && /^[a-z0-9_]{1,40}$/.test(site)) params.set('site', site);
  return <Link to={`/admin?${params}`} onClick={event => event.stopPropagation()}
    className="inline-flex items-center min-h-8 text-xs px-2 rounded-full cursor-pointer text-[var(--ink)] hover:bg-[var(--soft)]">
    修复站点 ›
  </Link>;
}

export function CreatorSourceNotice({ failed, hasItems }: { failed?: string[]; hasItems: boolean }) {
  if (!failed?.length) return null;
  const builtin = failed.filter(k => ['sukebei', 'btdig', 'bt4g'].includes(k));
  return <div className="flex flex-wrap gap-1.5 items-center px-2 text-xs text-[var(--gold)]" role="status">
    <span>{failed.length} 个来源未查完{hasItems ? '，以下结果仍可用。' : '，暂时无法确定有没有新作。'}</span>
    {builtin.length > 0 && <SiteRepairLink group="站外网红" site={builtin.length === 1 ? builtin[0] : undefined}/>}
  </div>;
}
