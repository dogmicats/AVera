import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, ExternalLink, Lock, Play, Unlock, X } from 'lucide-react';
import { fetchStoryScript } from '@/api/client';
import { formatMs } from '@/adapters/player';
import { STORY_STYLE_OPTIONS } from '@/components/StoryReadings';
import { useApp } from '@/state/appStore';
import { getArtworkAccountScope } from '@/components/media/CardArtwork';
import type { StoryPage } from '@/types/amane';

const PREF_COMPANION_FONT = 'avera.player.story_font_size';

type FontTier = 'sm' | 'md' | 'lg';

const FONT_CLASS: Record<FontTier, string> = {
  sm: 'text-[13px] leading-[1.8]',
  md: 'text-[14.5px] leading-[1.88]',
  lg: 'text-[16px] leading-[1.92]',
};

function povLabel(pov?: string): { text: string; cls: string } | null {
  if (pov === 'female') return { text: '女主视角', cls: 'text-[#F4B2CF] bg-[#FF5E99]/18' };
  if (pov === 'male') return { text: '男主视角', cls: 'text-[#A6D4FF] bg-[#48A8FF]/16' };
  if (pov === 'third') return { text: '第三人称', cls: 'text-[var(--text-dim)] bg-white/[0.07]' };
  return null;
}

function splitParagraphs(raw?: string): string[] {
  return (raw || '')
    .split(/\n+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function findActivePageIndex(pages: StoryPage[], currentMs: number): number {
  if (pages.length === 0) return -1;
  for (let i = 0; i < pages.length; i += 1) {
    const start = Number(pages[i].start_ms || 0);
    const end = Number(pages[i].end_ms || 0);
    if (end > start && currentMs >= start && currentMs < end) {
      return i;
    }
  }
  let fallback = 0;
  for (let i = 0; i < pages.length; i += 1) {
    if (currentMs >= Number(pages[i].start_ms || 0)) {
      fallback = i;
    } else {
      break;
    }
  }
  return fallback;
}

export interface PlayerStoryPaneProps {
  metaId: number;
  currentTimeSec: number;
  onSeek: (sec: number) => void;
  onOpenFullStory: () => void;
  onClose: () => void;
}

export const PlayerStoryPane: React.FC<PlayerStoryPaneProps> = ({
  metaId,
  currentTimeSec,
  onSeek,
  onOpenFullStory,
  onClose,
}) => {
  const { authUser } = useApp();
  const account = getArtworkAccountScope(authUser);
  const [style, setStyle] = useState('ultimate');
  const [autoPreferCached, setAutoPreferCached] = useState(true);
  const [syncFollow, setSyncFollow] = useState(true);
  const [fontTier, setFontTier] = useState<FontTier>(() => {
    try {
      const saved = localStorage.getItem(PREF_COMPANION_FONT);
      if (saved === 'sm' || saved === 'md' || saved === 'lg') return saved;
    } catch {
      // ignore
    }
    return 'md';
  });

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const lastAutoIdxRef = useRef<number>(-1);

  const { data: story, isLoading } = useQuery({
    queryKey: ['player-story-companion', account, metaId, style, autoPreferCached],
    queryFn: () => fetchStoryScript(metaId, style, false, autoPreferCached, { readOnly: true }),
    enabled: metaId > 0,
    retry: false,
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    if (autoPreferCached && story?.ok && story.style && story.style !== style) {
      setStyle(story.style);
    }
  }, [autoPreferCached, story, style]);

  const pages = useMemo(() => (story?.ok && Array.isArray(story.pages) ? story.pages : []), [story]);
  const availableStyles = useMemo(() => {
    const raw = Array.isArray(story?.available_styles) ? story.available_styles : [];
    return STORY_STYLE_OPTIONS.filter((o) => raw.includes(o.id));
  }, [story?.available_styles]);

  const currentMs = Math.max(0, Math.round((Number.isFinite(currentTimeSec) ? currentTimeSec : 0) * 1000));
  const activeIdx = useMemo(() => findActivePageIndex(pages, currentMs), [pages, currentMs]);

  useEffect(() => {
    lastAutoIdxRef.current = -1;
  }, [metaId, style]);

  useEffect(() => {
    if (!syncFollow || activeIdx < 0 || activeIdx === lastAutoIdxRef.current) return;
    lastAutoIdxRef.current = activeIdx;
    const container = scrollRef.current;
    const target = container?.querySelector<HTMLElement>(`[data-companion-ch="${activeIdx}"]`);
    if (container && target) {
      const top = Math.max(0, target.offsetTop - 12);
      container.scrollTo({ top, behavior: 'smooth' });
    }
  }, [syncFollow, activeIdx]);

  const cycleFont = () => {
    const order: FontTier[] = ['sm', 'md', 'lg'];
    const next = order[(order.indexOf(fontTier) + 1) % order.length];
    setFontTier(next);
    try {
      localStorage.setItem(PREF_COMPANION_FONT, next);
    } catch {
      // ignore
    }
  };

  return (
    <div className="flex flex-col flex-1 min-h-0">
      {/* 伴读顶部工具条：同步跟随 / 字号 / 完整版 */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 pb-2.5 border-b border-[var(--stroke)] shrink-0">
        <div className="flex items-center gap-1.5 min-w-0">
          <button
            type="button"
            onClick={() => {
              const next = !syncFollow;
              setSyncFollow(next);
              if (next) lastAutoIdxRef.current = -1;
            }}
            title={syncFollow ? '正在随视频进度自动翻到当前章' : '已暂停自动跟随，点击重新对齐当前画面'}
            className={[
              'inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-medium border transition-colors cursor-pointer whitespace-nowrap',
              syncFollow
                ? 'bg-[rgba(var(--accent-rgb),0.22)] border-[rgba(var(--ink-rgb),0.45)] text-[var(--ink)]'
                : 'bg-white/[0.05] border-white/12 text-white/70 hover:text-white',
            ].join(' ')}
          >
            {syncFollow ? <Lock className="w-3 h-3" /> : <Unlock className="w-3 h-3" />}
            {syncFollow ? '同步跟随' : '自由浏览'}
          </button>

          <button
            type="button"
            onClick={cycleFont}
            title="切换伴读字号"
            className="px-2 py-1 rounded-lg bg-white/[0.05] hover:bg-white/[0.1] border border-white/12 text-[11px] text-white/80 cursor-pointer whitespace-nowrap"
          >
            字号·{fontTier === 'sm' ? '小' : fontTier === 'lg' ? '大' : '中'}
          </button>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={onOpenFullStory}
            title="前往完整视觉小说页（含插画、换视角与重写）"
            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white/[0.05] hover:bg-white/[0.1] border border-white/12 text-[11px] text-white/80 cursor-pointer whitespace-nowrap"
          >
            完整阅读 <ExternalLink className="w-3 h-3" />
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="收起伴读小说"
            className="p-1 rounded-lg bg-white/[0.06] hover:bg-white/15 text-white/75 cursor-pointer md:hidden"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* 已保存文风快速切换 */}
      {availableStyles.length > 1 ? (
        <div className="flex flex-wrap gap-1 pt-2 pb-1 shrink-0">
          {availableStyles.map((opt) => {
            const active = opt.id === (story?.style || style);
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => {
                  setAutoPreferCached(false);
                  setStyle(opt.id);
                }}
                className={[
                  'px-2 py-0.5 rounded-full text-[10.5px] transition-colors cursor-pointer',
                  active
                    ? 'bg-[rgba(var(--accent-rgb),0.26)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.45)]'
                    : 'bg-white/[0.05] text-white/65 hover:text-white border border-transparent',
                ].join(' ')}
              >
                {opt.shortLabel}
              </button>
            );
          })}
        </div>
      ) : null}

      {/* 正文滚动阅读区 */}
      <div
        ref={scrollRef}
        className="flex-1 min-h-0 overflow-y-auto pr-1 pt-3 pb-8 space-y-5 relative"
      >
        {isLoading ? (
          <div className="py-12 text-center text-xs text-white/55">正在加载已保存的视觉小说…</div>
        ) : pages.length === 0 ? (
          <div className="py-10 px-3 text-center space-y-3">
            <div className="mx-auto w-10 h-10 rounded-2xl bg-white/[0.06] flex items-center justify-center text-[var(--ink)]">
              <BookOpen className="w-5 h-5" />
            </div>
            <div className="text-sm font-semibold text-white/90">这部影片还没有保存好的视觉小说</div>
            <p className="text-xs text-white/55 leading-relaxed">
              伴读模式不会在播放时偷偷消耗额度自动写作。你可以先前往视觉小说页生成，写好后回来即可边播边看。
            </p>
            <button
              type="button"
              onClick={onOpenFullStory}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl cta-gem text-xs font-semibold cursor-pointer"
            >
              <BookOpen className="w-3.5 h-3.5" /> 去视觉小说页生成
            </button>
          </div>
        ) : (
          <>
            {/* 轻量书眉 */}
            <div className="space-y-1.5 pb-3 border-b border-white/10">
              <div className="text-base font-bold text-[#FAF6EE] leading-snug">
                {story?.story_title || '视觉小说'}
              </div>
              <div className="flex items-center justify-between text-[11px] text-[#A8A298] tabular-nums">
                <span>
                  共 {pages.length} 章{activeIdx >= 0 ? ` · 当前第 ${activeIdx + 1} 章` : ''}
                </span>
                <span>点时间点可跳播</span>
              </div>
              {story?.epigraph ? (
                <p className="text-xs italic text-[#D5CEC2] leading-relaxed pl-2.5 border-l-2 border-[var(--ink)]/60">
                  {story.epigraph}
                </p>
              ) : null}
            </div>

            {pages.map((pg, idx) => {
              const isCur = idx === activeIdx;
              const pov = povLabel(pg.pov);
              const paras = splitParagraphs(pg.narration);
              const quote = pg.inline_dialogue ? '' : (pg.quote || '').trim();
              return (
                <article
                  key={`${pg.idx}-${idx}`}
                  data-companion-ch={idx}
                  className={[
                    'rounded-2xl p-3.5 space-y-2.5 transition-colors border',
                    isCur
                      ? 'bg-[rgba(var(--accent-rgb),0.10)] border-[rgba(var(--ink-rgb),0.42)]'
                      : 'bg-white/[0.025] border-white/[0.06]',
                  ].join(' ')}
                >
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="font-bold text-[var(--ink)] tabular-nums">
                        第 {idx + 1 < 10 ? `0${idx + 1}` : idx + 1} 章
                      </span>
                      {isCur ? (
                        <span className="px-1.5 py-0.5 rounded-md text-[10px] font-semibold bg-[var(--accent)]/25 text-[var(--ink)]">
                          正在播放
                        </span>
                      ) : null}
                      {pov ? (
                        <span className={`px-1.5 py-0.5 rounded-md text-[10px] ${pov.cls}`}>{pov.text}</span>
                      ) : null}
                      {pg.kind === 'nsfw' && !pg.inline_dialogue ? (
                        <span className="px-1.5 py-0.5 rounded-md text-[10px] text-[#FFD1E3] bg-[#FF4F8B]/20">高潮</span>
                      ) : null}
                    </div>
                    <button
                      type="button"
                      onClick={() => onSeek(Math.max(0, Number(pg.start_ms || 0) / 1000))}
                      title={`跳到第 ${idx + 1} 章画面 (${formatMs(pg.start_ms)})`}
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg bg-white/[0.07] hover:bg-[var(--accent)] hover:text-[var(--on-accent)] text-[10.5px] text-white/85 tabular-nums transition-colors cursor-pointer shrink-0"
                    >
                      <Play className="w-2.5 h-2.5 fill-current" />
                      {formatMs(pg.start_ms)}
                    </button>
                  </div>

                  <h3 className="text-[15px] font-bold text-[#FAF6EE] leading-snug">{pg.title}</h3>

                  <div className="space-y-2.5">
                    {paras.map((para, pi) => (
                      <p key={pi} className={`text-[#ECE7DF] tracking-[0.015em] ${FONT_CLASS[fontTier]}`}>
                        {para}
                      </p>
                    ))}
                  </div>

                  {quote ? (
                    <div className="pl-2.5 py-1 border-l-2 border-[var(--accent)]/70 text-xs italic text-[#F2ECE2]/90">
                      「{quote}」
                    </div>
                  ) : null}
                </article>
              );
            })}
          </>
        )}
      </div>
    </div>
  );
};
