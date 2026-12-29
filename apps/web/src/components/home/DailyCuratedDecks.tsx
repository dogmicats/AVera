import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  BookmarkPlus,
  Check,
  Layers,
  Shuffle,
  X,
} from 'lucide-react';
import { saveDailyDeckV1 } from '@/api/averaV1';
import { transport } from '@/adapters/transport';
import { PosterCard } from '@/components/media/PosterCard';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';
import { useTonight } from '@/components/Tonight';
import type { DailyDeck } from '@/types/amane';

interface DailyCuratedDecksProps {
  decks: DailyDeck[];
  onSaved?: () => void;
}

const BADGE_TONE: Record<string, string> = {
  recent_echo: 'bg-rose-500/25 border-rose-300/40 text-rose-100',
  visual_combo: 'bg-fuchsia-500/25 border-fuchsia-300/35 text-fuchsia-100',
  visual_twin: 'bg-violet-500/25 border-violet-300/35 text-violet-100',
  visual_plot: 'bg-rose-500/25 border-rose-300/35 text-rose-100',
  plot_night: 'bg-amber-500/25 border-amber-300/35 text-amber-100',
  story_cinema: 'bg-sky-500/25 border-sky-300/35 text-sky-100',
  people_universe: 'bg-pink-500/25 border-pink-300/40 text-pink-100',
  actor_spotlight: 'bg-fuchsia-500/25 border-fuchsia-300/40 text-fuchsia-100',
  style_showcase: 'bg-purple-500/25 border-purple-300/35 text-purple-100',
  explore_gem: 'bg-teal-500/25 border-teal-300/35 text-teal-100',
  cloud_gems: 'bg-indigo-500/25 border-indigo-300/35 text-indigo-100',
  birthday: 'bg-pink-500/25 border-pink-300/35 text-pink-100',
  watch_later_ready: 'bg-emerald-500/25 border-emerald-300/35 text-emerald-100',
  high_spec: 'bg-cyan-500/25 border-cyan-300/35 text-cyan-100',
  rewatch: 'bg-amber-500/25 border-amber-300/40 text-amber-100',
  director_gems: 'bg-orange-500/25 border-orange-300/35 text-orange-100',
  era_capsule: 'bg-yellow-500/25 border-yellow-300/35 text-yellow-100',
};

function resolveDeckCovers(deck: DailyDeck): string[] {
  const urls: string[] = [];
  const push = (raw?: string) => {
    const s = (raw || '').trim();
    if (!s) return;
    const resolved = transport.resolveMediaUrl(s);
    if (resolved && !urls.includes(resolved)) urls.push(resolved);
  };
  for (const c of deck.covers ?? []) push(c);
  if (urls.length < 3) {
    for (const item of deck.items ?? []) {
      push(item.poster || item.fanart);
      if (urls.length >= 3) break;
    }
  }
  return urls.slice(0, 3);
}

export const DailyCuratedDecks: React.FC<DailyCuratedDecksProps> = ({ decks, onSaved }) => {
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const tonight = useTonight();
  const [activeDeck, setActiveDeck] = useState<DailyDeck | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [savedIds, setSavedIds] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!activeDeck) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setActiveDeck(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeDeck]);

  if (!decks.length) return null;

  const handleSaveDeck = async (deck: DailyDeck) => {
    if (savingId || transport.isDemoMode()) return;
    setSavingId(deck.id);
    try {
      const res = await saveDailyDeckV1({
        title: deck.title,
        subtitle: deck.subtitle || '',
        save_mode: deck.save_mode || 'auto',
        save_rules: deck.save_rules || {},
        item_ids: (deck.items || []).map((it) => it.id).filter((id) => id > 0),
      });
      setSavedIds((prev) => ({ ...prev, [deck.id]: true }));
      pushToast(
        res.message || (res.auto_updating ? '已存入「我的片单」（新片入库自动更新）' : '已存入「我的片单」'),
        'accent',
      );
      onSaved?.();
    } catch {
      pushToast('保存片单失败，请稍后重试', 'danger');
    } finally {
      setSavingId(null);
    }
  };

  const handleRandomOpen = (deck: DailyDeck) => {
    const items = deck.items || [];
    if (!items.length) return;
    const pick = items[Math.floor(Math.random() * items.length)];
    setActiveDeck(null);
    navigate(`/item/${pick.id}`, { state: { item: pick, list: items } });
  };

  const handleQueueAll = (deck: DailyDeck) => {
    const items = deck.items || [];
    if (!items.length) return;
    let added = 0;
    for (const item of items) {
      if (!tonight.has(item.id)) {
        tonight.add(item.id);
        added += 1;
      }
    }
    pushToast(
      added > 0 ? `已将「${deck.title}」中 ${added} 部加入今晚候选` : '这套片单里的影片都已在今晚候选中',
      'accent',
    );
  };

  return (
    <>
      <div className="mb-5">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5">
          <div className="inline-flex items-center gap-2 text-xs">
            <span className="font-semibold text-white/85">今日片单</span>
            <span className="text-[11px] text-[var(--text-dim)]">按观看记录与剧照特征整理</span>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3.5">
          {decks.map((deck) => {
            const covers = resolveDeckCovers(deck);
            const tone = BADGE_TONE[deck.kind] || 'bg-white/15 border-white/25 text-white';
            const tags = (deck.formula_tags || []).slice(0, 3);
            return (
              <button
                key={deck.id}
                type="button"
                onClick={() => setActiveDeck(deck)}
                className="group relative text-left rounded-2xl overflow-hidden border border-white/[0.10] bg-white/[0.03] hover:border-[var(--ink)]/55 transition-all duration-300 shadow-[0_10px_30px_rgba(0,0,0,0.28)] cursor-pointer flex flex-col"
              >
                {/* 3-image collage mosaic */}
                <div className="relative h-36 sm:h-40 w-full bg-black/40 overflow-hidden">
                  {covers.length >= 3 ? (
                    <div className="grid grid-cols-12 gap-0.5 w-full h-full">
                      <div className="col-span-7 h-full overflow-hidden">
                        <img
                          src={covers[0]}
                          alt=""
                          loading="lazy"
                          className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                        />
                      </div>
                      <div className="col-span-5 grid grid-rows-2 gap-0.5 h-full">
                        <div className="overflow-hidden">
                          <img
                            src={covers[1]}
                            alt=""
                            loading="lazy"
                            className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                          />
                        </div>
                        <div className="overflow-hidden">
                          <img
                            src={covers[2]}
                            alt=""
                            loading="lazy"
                            className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                          />
                        </div>
                      </div>
                    </div>
                  ) : covers[0] ? (
                    <img
                      src={covers[0]}
                      alt=""
                      loading="lazy"
                      className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                    />
                  ) : (
                    <div className="w-full h-full bg-gradient-to-br from-[var(--accent)]/25 via-black/40 to-black/70" />
                  )}

                  <div className="absolute inset-0 bg-gradient-to-t from-black/90 via-black/30 to-black/15 pointer-events-none" />

                  <div className="absolute top-2.5 left-2.5 right-2.5 flex items-center justify-between gap-2">
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium border backdrop-blur-md ${tone}`}>
                      {deck.badge || '精选片单'}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-black/55 border border-white/15 text-white/90 backdrop-blur-md tabular-nums">
                      {deck.count} 部
                    </span>
                  </div>

                  <div className="absolute bottom-2.5 left-3 right-3">
                    <div className="text-[14.5px] font-bold text-white leading-snug line-clamp-2 drop-shadow">
                      {deck.title}
                    </div>
                  </div>
                </div>

                {/* Editorial rationale + compact footer */}
                <div className="px-3.5 py-2.5 flex-1 flex flex-col justify-between gap-2 bg-black/25 border-t border-white/[0.06]">
                  {deck.subtitle ? (
                    <p className="text-xs text-white/75 line-clamp-2 leading-relaxed">
                      {deck.subtitle}
                    </p>
                  ) : null}
                  <div className="flex items-center justify-between gap-2 text-[11px] pt-0.5">
                    <div className="flex flex-wrap items-center gap-1 min-w-0">
                      {tags.map((tag) => (
                        <span
                          key={tag}
                          className="px-1.5 py-0.5 rounded-md bg-white/[0.05] text-[10.5px] text-[var(--text-dim)] truncate max-w-[100px]"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>
                    <span className="shrink-0 text-[11px] font-medium text-[var(--ink)] group-hover:translate-x-0.5 transition-transform">
                      展开片单 ›
                    </span>
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Curated deck detail modal */}
      {activeDeck ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={activeDeck.title}
          className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/70 backdrop-blur-md p-0 sm:p-4"
          onClick={() => setActiveDeck(null)}
        >
          <div
            className="w-full sm:max-w-5xl max-h-[90vh] flex flex-col rounded-t-3xl sm:rounded-3xl bg-[#141019]/95 border border-white/15 shadow-2xl overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="p-4 sm:p-5 border-b border-white/[0.08] flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium border ${BADGE_TONE[activeDeck.kind] || 'bg-white/10 border-white/20 text-white'}`}>
                    {activeDeck.badge || '精选片单'}
                  </span>
                  <span className="text-xs text-[var(--text-dim)] tabular-nums">
                    共 {activeDeck.count} 部
                  </span>
                  {activeDeck.save_mode === 'dynamic' ? (
                    <span className="text-[11px] text-emerald-300/90">· 收藏后可随新片自动更新</span>
                  ) : null}
                </div>
                <h3 className="text-lg sm:text-xl font-bold text-white leading-tight">
                  {activeDeck.title}
                </h3>
                {activeDeck.subtitle ? (
                  <p className="text-xs sm:text-[13px] text-white/80 leading-relaxed">{activeDeck.subtitle}</p>
                ) : null}
                {!!activeDeck.formula_tags?.length && (
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {activeDeck.formula_tags.map((t) => (
                      <span key={t} className="px-2 py-0.5 rounded-full bg-white/[0.06] border border-white/10 text-[11px] text-white/80">
                        {t}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              <button
                type="button"
                aria-label="关闭片单预览"
                onClick={() => setActiveDeck(null)}
                className="p-2 rounded-full bg-white/[0.06] hover:bg-white/[0.14] text-white/80 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="px-4 sm:px-5 py-3 border-b border-white/[0.06] bg-white/[0.02] flex flex-wrap items-center gap-2">
              <PrimaryCta size="sm" onClick={() => handleRandomOpen(activeDeck)}>
                <Shuffle className="w-3.5 h-3.5" /> 随机挑一部开看
              </PrimaryCta>
              <GlassCapsule size="sm" onClick={() => handleQueueAll(activeDeck)}>
                <Layers className="w-3.5 h-3.5" /> 全部加入今晚候选
              </GlassCapsule>
              {!transport.isDemoMode() ? (
                <GlassCapsule
                  size="sm"
                  disabled={savingId === activeDeck.id}
                  onClick={() => void handleSaveDeck(activeDeck)}
                >
                  {savedIds[activeDeck.id] ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-emerald-300" /> 已存入我的片单
                    </>
                  ) : (
                    <>
                      <BookmarkPlus className="w-3.5 h-3.5 text-[var(--ink)]" />
                      {savingId === activeDeck.id ? '保存中…' : '存为我的片单'}
                    </>
                  )}
                </GlassCapsule>
              ) : null}
            </div>

            <div className="p-4 sm:p-5 overflow-y-auto">
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3.5">
                {(activeDeck.items || []).map((item) => (
                  <div key={item.id} className="space-y-1">
                    <PosterCard
                      item={{
                        ...item,
                        reason_text: item.deck_reason || item.reason_text,
                      }}
                      list={activeDeck.items}
                      showReason
                    />
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
};
