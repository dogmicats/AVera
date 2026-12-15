import React, { useEffect, useRef, useState } from 'react';
import { Check, Ellipsis, Eye, Heart, Play, Plus, Search } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useTonight } from '@/components/Tonight';
import { useApp } from '@/state/appStore';
import type { MediaItem } from '@/types/amane';

type Props = {
  item: MediaItem;
  list?: MediaItem[];
  hovered: boolean;
  onQuickFav?: (item: MediaItem) => void;
};

export function QuickActions({ item, list, hovered, onQuickFav }: Props) {
  const navigate = useNavigate();
  const { openQuickLook } = useApp();
  const tonight = useTonight();
  const picked = tonight.has(item.id);
  const [menu, setMenu] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!menu) return;
    const close = (e: Event) => { if (!root.current?.contains(e.target as Node)) setMenu(false); };
    const escape = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      setMenu(false);
      trigger.current?.focus();
    };
    window.addEventListener('pointerdown', close, true);
    window.addEventListener('focusin', close);
    window.addEventListener('keydown', escape, true);
    return () => {
      window.removeEventListener('pointerdown', close, true);
      window.removeEventListener('focusin', close);
      window.removeEventListener('keydown', escape, true);
    };
  }, [menu]);

  const find = item.source_count === 0 || item.is_online === false;
  const circle = 'size-8 flex items-center justify-center rounded-full cursor-pointer bg-[var(--bg-root)]/85 text-[var(--text-primary)] border border-[var(--stroke-hi)] backdrop-blur-md hover:text-[var(--ink)]';
  const action = 'flex items-center gap-2 px-2.5 py-2 text-xs w-full rounded-lg hover:bg-[var(--soft)] focus-visible:bg-[var(--soft)] cursor-pointer';
  return (
    <div ref={root} onClick={(e) => e.stopPropagation()}
      className={`absolute right-1.5 top-1.5 z-20 flex justify-end gap-1 transition-opacity focus-within:opacity-100 focus-within:pointer-events-auto [@media(hover:none)]:opacity-100 [@media(hover:none)]:pointer-events-auto ${hovered || menu || picked ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}>
      {tonight.available && (
        <button type="button" title={picked ? '移出今晚候选' : '加入今晚候选'}
          aria-label={picked ? '移出今晚候选' : '加入今晚候选'} aria-pressed={picked}
          onClick={() => tonight.toggle(item.id)}
          className={`${circle} ${picked ? '!bg-[var(--accent)] !text-[var(--on-accent)]' : ''}`}>
          {picked ? <Check className="size-4" /> : <Plus className="size-4" />}
        </button>
      )}
      <button ref={trigger} type="button" title="快捷操作" aria-expanded={menu}
        className={`${circle} ${picked && !hovered && !menu ? '[@media(hover:hover)]:opacity-0 focus-visible:opacity-100' : ''}`}
        onClick={() => setMenu(!menu)}>
        <Ellipsis className="size-4" />
      </button>
      {menu && (
        <div className="absolute top-full mt-1 right-0 min-w-24 rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-root)]/95 backdrop-blur-xl p-1 shadow-xl" onClick={() => setMenu(false)}>
          <button type="button" className={action} onClick={() => navigate(find ? `/item/${item.id}?tab=files` : `/play/${item.id}`)}>
            {find ? <><Search className="size-3.5" />找片源</> : <><Play className="size-3.5" />播放</>}
          </button>
          <button type="button" className={action} title="空格预览" onClick={() => openQuickLook(item, list)}>
            <Eye className="size-3.5" />速览
          </button>
          {onQuickFav && <button type="button" className={action} title="收藏 (F)" onClick={() => onQuickFav(item)}>
            <Heart className={`size-3.5 ${item.favorite ? 'fill-[var(--accent)]' : ''}`} />{item.favorite ? '已收藏' : '收藏'}
          </button>}
        </div>
      )}
    </div>
  );
}
