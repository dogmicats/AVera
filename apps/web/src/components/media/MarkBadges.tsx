import React from 'react';
import { HardDrive, Sparkles } from 'lucide-react';
import type { CardTitleField, MediaItem } from '@/types/amane';
export type { CardTitleField };

export const DEFAULT_CARD_TITLE_FIELDS: CardTitleField[] = ['number', 'title', 'actors'];

export const CARD_TITLE_FIELD_META: Array<{ key: CardTitleField; label: string; sample: string }> = [
  { key: 'number', label: '番号', sample: 'SSIS-888' },
  { key: 'title', label: '翻译标题', sample: '雨夜重逢的午夜剧场' },
  { key: 'original_title', label: '原标题', sample: '雨の夜の再会シアター' },
  { key: 'actors', label: '演员', sample: '三上悠亚、河北彩花' },
  { key: 'year', label: '发行年份', sample: '2025' },
  { key: 'release_date', label: '发行日期', sample: '2025-11-18' },
  { key: 'studio', label: '片商/厂牌', sample: 'S1 NO.1 STYLE' },
  { key: 'series', label: '系列', sample: '午夜剧场系列' },
];

/**
 * DESIGN_UI_RULES.md §2.1 唯一公共卡片展示标题格式化函数：
 * - 默认：番号 + 翻译标题 + 演员（未翻译优雅回退原标题）
 * - 三大边界兜底：① 缺项跳过且绝无孤立分隔符 ② 多演员截断为「前2人 等N人」 ③ 全空兜底番号/标题
 * - 绝不修改或回写原数据字段
 */
export function formatDisplayTitle(
  item: Pick<
    MediaItem,
    'number' | 'title' | 'original_title' | 'actors' | 'release' | 'release_date' | 'studio' | 'series'
  >,
  fields: CardTitleField[] = DEFAULT_CARD_TITLE_FIELDS,
  numberShownSeparately = false,
): string {
  const effective = Array.isArray(fields) && fields.length > 0 ? fields : DEFAULT_CARD_TITLE_FIELDS;
  const parts: string[] = [];
  const number = item.number?.trim() || '';

  for (const field of effective) {
    let val = '';
    switch (field) {
      case 'number':
        val = (item.number || '').trim();
        break;
      case 'title':
        val = (item.title || item.original_title || '').trim();
        break;
      case 'original_title':
        val = (item.original_title || item.title || '').trim();
        break;
      case 'actors': {
        const list = (item.actors || []).map((a) => String(a || '').trim()).filter(Boolean);
        if (list.length > 3) {
          val = `${list.slice(0, 2).join('、')} 等${list.length}人`;
        } else if (list.length > 0) {
          val = list.join('、');
        }
        break;
      }
      case 'year': {
        const rel = (item.release_date || item.release || '').trim();
        if (rel.length >= 4) val = rel.slice(0, 4);
        break;
      }
      case 'release_date':
        val = (item.release_date || item.release || '').trim().slice(0, 10);
        break;
      case 'studio':
        val = (item.studio || '').trim();
        break;
      case 'series':
        val = (item.series || '').trim();
        break;
    }
    if ((field === 'title' || field === 'original_title') && number && (numberShownSeparately || effective.includes('number'))
      && val.slice(0, number.length).toLowerCase() === number.toLowerCase()
      && !/^\d/.test(val.slice(number.length))) {
      val = val.slice(number.length).replace(/^[\s·:：/|-]+/, '');
    }
    if (val && !parts.includes(val)) {
      parts.push(val);
    }
  }

  if (parts.length === 0) {
    return (item.number || item.title || item.original_title || '未命名影片').trim();
  }
  return parts.join(' · ');
}

interface MarkBadgesProps {
  /** 100% 消费服务端 compute_marks() 返回的数组，严禁客户端私自靠文件名推导 */
  marks?: string[];
  hasChapters?: boolean;
  isOffline?: boolean;
  size?: 'xs' | 'sm';
  max?: number;
  className?: string;
}

/**
 * DESIGN_UI_RULES.md §2.2 React 端唯一公共标记组件（MarkBadges）
 * 所有列表卡片、详情页、Hero、QuickLook、订阅池均必须复用本组件。
 */
export const MarkBadges: React.FC<MarkBadgesProps> = ({
  marks,
  hasChapters = false,
  isOffline = false,
  size = 'xs',
  max = 4,
  className = '',
}) => {
  const list = Array.isArray(marks) ? marks.filter(Boolean).slice(0, max) : [];
  if (list.length === 0 && !hasChapters && !isOffline) return null;

  const pad = size === 'sm' ? 'px-2 py-0.5 text-[11px] rounded-full' : 'px-1.5 py-0.5 text-[10px] rounded-md';

  const toneForMark = (m: string): string => {
    if (m === '中字' || m === 'CC') {
      return 'bg-[var(--accent)] text-[var(--on-accent)] border border-white/25 shadow-[0_2px_8px_rgba(0,0,0,0.45)] font-semibold';
    }
    if (m === '无码' || m === '流出') {
      return 'bg-black/82 backdrop-blur-md text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.55)] shadow-[0_2px_8px_rgba(0,0,0,0.5)] font-semibold';
    }
    if (m === '破解' || m === 'LTX') {
      return 'bg-black/82 backdrop-blur-md text-amber-300 border border-amber-400/55 shadow-[0_2px_8px_rgba(0,0,0,0.5)] font-semibold';
    }
    return 'bg-black/80 backdrop-blur-md text-white border border-white/25 shadow-[0_2px_8px_rgba(0,0,0,0.45)] font-semibold';
  };

  return (
    <div className={`flex flex-wrap items-center gap-1 ${className}`}>
      {list.map((m) => (
        <span key={m} className={`font-semibold leading-none ${pad} ${toneForMark(m)}`}>
          {m}
        </span>
      ))}
      {hasChapters ? (
        <span
          title="含 AI 剧情章节"
          className={`inline-flex items-center gap-0.5 font-semibold leading-none bg-[var(--soft)]/92 text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.35)] ${pad}`}
        >
          <Sparkles className="w-2.5 h-2.5" />
        </span>
      ) : null}
      {isOffline ? (
        <span
          title="冷盘离线（档案与进度完整保留）"
          className={`inline-flex items-center gap-0.5 font-semibold leading-none bg-zinc-900/85 text-zinc-300 border border-zinc-500/40 ${pad}`}
        >
          <HardDrive className="w-2.5 h-2.5 opacity-60" />
          离线
        </span>
      ) : null}
    </div>
  );
};
