import React from 'react';
import {
  BookOpen,
  Check,
  Download,
  ExternalLink,
  Film,
  History,
  Play,
  RefreshCw,
  X,
} from 'lucide-react';
import { formatMs } from '@/adapters/player';
import {
  READER_FONT_SIZES,
  READER_THEMES,
  toChineseChapterNum,
  type ReaderClipMode,
  type ReaderLineHeight,
  type ReaderPrefs,
  type ReaderThemeId,
  type ReaderThemeSpec,
} from '@/utils/readerPrefs';
import type { StoryPage } from '@/types/amane';

/* =========================================================================
 * 1. Aa 阅读排版与纸张氛围浮层（仿 Apple Books / 微信读书）
 * ========================================================================= */
export const ReaderSettingsPopover: React.FC<{
  prefs: ReaderPrefs;
  theme: ReaderThemeSpec;
  hasClips: boolean;
  isBookMode: boolean;
  onChange: (patch: Partial<ReaderPrefs>) => void;
  onClose: () => void;
}> = ({
  prefs,
  theme,
  hasClips,
  isBookMode,
  onChange,
  onClose,
}) => {
  const sizeIdx = READER_FONT_SIZES.indexOf(prefs.fontSize);
  const canSmaller = sizeIdx > 0;
  const canLarger = sizeIdx >= 0 && sizeIdx < READER_FONT_SIZES.length - 1;

  const segBtn = (active: boolean) =>
    ({
      backgroundColor: active
        ? theme.isLight
          ? 'rgba(168, 59, 100, 0.12)'
          : 'rgba(217, 83, 130, 0.22)'
        : theme.surfaceBg,
      color: active ? theme.accentColor : theme.mutedColor,
      borderColor: active ? theme.accentColor : 'transparent',
    }) as React.CSSProperties;

  return (
    <div
      className="fixed inset-x-0 bottom-0 sm:inset-x-auto sm:bottom-auto sm:absolute sm:right-0 sm:mt-2.5 sm:w-[320px] rounded-t-3xl sm:rounded-2xl px-5 pt-5 pb-8 sm:p-4 shadow-2xl z-50 space-y-4 max-h-[82dvh] overflow-y-auto"
      style={{
        backgroundColor: theme.popoverBg,
        border: `1px solid ${theme.border}`,
        color: theme.titleColor,
      }}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold tracking-wide" style={{ color: theme.titleColor }}>
          阅读排版
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭排版设置"
          className="p-1 rounded-lg cursor-pointer transition-opacity opacity-65 hover:opacity-100"
          style={{ color: theme.mutedColor }}
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* 纸张氛围（4 档护眼配色） */}
      <div className="space-y-2">
        <div className="text-[11px]" style={{ color: theme.faintColor }}>
          纸张氛围
        </div>
        <div className="grid grid-cols-4 gap-2">
          {(Object.keys(READER_THEMES) as ReaderThemeId[]).map((tid) => {
            const spec = READER_THEMES[tid];
            const active = prefs.theme === tid;
            return (
              <button
                key={tid}
                type="button"
                onClick={() => onChange({ theme: tid })}
                className="flex flex-col items-center gap-1.5 py-2 rounded-xl cursor-pointer transition-transform active:scale-95"
                style={{
                  backgroundColor: active ? theme.surfaceHover : 'transparent',
                }}
              >
                <span
                  className="w-8 h-8 rounded-full flex items-center justify-center transition-all"
                  style={{
                    backgroundColor: spec.swatchBg,
                    border: active ? `2px solid ${theme.accentColor}` : `1px solid ${spec.swatchBorder}`,
                    boxShadow: active ? `0 0 0 2px ${theme.accentColor}33` : undefined,
                  }}
                >
                  {active ? (
                    <Check
                      className="w-3.5 h-3.5"
                      style={{ color: spec.isLight ? spec.accentColor : '#F7F3EB' }}
                    />
                  ) : null}
                </span>
                <span
                  className="text-[10.5px]"
                  style={{ color: active ? theme.titleColor : theme.mutedColor }}
                >
                  {spec.label}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* 字号步进 + 字体切换 */}
      <div className="grid grid-cols-2 gap-2.5">
        <div className="space-y-1.5">
          <div className="text-[11px]" style={{ color: theme.faintColor }}>
            字号
          </div>
          <div
            className="flex items-center justify-between rounded-xl p-1"
            style={{ backgroundColor: theme.surfaceBg }}
          >
            <button
              type="button"
              disabled={!canSmaller}
              onClick={() => canSmaller && onChange({ fontSize: READER_FONT_SIZES[sizeIdx - 1] })}
              className="w-8 h-7 rounded-lg text-xs font-semibold disabled:opacity-30 cursor-pointer"
              style={{ color: theme.titleColor }}
            >
              A-
            </button>
            <span className="text-xs font-mono tabular-nums" style={{ color: theme.mutedColor }}>
              {prefs.fontSize}
            </span>
            <button
              type="button"
              disabled={!canLarger}
              onClick={() => canLarger && onChange({ fontSize: READER_FONT_SIZES[sizeIdx + 1] })}
              className="w-8 h-7 rounded-lg text-xs font-semibold disabled:opacity-30 cursor-pointer"
              style={{ color: theme.titleColor }}
            >
              A+
            </button>
          </div>
        </div>

        <div className="space-y-1.5">
          <div className="text-[11px]" style={{ color: theme.faintColor }}>
            字体
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <button
              type="button"
              onClick={() => onChange({ font: 'serif' })}
              className="h-9 rounded-xl text-xs font-medium border cursor-pointer book-serif transition-colors"
              style={segBtn(prefs.font === 'serif')}
            >
              宋体
            </button>
            <button
              type="button"
              onClick={() => onChange({ font: 'sans' })}
              className="h-9 rounded-xl text-xs font-medium border cursor-pointer transition-colors"
              style={segBtn(prefs.font === 'sans')}
            >
              黑体
            </button>
          </div>
        </div>
      </div>

      {/* 行距与栏宽 */}
      <div className="grid grid-cols-2 gap-2.5">
        <div className="space-y-1.5">
          <div className="text-[11px]" style={{ color: theme.faintColor }}>
            行距
          </div>
          <div className="grid grid-cols-3 gap-1">
            {([
              { id: 'compact', label: '紧' },
              { id: 'normal', label: '适中' },
              { id: 'relaxed', label: '宽' },
            ] as Array<{ id: ReaderLineHeight; label: string }>).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => onChange({ lineHeight: opt.id })}
                className="h-8 rounded-lg text-[11px] font-medium border cursor-pointer transition-colors"
                style={segBtn(prefs.lineHeight === opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-1.5">
          <div className="text-[11px]" style={{ color: theme.faintColor }}>
            页宽
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <button
              type="button"
              onClick={() => onChange({ width: 'focused' })}
              className="h-8 rounded-lg text-[11px] font-medium border cursor-pointer transition-colors"
              style={segBtn(prefs.width === 'focused')}
            >
              聚焦
            </button>
            <button
              type="button"
              onClick={() => onChange({ width: 'wide' })}
              className="h-8 rounded-lg text-[11px] font-medium border cursor-pointer transition-colors"
              style={segBtn(prefs.width === 'wide')}
            >
              舒展
            </button>
          </div>
        </div>
      </div>

      {/* 细节开关（剧场对开 / 杂志环绕 / 顶图画廊 / 首行缩进 / 三档高清短动图） */}
      <div className="pt-2 space-y-2.5" style={{ borderTop: `1px solid ${theme.border}` }}>
        {isBookMode ? (
          <div className="space-y-1.5">
            <div className="text-[11px]" style={{ color: theme.faintColor }}>
              桌面版式
            </div>
            <div className="grid grid-cols-3 gap-1">
              {(
                [
                  { id: 'cinema', label: '剧场对开' },
                  { id: 'magazine', label: '杂志环绕' },
                  { id: 'gallery', label: '顶图画廊' },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => onChange({ layout: opt.id })}
                  className="py-1.5 rounded-lg text-[11px] font-medium border cursor-pointer transition-colors"
                  style={segBtn(prefs.layout === opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>
        ) : null}

        <div className="flex items-center justify-between gap-2 text-xs">
          <span style={{ color: theme.mutedColor }}>段落首行缩进</span>
          <button
            type="button"
            onClick={() => onChange({ indent: !prefs.indent })}
            className="px-2.5 py-1 rounded-lg text-[11px] border cursor-pointer"
            style={segBtn(prefs.indent)}
          >
            {prefs.indent ? '已开启' : '已关闭'}
          </button>
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5" style={{ color: theme.mutedColor }}>
              <Film className="w-3.5 h-3.5" /> 高清短动图
            </span>
            <span className="text-[10.5px]" style={{ color: theme.faintColor }}>
              {hasClips ? '无声 MP4' : '仅本地片源生效'}
            </span>
          </div>
          <div className="grid grid-cols-3 gap-1">
            {([
              { id: 'off', label: '静帧纯享' },
              { id: 'curated', label: '精选呼吸' },
              { id: 'chapter', label: '每章主图' },
            ] as Array<{ id: ReaderClipMode; label: string }>).map((m) => (
              <button
                key={m.id}
                type="button"
                onClick={() => onChange({ clipMode: m.id })}
                className="py-1.5 rounded-lg text-[11px] border cursor-pointer transition-colors"
                style={segBtn(prefs.clipMode === m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>
          {!hasClips ? (
            <p className="text-[10.5px] leading-relaxed" style={{ color: theme.faintColor }}>
              当前影片位于云盘挂载或暂不可本地截帧，设置已保存并将自动应用于本地片库书籍。
            </p>
          ) : null}
        </div>
      </div>
    </div>
  );
};

/* =========================================================================
 * 2. 书房「更多 ⋯」菜单（收纳文风切换 / 稿件对比 / 重写 / 导出 / 原片）
 * ========================================================================= */
export const ReaderMoreMenu: React.FC<{
  theme: ReaderThemeSpec;
  visibleStyleOptions: Array<{ id: string; label: string; shortLabel: string; desc: string }>;
  effectiveStyle: string;
  cachedStyles: string[];
  canGenerateStory: boolean;
  hasPrevious: boolean;
  previous: boolean;
  confirmRegen: boolean;
  isFetching: boolean;
  isExporting: boolean;
  canExport: boolean;
  switching: number;
  metaId: number;
  onPickStyle: (id: string) => void;
  onTogglePrevious: () => void;
  onRegenClick: () => void;
  onExport: (fmt: 'html' | 'md' | 'txt') => void;
  onOpenDetail: () => void;
  onOpenPlay: () => void;
  onOpenBookshelf: () => void;
  onClose: () => void;
}> = ({
  theme,
  visibleStyleOptions,
  effectiveStyle,
  cachedStyles,
  canGenerateStory,
  hasPrevious,
  previous,
  confirmRegen,
  isFetching,
  isExporting,
  canExport,
  switching,
  metaId,
  onPickStyle,
  onTogglePrevious,
  onRegenClick,
  onExport,
  onOpenDetail,
  onOpenPlay,
  onOpenBookshelf,
  onClose,
}) => {
  return (
    <div
      className="fixed inset-x-0 bottom-0 sm:inset-x-auto sm:bottom-auto sm:absolute sm:right-0 sm:mt-2.5 sm:w-[300px] max-h-[82dvh] overflow-y-auto rounded-t-3xl sm:rounded-2xl px-4 pt-4 pb-8 sm:p-3 shadow-2xl z-50 space-y-3"
      style={{
        backgroundColor: theme.popoverBg,
        border: `1px solid ${theme.border}`,
        color: theme.titleColor,
      }}
      onClick={(e) => e.stopPropagation()}
    >
      {/* 文风版本 */}
      {visibleStyleOptions.length > 0 ? (
        <div className="space-y-1">
          <div className="px-2.5 py-1 text-[11px] font-medium" style={{ color: theme.faintColor }}>
            叙事文风
          </div>
          {visibleStyleOptions.map((opt) => {
            const active = opt.id === effectiveStyle;
            const cached = cachedStyles.includes(opt.id);
            return (
              <button
                key={opt.id}
                type="button"
                disabled={switching > 0 || isFetching}
                onClick={() => {
                  onPickStyle(opt.id);
                  onClose();
                }}
                className="w-full px-2.5 py-2 rounded-xl text-left transition-colors cursor-pointer flex items-start justify-between gap-2 disabled:opacity-50"
                style={{
                  backgroundColor: active
                    ? theme.isLight
                      ? 'rgba(168, 59, 100, 0.11)'
                      : 'rgba(217, 83, 130, 0.18)'
                    : 'transparent',
                }}
              >
                <div className="min-w-0">
                  <div className="text-xs font-semibold flex items-center gap-1.5" style={{ color: theme.titleColor }}>
                    <span>{opt.label}</span>
                    {cached ? (
                      <span className="text-[10px] font-normal" style={{ color: theme.goldColor }}>
                        已保存
                      </span>
                    ) : null}
                  </div>
                  <div className="text-[10.5px] mt-0.5 leading-snug" style={{ color: theme.mutedColor }}>
                    {opt.desc}
                  </div>
                </div>
                {active ? (
                  <Check className="w-3.5 h-3.5 shrink-0 mt-0.5" style={{ color: theme.accentColor }} />
                ) : !cached ? (
                  <span className="text-[11px] shrink-0 mt-0.5" style={{ color: theme.accentColor }}>
                    写这版
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>
      ) : null}

      {/* 稿件操作：对照上一稿 / 重写 */}
      {hasPrevious || (canGenerateStory && !previous) ? (
        <div className="pt-2 space-y-1" style={{ borderTop: `1px solid ${theme.border}` }}>
          <div className="px-2.5 py-1 text-[11px] font-medium" style={{ color: theme.faintColor }}>
            稿件版本
          </div>
          {hasPrevious ? (
            <button
              type="button"
              disabled={isFetching}
              onClick={() => {
                onTogglePrevious();
                onClose();
              }}
              className="w-full px-2.5 py-2 rounded-xl text-left text-xs flex items-center gap-2 cursor-pointer transition-colors disabled:opacity-45"
              style={{ color: theme.titleColor }}
            >
              <History className="w-3.5 h-3.5" style={{ color: theme.accentColor }} />
              <span>{previous ? '回到当前稿' : '对照读上一稿'}</span>
            </button>
          ) : null}
          {canGenerateStory && !previous ? (
            <button
              type="button"
              disabled={isFetching}
              onClick={onRegenClick}
              className="w-full px-2.5 py-2 rounded-xl text-left text-xs flex items-center justify-between gap-2 cursor-pointer transition-colors disabled:opacity-45"
              style={{
                backgroundColor: confirmRegen
                  ? theme.isLight
                    ? 'rgba(168, 59, 100, 0.12)'
                    : 'rgba(217, 83, 130, 0.2)'
                  : 'transparent',
                color: confirmRegen ? theme.accentColor : theme.titleColor,
              }}
            >
              <span className="inline-flex items-center gap-2">
                <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? 'animate-spin' : ''}`} />
                {confirmRegen ? '再点一次确认重写新稿' : '重写这一版'}
              </span>
            </button>
          ) : null}
        </div>
      ) : null}

      {/* 导出本书 */}
      {canExport ? (
        <div className="pt-2 space-y-1" style={{ borderTop: `1px solid ${theme.border}` }}>
          <div className="px-2.5 py-1 text-[11px] font-medium flex items-center gap-1.5" style={{ color: theme.faintColor }}>
            <Download className="w-3 h-3" /> {isExporting ? '正在导出…' : '导出本书'}
          </div>
          {([
            { fmt: 'html', label: '图文离线网页 (.html)' },
            { fmt: 'md', label: 'Markdown (.md)' },
            { fmt: 'txt', label: '纯文本 (.txt)' },
          ] as const).map((o) => (
            <button
              key={o.fmt}
              type="button"
              disabled={isExporting || switching > 0}
              onClick={() => {
                onExport(o.fmt);
                onClose();
              }}
              className="w-full px-2.5 py-2 rounded-xl text-left text-xs cursor-pointer transition-opacity hover:opacity-100 opacity-85 disabled:opacity-40"
              style={{ color: theme.titleColor }}
            >
              {o.label}
            </button>
          ))}
        </div>
      ) : null}

      {/* 关联去处 */}
      <div className="pt-2 space-y-1" style={{ borderTop: `1px solid ${theme.border}` }}>
        {metaId > 0 ? (
          <>
            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenPlay();
              }}
              className="w-full px-2.5 py-2 rounded-xl text-left text-xs flex items-center gap-2 cursor-pointer opacity-85 hover:opacity-100"
              style={{ color: theme.titleColor }}
            >
              <Play className="w-3.5 h-3.5 fill-current" style={{ color: theme.accentColor }} />
              播放原片
            </button>
            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenDetail();
              }}
              className="w-full px-2.5 py-2 rounded-xl text-left text-xs flex items-center gap-2 cursor-pointer opacity-85 hover:opacity-100"
              style={{ color: theme.titleColor }}
            >
              <ExternalLink className="w-3.5 h-3.5" style={{ color: theme.mutedColor }} />
              查看原片详情
            </button>
          </>
        ) : null}
        <button
          type="button"
          onClick={() => {
            onClose();
            onOpenBookshelf();
          }}
          className="w-full px-2.5 py-2 rounded-xl text-left text-xs flex items-center gap-2 cursor-pointer opacity-85 hover:opacity-100"
          style={{ color: theme.titleColor }}
        >
          <BookOpen className="w-3.5 h-3.5" style={{ color: theme.goldColor }} />
          返回故事书架
        </button>
      </div>
    </div>
  );
};

/* =========================================================================
 * 3. 右侧滑出书房目录抽屉（Apple Books / 微信读书质感）
 * ========================================================================= */
export const ReaderTocDrawer: React.FC<{
  open: boolean;
  theme: ReaderThemeSpec;
  title: string;
  number?: string;
  pages: StoryPage[];
  curIdx: number;
  povLabel: (pov?: string) => string;
  onJump: (idx: number) => void;
  onClose: () => void;
}> = ({ open, theme, title, number, pages, curIdx, povLabel, onJump, onClose }) => {
  if (!open) return null;
  const pct = pages.length > 0 ? Math.round(((curIdx + 1) / pages.length) * 100) : 0;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/55 backdrop-blur-sm flex justify-end"
      onClick={onClose}
    >
      <aside
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[360px] h-full flex flex-col shadow-2xl"
        style={{
          backgroundColor: theme.popoverBg,
          borderLeft: `1px solid ${theme.border}`,
          color: theme.titleColor,
        }}
      >
        {/* 抽屉顶部书名与阅读进度 */}
        <div className="px-6 pt-6 pb-4 space-y-3" style={{ borderBottom: `1px solid ${theme.border}` }}>
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <div className="text-[11px] font-mono" style={{ color: theme.faintColor }}>
                目录 · 共 {pages.length} 章{number ? ` · ${number}` : ''}
              </div>
              <h3 className="book-serif text-base font-semibold line-clamp-2 leading-snug" style={{ color: theme.titleColor }}>
                《{title}》
              </h3>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭目录"
              className="p-1.5 rounded-lg cursor-pointer opacity-65 hover:opacity-100 shrink-0"
              style={{ color: theme.mutedColor }}
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[11px] tabular-nums" style={{ color: theme.mutedColor }}>
              <span>当前读至第 {curIdx + 1} 章</span>
              <span>{pct}%</span>
            </div>
            <div className="h-[2px] w-full rounded-full overflow-hidden" style={{ backgroundColor: theme.border }}>
              <div
                className="h-full rounded-full transition-all duration-300"
                style={{ width: `${pct}%`, backgroundColor: theme.accentColor }}
              />
            </div>
          </div>
        </div>

        {/* 章节列表 */}
        <nav className="flex-1 overflow-y-auto px-4 py-3 space-y-1">
          {pages.map((pg, idx) => {
            const active = idx === curIdx;
            const read = idx < curIdx;
            const pv = povLabel(pg.pov);
            return (
              <button
                key={pg.idx}
                type="button"
                onClick={() => onJump(idx)}
                className="w-full px-3.5 py-3 rounded-xl text-left flex items-start gap-3 cursor-pointer transition-colors"
                style={{
                  backgroundColor: active
                    ? theme.isLight
                      ? 'rgba(168, 59, 100, 0.10)'
                      : 'rgba(217, 83, 130, 0.16)'
                    : 'transparent',
                }}
              >
                <span
                  className="book-serif text-xs shrink-0 pt-0.5 tabular-nums w-11"
                  style={{
                    color: active ? theme.accentColor : read ? theme.faintColor : theme.goldColor,
                  }}
                >
                  第{toChineseChapterNum(idx + 1)}章
                </span>
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div
                    className={`text-[13px] leading-snug line-clamp-2 ${active ? 'font-semibold' : ''}`}
                    style={{
                      color: active ? theme.titleColor : read ? theme.mutedColor : theme.bodyColor,
                    }}
                  >
                    {pg.title}
                  </div>
                  <div className="flex items-center gap-2 text-[10.5px] tabular-nums" style={{ color: theme.faintColor }}>
                    <span>{formatMs(pg.start_ms)}</span>
                    {pv ? <span>· {pv}</span> : null}
                    {active ? <span style={{ color: theme.accentColor }}>· 正在读</span> : null}
                  </div>
                </div>
              </button>
            );
          })}
        </nav>
      </aside>
    </div>
  );
};
