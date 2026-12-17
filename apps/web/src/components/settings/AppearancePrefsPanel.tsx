import React, { useState } from 'react';
import { ArrowDown, ArrowUp, GripVertical, RotateCcw, Sparkles } from 'lucide-react';
import {
  CARD_TITLE_FIELD_META,
  DEFAULT_CARD_TITLE_FIELDS,
  formatDisplayTitle,
  MarkBadges,
} from '@/components/media/MarkBadges';
import { THEME_PALETTES } from '@/design/palettes';
import { normalizeHomeModules } from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import type { CardTitleField } from '@/types/amane';

const SAMPLE_PREVIEW_ITEM = {
  id: 1,
  number: 'SSIS-888',
  title: '雨夜重逢的午夜剧场',
  original_title: '雨の夜の再会シアター',
  actors: ['三上悠亚', '河北彩花', '桥本有菜', '枫可怜'],
  release: '2025-11-18',
  release_date: '2025-11-18',
  studio: 'S1 NO.1 STYLE',
  series: '午夜剧场系列',
  marks: ['中字', '破解'],
  score: 9.2,
  my_rating: 5,
};

const DEFAULT_HOME_MODULES = [
  { key: 'hero', label: '电影级动态氛围 Hero 横幅', enabled: true },
  { key: 'continue', label: '继续观看（跨端同步进度）', enabled: true },
  { key: 'libraries', label: '媒体库入口（镜像倒影卡）', enabled: true },
  { key: 'recommend', label: '每日推荐（影片 / 桥段切换）', enabled: true },
  { key: 'rows', label: '分库最新入库横轨', enabled: true },
];

export const AppearancePrefsPanel: React.FC = () => {
  const {
    themeKey,
    setThemeKey,
    cardTitleFields,
    cloudPrefs,
    updateCloudPrefs,
    pushToast,
  } = useApp();

  const [dragField, setDragField] = useState<CardTitleField | null>(null);
  const enabledKeys = normalizeHomeModules(cloudPrefs.home_modules);
  const homeModules = React.useMemo(() => {
    const byKey = new Map(DEFAULT_HOME_MODULES.map((m) => [m.key, m]));
    const ordered: Array<{ key: string; label: string; enabled: boolean }> = [];
    for (const k of enabledKeys) {
      const meta = byKey.get(k);
      if (meta) ordered.push({ ...meta, enabled: true });
    }
    for (const m of DEFAULT_HOME_MODULES) {
      if (!enabledKeys.includes(m.key)) {
        ordered.push({ ...m, enabled: false });
      }
    }
    return ordered;
  }, [enabledKeys]);

  const toggleField = (field: CardTitleField) => {
    const exists = cardTitleFields.includes(field);
    const next = exists
      ? cardTitleFields.filter((f) => f !== field)
      : [...cardTitleFields, field];
    if (next.length === 0) {
      pushToast('至少保留 1 个展示元素（默认兜底显示番号/标题）', 'info');
      return;
    }
    void updateCloudPrefs({ card_title_fields: next });
  };

  const moveField = (field: CardTitleField, dir: -1 | 1) => {
    const idx = cardTitleFields.indexOf(field);
    if (idx < 0) return;
    const target = idx + dir;
    if (target < 0 || target >= cardTitleFields.length) return;
    const next = [...cardTitleFields];
    const [removed] = next.splice(idx, 1);
    next.splice(target, 0, removed);
    void updateCloudPrefs({ card_title_fields: next });
  };

  const handleDropOn = (targetField: CardTitleField) => {
    if (!dragField || dragField === targetField) return;
    const from = cardTitleFields.indexOf(dragField);
    const to = cardTitleFields.indexOf(targetField);
    if (from < 0 || to < 0) return;
    const next = [...cardTitleFields];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    setDragField(null);
    void updateCloudPrefs({ card_title_fields: next });
  };

  const toggleHomeModule = (key: string) => {
    const isEnabled = enabledKeys.includes(key);
    const nextKeys = isEnabled
      ? enabledKeys.filter((k) => k !== key)
      : [...enabledKeys, key];
    if (nextKeys.length === 0) {
      pushToast('首页至少保留 1 个展示模块', 'info');
      return;
    }
    void updateCloudPrefs({ home_modules: nextKeys });
  };

  const moveHomeModule = (idx: number, dir: -1 | 1) => {
    const target = idx + dir;
    if (target < 0 || target >= homeModules.length) return;
    const next = [...homeModules];
    const [item] = next.splice(idx, 1);
    next.splice(target, 0, item);
    const nextKeys = next.filter((m) => m.enabled).map((m) => m.key);
    if (nextKeys.length > 0) {
      void updateCloudPrefs({ home_modules: nextKeys });
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. 卡片展示标题模板 */}
      <section className="glass-card p-4 sm:p-6 space-y-5">
        <SectionHeader
          title="卡片展示标题"
          subtitle="自定义列表卡片标题元素与顺序"
          action={
            <GlassCapsule
              size="sm"
              className="whitespace-nowrap shrink-0"
              onClick={() => {
                void updateCloudPrefs({ card_title_fields: DEFAULT_CARD_TITLE_FIELDS });
                pushToast('已恢复默认模板：番号 + 翻译标题 + 演员', 'accent');
              }}
            >
              <RotateCcw className="w-3.5 h-3.5" /> 恢复默认
            </GlassCapsule>
          }
        />

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* 左侧：启用元素排序 + 可选元素池 */}
          <div className="lg:col-span-8 space-y-4">
            <div className="space-y-2">
              <div className="text-xs font-semibold text-[var(--ink)]">
                已启用元素顺序
              </div>
              <div className="space-y-1.5">
                {cardTitleFields.map((fk, idx) => {
                  const meta = CARD_TITLE_FIELD_META.find((m) => m.key === fk);
                  const label = meta?.label || fk;
                  return (
                    <div
                      key={fk}
                      draggable
                      onDragStart={() => setDragField(fk)}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={() => handleDropOn(fk)}
                      className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-1 sm:flex sm:items-center sm:justify-between sm:gap-3 px-3 sm:px-3.5 py-2.5 rounded-xl bg-white/[0.05] border border-[var(--stroke-hi)] hover:border-[var(--ink)] transition-colors sm:cursor-grab"
                    >
                      <div className="col-start-1 row-start-1 flex items-center gap-2 sm:gap-2.5 min-w-0 sm:shrink-0">
                        <GripVertical aria-hidden="true" className="hidden sm:block w-4 h-4 text-[var(--text-faint)] shrink-0" />
                        <span className="w-5 h-5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] font-bold flex items-center justify-center shrink-0">
                          {idx + 1}
                        </span>
                        <span className="text-xs font-semibold text-white whitespace-nowrap shrink-0">
                          {label}
                        </span>
                      </div>
                      <div className="col-span-2 row-start-2 pl-7 text-[11px] text-[var(--text-faint)] truncate sm:pl-0 sm:flex-1 sm:min-w-0">
                        例：{meta?.sample}
                      </div>
                      <div className="col-start-2 row-start-1 flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          aria-label={`上移${label}`}
                          title="上移"
                          disabled={idx === 0}
                          onClick={() => moveField(fk, -1)}
                          className="p-1.5 sm:p-1 rounded hover:bg-white/10 text-[var(--text-dim)] disabled:opacity-30 cursor-pointer"
                        >
                          <ArrowUp className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label={`下移${label}`}
                          title="下移"
                          disabled={idx === cardTitleFields.length - 1}
                          onClick={() => moveField(fk, 1)}
                          className="p-1.5 sm:p-1 rounded hover:bg-white/10 text-[var(--text-dim)] disabled:opacity-30 cursor-pointer"
                        >
                          <ArrowDown className="w-3.5 h-3.5" />
                        </button>
                        <GlassCapsule size="sm" className="whitespace-nowrap" onClick={() => toggleField(fk)}>
                          移除
                        </GlassCapsule>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2 pt-2 border-t border-[var(--stroke)]">
              <div className="text-xs text-[var(--text-dim)]">可选元素池（点击加入展示）</div>
              <div className="flex flex-wrap gap-2">
                {CARD_TITLE_FIELD_META.map((m) => {
                  const active = cardTitleFields.includes(m.key);
                  return (
                    <GlassCapsule key={m.key} size="sm" active={active} className="whitespace-nowrap" onClick={() => toggleField(m.key)}>
                      {active ? '✓ ' : '+ '}
                      {m.label}
                    </GlassCapsule>
                  );
                })}
              </div>
            </div>
          </div>

          {/* 右侧：实时卡片渲染预览 */}
          <div className="lg:col-span-4 glass-card p-4 space-y-3 border-[var(--stroke-hi)]">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--ink)]">
              <Sparkles className="w-3.5 h-3.5" /> 实时卡片预览
            </div>
            <div className="relative aspect-[116/150] rounded-xl overflow-hidden bg-gradient-to-br from-[var(--soft)] via-[var(--card-hi)] to-[#0B0B0F] border border-[var(--stroke)] p-3 flex flex-col justify-between">
              <MarkBadges marks={SAMPLE_PREVIEW_ITEM.marks} hasChapters size="xs" />
              <div className="flex items-center justify-between text-[11px] font-bold text-white">
                <span>{SAMPLE_PREVIEW_ITEM.number}</span>
                <span className="text-[var(--gold)]">★ {SAMPLE_PREVIEW_ITEM.my_rating}</span>
              </div>
            </div>
            <div className="space-y-1">
              <div className="text-[13px] font-medium text-white leading-snug line-clamp-2">
                {formatDisplayTitle(SAMPLE_PREVIEW_ITEM, cardTitleFields)}
              </div>
              <div className="text-[11px] text-[var(--text-faint)]">
                空元素自动跳过无孤立分隔符 · 多人合演自动截断
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* 2. 主题配色与网格密度 */}
      <section className="glass-card p-6 space-y-5">
        <SectionHeader title="主题配色与列数" />
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
          {THEME_PALETTES.map((p) => {
            const active = p.key === themeKey;
            return (
              <button
                key={p.key}
                type="button"
                onClick={() => {
                  setThemeKey(p.key, true);
                  pushToast(`已切换「${p.name}」宝石主题并同步云端`, 'accent');
                }}
                className={[
                  'p-3 rounded-2xl border text-left transition-all cursor-pointer flex items-center gap-3',
                  active
                    ? 'bg-[rgba(var(--accent-rgb),0.20)] border-[rgba(var(--ink-rgb),0.6)] edge-light edge-light-accent'
                    : 'bg-white/[0.03] border-[var(--stroke)] hover:border-[var(--stroke-hi)]',
                ].join(' ')}
              >
                <span
                  className="w-8 h-8 rounded-full shrink-0 border border-white/25 shadow-lg"
                  style={{ background: `linear-gradient(132deg, ${p.accent}, ${p.accent2})` }}
                />
                <div className="min-w-0">
                  <div className="text-xs font-bold text-white">{p.name}</div>
                  <div className="text-[10px] text-[var(--text-dim)] truncate">{p.hint}</div>
                </div>
              </button>
            );
          })}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-3 border-t border-[var(--stroke)]">
          <div className="space-y-2">
            <div className="text-xs text-[var(--text-dim)]">海报网格列数</div>
            <div className="flex gap-2">
              {[2, 3, 4].map((n) => (
                <GlassCapsule
                  key={n}
                  size="sm"
                  active={(cloudPrefs.grid_columns || 4) === n}
                  onClick={() => void updateCloudPrefs({ grid_columns: n })}
                >
                  {n === 2 ? '宽大' : n === 3 ? '标准' : '紧凑'}
                </GlassCapsule>
              ))}
            </div>
          </div>
          <div className="space-y-2">
            <div className="text-xs text-[var(--text-dim)]">剧照瀑布流列数</div>
            <div className="flex gap-2">
              {[1, 2, 3, 4].map((n) => (
                <GlassCapsule
                  key={n}
                  size="sm"
                  active={(cloudPrefs.still_columns || 3) === n}
                  onClick={() => void updateCloudPrefs({ still_columns: n })}
                >
                  {n} 列
                </GlassCapsule>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* 3. 首页模块排序 */}
      <section className="glass-card p-6 space-y-4">
        <SectionHeader title="首页模块" subtitle="开关或调整首页各版块顺序" />
        <div className="space-y-2">
          {homeModules.map((m, idx) => (
            <div
              key={m.key}
              className="flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]"
            >
              <label className="flex items-center gap-3 text-xs text-white cursor-pointer">
                <input
                  type="checkbox"
                  checked={m.enabled}
                  onChange={() => toggleHomeModule(m.key)}
                  className="accent-[var(--accent)]"
                />
                <span>{m.label || m.key}</span>
              </label>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={idx === 0}
                  onClick={() => moveHomeModule(idx, -1)}
                  className="p-1 rounded hover:bg-white/10 text-[var(--text-dim)] disabled:opacity-30 cursor-pointer"
                >
                  <ArrowUp className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  disabled={idx === homeModules.length - 1}
                  onClick={() => moveHomeModule(idx, 1)}
                  className="p-1 rounded hover:bg-white/10 text-[var(--text-dim)] disabled:opacity-30 cursor-pointer"
                >
                  <ArrowDown className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
};
