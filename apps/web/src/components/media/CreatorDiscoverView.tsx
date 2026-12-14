import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bell,
  Check,
  Compass,
  Copy,
  ExternalLink,
  Flame,
  Magnet,
  Search,
  Sparkles,
  Wand2,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { copyToClipboard } from '@/utils/clipboard';
import {
  aiExpandCreatorDiscoverV1,
  fetchCreatorDiscoverV1,
  sniffDiscoveredCreatorV1,
  subscribeDiscoveredCreatorV1,
  type CreatorDiscoverProfile,
  type CreatorSniffResponse,
} from '@/api/averaV1';
import {
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

interface CreatorDiscoverViewProps {
  isAdmin: boolean;
  onOpenOwnedCreator?: (creatorId: number) => void;
  externalSearch?: string;
}

const TIER_STYLES: Record<string, string> = {
  殿堂级: 'bg-amber-500/20 text-[var(--gold)] border-amber-400/35',
  顶流热门: 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.45)]',
  口碑精选: 'bg-emerald-500/18 text-emerald-300 border-emerald-400/30',
  风格宝藏: 'bg-sky-500/18 text-sky-300 border-sky-400/30',
};

export const CreatorDiscoverView: React.FC<CreatorDiscoverViewProps> = ({
  isAdmin,
  onOpenOwnedCreator,
  externalSearch = '',
}) => {
  const qc = useQueryClient();
  const { pushToast } = useApp();

  const [category, setCategory] = useState<string>('all');
  const [style, setStyle] = useState<string>('');
  const [onlyUnowned, setOnlyUnowned] = useState<boolean>(false);
  const [localQ, setLocalQ] = useState<string>('');
  const [aiOpen, setAiOpen] = useState<boolean>(false);
  const [aiStyle, setAiStyle] = useState<string>('');
  const [aiRefName, setAiRefName] = useState<string>('');
  const [aiBusy, setAiBusy] = useState<boolean>(false);
  const [busyKey, setBusyKey] = useState<string>('');
  const [sniffModal, setSniffModal] = useState<{
    creatorName: string;
    loading: boolean;
    data: CreatorSniffResponse | null;
    error: string;
  } | null>(null);

  const effectiveQ = (localQ || externalSearch).trim();

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['v1-creator-discover', category, style, effectiveQ, onlyUnowned],
    queryFn: () =>
      fetchCreatorDiscoverV1({
        category,
        style,
        q: effectiveQ,
        only_unowned: onlyUnowned,
      }),
    staleTime: 60_000,
  });

  const items = data?.items ?? [];
  const categories = data?.categories ?? [
    { key: 'all', label: '全部热门' },
    { key: 'onlyfans', label: 'OnlyFans' },
    { key: 'twitter_creator', label: '推特女菩萨' },
    { key: 'cn_selfie', label: '国产网黄自拍' },
    { key: 'cn_studio', label: '热门厂牌' },
  ];
  const styles = data?.styles ?? [];
  const userTaste = data?.user_taste_tags ?? [];

  const handleCopyKeywords = async (c: CreatorDiscoverProfile) => {
    const terms =
      c.search_keywords?.length > 0
        ? c.search_keywords.slice(0, 3).join(' / ')
        : [c.canonical_name, ...(c.aliases || []).slice(0, 2)].join(' / ');
    const ok = await copyToClipboard(terms);
    pushToast(ok ? `已复制搜索关键词：${terms}` : '复制失败，请手动复制', ok ? 'accent' : 'danger');
  };

  const handleSniff = async (c: CreatorDiscoverProfile) => {
    setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: true, data: null, error: '' });
    try {
      const res = await sniffDiscoveredCreatorV1({
        name: c.canonical_name,
        aliases: c.aliases,
        handles: c.handles,
        limit: 20,
      });
      setSniffModal({ creatorName: c.display_name || c.canonical_name, loading: false, data: res, error: '' });
    } catch (e) {
      setSniffModal({
        creatorName: c.display_name || c.canonical_name,
        loading: false,
        data: null,
        error: e instanceof Error ? e.message : '嗅探请求失败',
      });
    }
  };

  const handleSubscribe = async (c: CreatorDiscoverProfile) => {
    const k = `sub-${c.canonical_name}`;
    setBusyKey(k);
    try {
      const res = await subscribeDiscoveredCreatorV1({
        canonical_name: c.canonical_name,
        display_name: c.display_name,
        kind: c.kind,
        platform: c.platform,
        aliases: c.aliases,
        handles: c.handles,
        bio: c.bio,
        subscribed: !c.subscribed,
      });
      pushToast(
        res.subscribed
          ? `已追更「${c.display_name || c.canonical_name}」，新资源入池会自动提醒`
          : `已取消追更「${c.display_name || c.canonical_name}」`,
        res.subscribed ? 'accent' : 'info',
      );
      void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
      void qc.invalidateQueries({ queryKey: ['v1-creator-subscriptions'] });
      void qc.invalidateQueries({ queryKey: ['v1-creators-wall'] });
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '追更操作失败', 'danger');
    } finally {
      setBusyKey('');
    }
  };

  const handleAiExpand = async () => {
    setAiBusy(true);
    try {
      const res = await aiExpandCreatorDiscoverV1({
        style: aiStyle.trim() || style || '',
        reference_name: aiRefName.trim(),
        limit: 8,
      });
      if (!res.ok) {
        pushToast(res.detail || 'AI 拓展推荐暂不可用', 'danger');
      } else if (res.added > 0) {
        pushToast(`AI 新发掘了 ${res.added} 位热门创作者并加入推荐图鉴`, 'accent');
        setAiOpen(false);
        setAiRefName('');
        void qc.invalidateQueries({ queryKey: ['v1-creator-discover'] });
      } else {
        pushToast('当前风格下的热门代表已收录，换个风格或参考人物试试', 'info');
      }
    } catch (e) {
      pushToast(e instanceof Error ? e.message : 'AI 拓展失败', 'danger');
    } finally {
      setAiBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* 顶部口味推荐导览栏 */}
      <div className="glass-card edge-light p-4 md:p-5 space-y-3.5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <Compass className="w-4 h-4 text-[var(--ink)]" />
              <h2 className="text-base md:text-lg font-bold text-white">热门网黄与风格创作者图鉴</h2>
              {data ? (
                <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                  {data.total} 位 · 未收 {data.unowned_total}
                </span>
              ) : null}
            </div>
            <p className="text-xs text-[var(--text-dim)] leading-relaxed">
              先认识风格、代表作和常驻平台，再一键复制搜词、嗅探资源或加入追更——不用再大海捞针。
            </p>
            {userTaste.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 pt-1 text-[11px]">
                <span className="text-[var(--gold)] inline-flex items-center gap-1 font-medium">
                  <Sparkles className="w-3 h-3" /> 结合你的偏好排序：
                </span>
                {userTaste.slice(0, 6).map((t) => (
                  <span
                    key={t}
                    className="px-2 py-0.5 rounded-full bg-amber-500/15 text-[var(--gold)] border border-amber-400/25"
                  >
                    {t}
                  </span>
                ))}
              </div>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                value={localQ}
                onChange={(e) => setLocalQ(e.target.value)}
                placeholder="搜艺名 / 风格 / 代表作…"
                className="w-48 sm:w-56 pl-8 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--accent)]"
              />
            </div>
            {isAdmin ? (
              <PrimaryCta size="sm" onClick={() => setAiOpen((v) => !v)}>
                <Wand2 className="w-3.5 h-3.5" /> AI 拓展更多
              </PrimaryCta>
            ) : null}
          </div>
        </div>

        {/* AI 拓展小面板（折叠式低门槛） */}
        {isAdmin && aiOpen ? (
          <div className="rounded-2xl bg-black/35 border border-[rgba(var(--ink-rgb),0.4)] p-3.5 flex flex-wrap items-center gap-2.5 text-xs">
            <span className="text-white/90 font-medium shrink-0">按风格或相似人物拓展：</span>
            <input
              value={aiStyle}
              onChange={(e) => setAiStyle(e.target.value)}
              placeholder="想看什么风格（如 纯欲反差 / 黑丝剧情 / 露脸自拍）"
              className="flex-1 min-w-[200px] px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <input
              value={aiRefName}
              onChange={(e) => setAiRefName(e.target.value)}
              placeholder="类似某位创作者（可选，如 玩偶姐姐）"
              className="w-52 px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <PrimaryCta size="sm" disabled={aiBusy} onClick={() => void handleAiExpand()}>
              <Sparkles className={`w-3.5 h-3.5 ${aiBusy ? 'animate-spin' : ''}`} />
              {aiBusy ? '发掘中…' : '立即发掘 8 位'}
            </PrimaryCta>
            <button
              type="button"
              onClick={() => setAiOpen(false)}
              className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        ) : null}

        {/* 分类与未收录筛选行 */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {categories.map((cat) => (
              <GlassCapsule
                key={cat.key}
                size="sm"
                active={category === cat.key}
                onClick={() => setCategory(cat.key)}
              >
                {cat.label}
              </GlassCapsule>
            ))}
          </div>
          <GlassCapsule
            size="sm"
            active={onlyUnowned}
            onClick={() => setOnlyUnowned((v) => !v)}
          >
            <Flame className="w-3.5 h-3.5 text-[var(--gold)]" /> 仅看尚未收录
          </GlassCapsule>
        </div>

        {/* 风格标签快捷筛选 */}
        {styles.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="text-[var(--text-faint)] mr-1">风格：</span>
            {style ? (
              <button
                type="button"
                onClick={() => setStyle('')}
                className="px-2.5 py-0.5 rounded-full bg-[var(--accent)] text-[var(--on-accent)] font-semibold inline-flex items-center gap-1 cursor-pointer"
              >
                {style} <X className="w-3 h-3" />
              </button>
            ) : null}
            {styles
              .filter((s) => s !== style)
              .slice(0, 14)
              .map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setStyle(s)}
                  className="px-2.5 py-0.5 rounded-full bg-white/[0.05] hover:bg-white/[0.12] border border-[var(--stroke)] text-white/80 cursor-pointer transition-colors"
                >
                  {s}
                </button>
              ))}
          </div>
        ) : null}
      </div>

      {/* 推荐图鉴卡片墙 */}
      {isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <SkeletonBlock key={i} className="h-60 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <EmptyGlassState
          title="热门网黄图鉴加载失败"
          desc="请检查与服务器的连接状态后重试。"
          action={<PrimaryCta size="sm" onClick={() => void refetch()}>重新加载</PrimaryCta>}
        />
      ) : items.length === 0 ? (
        <EmptyGlassState
          title="当前筛选条件下没有匹配的创作者"
          desc="试试切换风格标签、放宽搜索词，或点击右上角「AI 拓展更多」发掘新面孔。"
          action={
            <GlassCapsule
              size="sm"
              onClick={() => {
                setCategory('all');
                setStyle('');
                setOnlyUnowned(false);
                setLocalQ('');
              }}
            >
              重置筛选
            </GlassCapsule>
          }
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {items.map((c) => {
            const tierCls = TIER_STYLES[c.tier] || 'bg-white/[0.08] text-white/85 border-white/15';
            const subBusy = busyKey === `sub-${c.canonical_name}`;
            const aliasesLine = [
              ...(c.aliases || []).slice(0, 3),
              ...(c.handles || []).slice(0, 2),
            ].filter(Boolean);
            return (
              <div
                key={c.canonical_name}
                className="glass-card p-4 flex flex-col justify-between gap-3.5 hover:border-[rgba(var(--ink-rgb),0.55)] transition-all"
              >
                <div className="space-y-3">
                  {/* 头部：头像 + 艺名/平台/热度 + 库内状态 */}
                  <div className="flex items-start gap-3">
                    <div className="w-12 h-12 rounded-2xl overflow-hidden bg-gradient-to-br from-[rgba(var(--accent-rgb),0.32)] to-white/[0.06] border border-[var(--stroke-hi)] shrink-0 flex items-center justify-center">
                      {c.avatar_url ? (
                        <img
                          src={transport.resolveMediaUrl(c.avatar_url)}
                          alt={c.display_name || c.canonical_name}
                          loading="lazy"
                          className="w-full h-full object-cover object-top"
                        />
                      ) : (
                        <span className="text-base font-extrabold text-[var(--ink)]">
                          {(c.display_name || c.canonical_name).slice(0, 1).toUpperCase()}
                        </span>
                      )}
                    </div>
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <h3 className="text-sm font-bold text-white truncate">
                          {c.display_name || c.canonical_name}
                        </h3>
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${tierCls}`}>
                          {c.tier || '口碑精选'}
                        </span>
                        {c.source === 'ai' ? (
                          <span className="px-1.5 py-0.5 rounded-full text-[10px] bg-fuchsia-500/20 text-fuchsia-200 border border-fuchsia-400/30">
                            AI 发掘
                          </span>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-dim)]">
                        <span className="px-2 py-0.5 rounded-md bg-white/[0.06] text-white/85">
                          {c.platform || '网黄自拍'}
                        </span>
                        {c.owned_count > 0 ? (
                          <span className="px-2 py-0.5 rounded-md bg-emerald-500/18 text-emerald-300 font-medium tabular-nums">
                            库内已收 {c.owned_count} 部
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded-md bg-white/[0.04] text-[var(--text-faint)]">
                            尚未收录
                          </span>
                        )}
                      </div>
                      {aliasesLine.length > 0 ? (
                        <div className="text-[11px] text-[var(--text-faint)] truncate" title={aliasesLine.join(' · ')}>
                          常用名 / 账号：{aliasesLine.join(' · ')}
                        </div>
                      ) : null}
                    </div>
                  </div>

                  {/* 个性化推荐理由 */}
                  {c.match_reason ? (
                    <div className="px-2.5 py-1.5 rounded-xl bg-amber-500/[0.09] border border-amber-400/20 text-[11px] text-[var(--gold)] flex items-center gap-1.5">
                      <Sparkles className="w-3.5 h-3.5 shrink-0" />
                      <span className="truncate">{c.match_reason}</span>
                    </div>
                  ) : null}

                  {/* 人物与风格简介 */}
                  <p className="text-xs text-white/80 leading-relaxed line-clamp-3">
                    {c.bio}
                  </p>

                  {/* 风格标签 + 代表作 */}
                  <div className="space-y-2">
                    {c.style_tags && c.style_tags.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {c.style_tags.map((tg) => (
                          <button
                            key={tg}
                            type="button"
                            onClick={() => setStyle(tg === style ? '' : tg)}
                            className={[
                              'px-2 py-0.5 rounded-full text-[11px] border cursor-pointer transition-colors',
                              tg === style
                                ? 'bg-[var(--accent)] text-[var(--on-accent)] border-transparent font-semibold'
                                : 'bg-white/[0.05] text-white/80 border-[var(--stroke)] hover:bg-white/[0.12]',
                            ].join(' ')}
                          >
                            #{tg}
                          </button>
                        ))}
                      </div>
                    ) : null}
                    {c.signature_works && c.signature_works.length > 0 ? (
                      <div className="text-[11px] text-[var(--text-dim)] leading-relaxed">
                        <span className="text-white/60">代表系列：</span>
                        {c.signature_works.slice(0, 3).join(' · ')}
                      </div>
                    ) : null}
                  </div>
                </div>

                {/* 底部一键行动栏 */}
                <div className="pt-2.5 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <GlassCapsule size="sm" onClick={() => void handleCopyKeywords(c)}>
                      <Copy className="w-3 h-3" /> 复制搜词
                    </GlassCapsule>
                    {isAdmin ? (
                      <>
                        <GlassCapsule size="sm" onClick={() => void handleSniff(c)}>
                          <Magnet className="w-3 h-3 text-[var(--ink)]" /> 嗅探
                        </GlassCapsule>
                        <GlassCapsule
                          size="sm"
                          active={Boolean(c.subscribed)}
                          disabled={subBusy}
                          onClick={() => void handleSubscribe(c)}
                        >
                          {c.subscribed ? <Check className="w-3 h-3" /> : <Bell className="w-3 h-3" />}
                          {c.subscribed ? '已追更' : '追更'}
                        </GlassCapsule>
                      </>
                    ) : null}
                  </div>
                  {c.owned_count > 0 && c.creator_id && onOpenOwnedCreator ? (
                    <button
                      type="button"
                      onClick={() => onOpenOwnedCreator(c.creator_id!)}
                      className="inline-flex items-center gap-1 text-[11px] font-semibold text-[var(--ink)] hover:underline cursor-pointer"
                    >
                      看库内作品 <ExternalLink className="w-3 h-3" />
                    </button>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* 资源嗅探结果弹窗 */}
      {sniffModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setSniffModal(null)}
        >
          <div
            className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-5 space-y-4 max-h-[82vh] flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <Magnet className="w-4 h-4 text-[var(--ink)] shrink-0" />
                <h3 className="text-sm font-bold text-white truncate">
                  自动嗅探 · {sniffModal.creatorName}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSniffModal(null)}
                className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            {sniffModal.loading ? (
              <div className="py-10 text-center text-xs text-[var(--text-dim)]">
                正在按艺名与别名跨源检索磁力与资源…
              </div>
            ) : sniffModal.error ? (
              <div className="py-6 text-center text-xs text-rose-300">{sniffModal.error}</div>
            ) : (sniffModal.data?.items?.length ?? 0) === 0 ? (
              <div className="py-8 text-center space-y-2">
                <div className="text-xs text-white/85">暂未命中公开直连资源</div>
                <div className="text-[11px] text-[var(--text-dim)]">
                  {sniffModal.data?.note || '可先点击「复制搜词」或开启「追更」，待资源源同步后自动入池。'}
                </div>
              </div>
            ) : (
              <div className="overflow-y-auto space-y-2 pr-1">
                {(sniffModal.data?.items ?? []).map((it, idx) => (
                  <div
                    key={`${it.uri}-${idx}`}
                    className="p-3 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-3 text-xs"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="font-medium text-white truncate" title={it.title}>
                        {it.title}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                        {it.size_text ? <span>{it.size_text}</span> : null}
                        {it.source ? <span>{it.source}</span> : null}
                      </div>
                    </div>
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        const ok = await copyToClipboard(it.uri);
                        pushToast(ok ? '已复制链接到剪贴板' : '复制失败', ok ? 'accent' : 'danger');
                      }}
                    >
                      <Copy className="w-3 h-3" /> 复制链接
                    </GlassCapsule>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
};
