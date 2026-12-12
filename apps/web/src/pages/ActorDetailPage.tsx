import React, { useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Calendar,
  ExternalLink,
  Heart,
  Image as ImageIcon,
  Radar,
  RefreshCw,
  Shirt,
  Sparkles,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchActorStillsV1 } from '@/api/averaV1';
import {
  fetchActorCoActors,
  fetchActorContrastBox,
  fetchActorDetail,
  fetchActorMedia,
  fetchActorSns,
  fetchActorWardrobe,
  toggleActorFavorite,
  toggleRadarFollow,
} from '@/api/client';
import { useApp } from '@/state/appStore';
import {
  AmbientBackdrop,
  GlassCapsule,
  GlassIconButton,
  SectionHeader,
  SkeletonBlock,
} from '@/components/ui/GlassKit';
import { PosterCard } from '@/components/media/PosterCard';

export const ActorDetailPage: React.FC = () => {
  const { id } = useParams();
  const actorId = Number(id || 0);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useApp();

  const [flippedIds, setFlippedIds] = useState<Record<string, boolean>>({});
  const [refreshSeed, setRefreshSeed] = useState(0);
  const [stillsSeed, setStillsSeed] = useState(0);

  const { data: actor, isLoading } = useQuery({
    queryKey: ['actor', actorId],
    queryFn: () => fetchActorDetail(actorId),
    enabled: actorId > 0,
  });

  const { data: media = [] } = useQuery({
    queryKey: ['actor-media', actorId],
    queryFn: () => fetchActorMedia(actorId),
    enabled: actorId > 0,
  });

  const { data: wardrobe = [] } = useQuery({
    queryKey: ['actor-wardrobe', actorId],
    queryFn: () => fetchActorWardrobe(actorId),
    enabled: actorId > 0,
  });

  const { data: contrastPairs = [], isFetching: contrastLoading } = useQuery({
    queryKey: ['actor-contrast', actorId, refreshSeed],
    queryFn: () => fetchActorContrastBox(actorId, refreshSeed > 0),
    enabled: actorId > 0,
  });

  const { data: sns = [] } = useQuery({
    queryKey: ['actor-sns', actorId],
    queryFn: () => fetchActorSns(actorId),
    enabled: actorId > 0,
  });

  const { data: coActors = [] } = useQuery({
    queryKey: ['actor-co', actorId],
    queryFn: () => fetchActorCoActors(actorId),
    enabled: actorId > 0,
  });

  const { data: actorStills = [], isFetching: stillsLoading } = useQuery({
    queryKey: ['actor-stills', actorId, stillsSeed],
    queryFn: () => fetchActorStillsV1(actorId, 16),
    enabled: actorId > 0 && !transport.isDemoMode(),
  });

  // 生涯年份/年龄出品分布曲线
  const careerBars = useMemo(() => {
    const birthYear = actor?.birthday ? Number(String(actor.birthday).slice(0, 4)) : 0;
    const byYear = new Map<number, number>();
    for (const m of media) {
      const y = Number(String(m.release || m.release_date || '').slice(0, 4));
      if (y >= 1995 && y <= 2035) {
        byYear.set(y, (byYear.get(y) || 0) + 1);
      }
    }
    const entries = [...byYear.entries()].sort((a, b) => a[0] - b[0]);
    const maxCnt = Math.max(1, ...entries.map((e) => e[1]));
    return entries.map(([year, count]) => ({
      year,
      count,
      age: birthYear >= 1960 && year >= birthYear ? year - birthYear : null,
      pct: Math.max(14, Math.round((count / maxCnt) * 100)),
    }));
  }, [media, actor?.birthday]);

  const toggleFlip = (pairId: string) =>
    setFlippedIds((prev) => ({ ...prev, [pairId]: !prev[pairId] }));

  if (isLoading && !actor) {
    return <SkeletonBlock className="h-64 rounded-3xl" />;
  }

  const avatar = transport.resolveMediaUrl(actor?.image || actor?.avatar);

  return (
    <div className="space-y-9">
      <AmbientBackdrop />

      {/* 演员头部档案卡 */}
      <div className="glass-card p-6 md:p-8 flex flex-col md:flex-row items-start md:items-center gap-6 relative overflow-hidden">
        <GlassIconButton
          round
          className="absolute top-4 left-4 z-10"
          onClick={() => navigate(-1)}
          title="返回"
        >
          <ArrowLeft className="w-4 h-4" />
        </GlassIconButton>

        <div className="w-28 h-28 md:w-36 md:h-36 rounded-3xl overflow-hidden border border-[var(--stroke-hi)] shrink-0 mt-8 md:mt-0 md:ml-10 shadow-2xl bg-black/40">
          {avatar ? (
            <img src={avatar} alt={actor?.name} className="w-full h-full object-cover object-top" />
          ) : null}
        </div>

        <div className="flex-1 min-w-0 space-y-2.5">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl md:text-3xl font-bold text-white">{actor?.name}</h1>
            {actor?.aliases && actor.aliases.length > 0 ? (
              <span className="text-xs text-[var(--text-dim)]">{actor.aliases.slice(0, 3).join(' / ')}</span>
            ) : null}
          </div>

          <div className="flex flex-wrap items-center gap-3 text-xs text-[var(--text-dim)]">
            <span>库内 {actor?.count ?? media.length} 部</span>
            {actor?.birthday ? <span>生日 {actor.birthday}</span> : null}
            {actor?.height ? <span>身高 {actor.height} cm</span> : null}
            {actor?.measurements ? <span>{actor.measurements}</span> : null}
            {actor?.cup ? <span className="text-[var(--ink)]">{actor.cup} Cup</span> : null}
          </div>

          {/* 动作按钮 + 官方 SNS */}
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <GlassCapsule
              size="sm"
              active={Boolean(actor?.favorite)}
              onClick={async () => {
                await toggleActorFavorite(actorId);
                pushToast('演员收藏状态已更新', 'accent');
                void qc.invalidateQueries({ queryKey: ['actor', actorId] });
              }}
            >
              <Heart className={`w-3.5 h-3.5 ${actor?.favorite ? 'fill-current' : ''}`} />
              {actor?.favorite ? '已收藏演员' : '收藏演员'}
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              active={Boolean(actor?.radar_followed)}
              onClick={async () => {
                const nextFollow = !actor?.radar_followed;
                try {
                  await toggleRadarFollow(actorId, nextFollow);
                  pushToast(
                    nextFollow ? `已加入发售雷达追更：${actor?.name}` : `已取消雷达追更：${actor?.name}`,
                    'accent',
                  );
                  void qc.invalidateQueries({ queryKey: ['actor', actorId] });
                  void qc.invalidateQueries({ queryKey: ['radar'] });
                } catch (e) {
                  pushToast(e instanceof Error ? e.message : '雷达追更更新失败', 'danger');
                }
              }}
            >
              <Radar className="w-3.5 h-3.5 text-[var(--ink)]" />
              {actor?.radar_followed ? '已雷达追更' : '雷达追更'}
            </GlassCapsule>
            {(sns || []).map((s) => (
              <a
                key={`${s.platform}-${s.url}`}
                href={s.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs glass-capsule"
              >
                <span>{s.label || s.platform}</span>
                <ExternalLink className="w-3 h-3 opacity-75" />
              </a>
            ))}
          </div>
        </div>
      </div>

      {/* 1. 表·写真 / 里·剧照 3D 反差翻转墙 */}
      {contrastPairs.length > 0 ? (
        <section>
          <SectionHeader
            title="光影反差墙 · 表·写真 / 里·剧照"
            badge="3D 翻转盲盒"
            subtitle="点击任意卡片 3D 翻转查看片中强反差剧照，再点角标直达影片详情"
            action={
              <GlassCapsule
                size="sm"
                edgeLight
                onClick={() => {
                  setFlippedIds({});
                  setRefreshSeed((n) => n + 1);
                }}
              >
                <RefreshCw className={`w-3.5 h-3.5 ${contrastLoading ? 'animate-spin' : ''}`} /> 换一批反差卡
              </GlassCapsule>
            }
          />
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-4">
            {contrastPairs.slice(0, 8).map((pair) => {
              const flipped = Boolean(flippedIds[pair.id]);
              return (
                <div
                  key={pair.id}
                  onClick={() => toggleFlip(pair.id)}
                  className="flip-perspective aspect-[3/4] cursor-pointer select-none"
                >
                  <div className={`flip-inner ${flipped ? 'is-flipped' : ''}`}>
                    {/* 正面：表·写真 */}
                    <div className="flip-face rounded-2xl overflow-hidden border border-[var(--stroke)] bg-[var(--card)]">
                      <img
                        src={transport.resolveMediaUrl(pair.front)}
                        alt={pair.number}
                        className="w-full h-full object-cover object-top"
                      />
                      <div className="absolute inset-x-0 bottom-0 p-3 bg-gradient-to-t from-black/85 to-transparent flex items-center justify-between">
                        <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-white/15 backdrop-blur-md text-white">
                          表 · 写真
                        </span>
                        <span className="text-[11px] text-white/75">点击翻转</span>
                      </div>
                    </div>

                    {/* 背面：里·剧照 */}
                    <div className="flip-face flip-back rounded-2xl overflow-hidden border border-[rgba(var(--ink-rgb),0.55)] bg-[var(--card)]">
                      <img
                        src={transport.resolveMediaUrl(pair.back)}
                        alt={pair.title}
                        className="w-full h-full object-cover object-[50%_18%]"
                      />
                      <div className="absolute inset-x-0 bottom-0 p-3 bg-gradient-to-t from-black/92 via-black/55 to-transparent space-y-1.5">
                        <div className="flex items-center justify-between">
                          <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[var(--soft)] text-[var(--ink)]">
                            里 · 剧照
                          </span>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              navigate(`/item/${pair.metadata_id}`);
                            }}
                            className="px-2 py-0.5 rounded-full text-[11px] cta-gem cursor-pointer"
                          >
                            {pair.number} →
                          </button>
                        </div>
                        <div className="text-xs text-white line-clamp-1">{pair.title}</div>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* 2. 人设衣橱 */}
      {wardrobe.length > 0 ? (
        <section>
          <SectionHeader
            title="人设衣橱"
            subtitle="从作品标签与视觉特征提炼的高频造型与角色风格"
          />
          <div className="flex flex-wrap gap-2.5">
            {wardrobe.map((w) => (
              <GlassCapsule
                key={w.name}
                onClick={() =>
                  navigate(
                    `/library?facetKind=actor&facetName=${encodeURIComponent(actor?.name || '')}&tag=${encodeURIComponent(w.name)}`,
                    {
                      state: { returnTo: `/actors/${actorId}`, returnLabel: `返回 ${actor?.name || '演员详情'}` },
                    },
                  )
                }
              >
                <Shirt className="w-3.5 h-3.5 text-[var(--ink)]" />
                <span>{w.name}</span>
                <span className="text-[11px] text-[var(--text-dim)] tabular-nums">{w.count}</span>
              </GlassCapsule>
            ))}
          </div>
        </section>
      ) : null}

      {/* 2.5 生涯出品年份与年龄曲线 */}
      {careerBars.length >= 2 ? (
        <section className="glass-card p-5 space-y-3">
          <SectionHeader
            title="生涯出品曲线"
            badge={`${careerBars[0].year} – ${careerBars[careerBars.length - 1].year}`}
            subtitle="按发行年份统计库内作品密度（含当年出演年龄标注）"
          />
          <div className="flex items-end gap-2.5 overflow-x-auto pb-1 h-32 pt-3">
            {careerBars.map((b) => (
              <button
                key={b.year}
                type="button"
                onClick={() =>
                  navigate(
                    `/library?facetKind=actor&facetName=${encodeURIComponent(actor?.name || '')}&yearFrom=${b.year}&yearTo=${b.year}`,
                    {
                      state: { returnTo: `/actors/${actorId}`, returnLabel: `返回 ${actor?.name || '演员详情'}` },
                    },
                  )
                }
                title={`${b.year} 年${b.age ? `（${b.age} 岁）` : ''} · ${b.count} 部作品`}
                className="flex flex-col items-center gap-1 h-full justify-end min-w-[38px] group cursor-pointer"
              >
                <span className="text-[10px] text-[var(--ink)] tabular-nums">{b.count}</span>
                <div
                  className="w-6 rounded-t-lg transition-all group-hover:brightness-125"
                  style={{
                    height: `${b.pct}%`,
                    background: 'linear-gradient(180deg, var(--accent-2), var(--accent))',
                  }}
                />
                <span className="text-[10px] text-[var(--text-dim)] tabular-nums">{b.year}</span>
                {b.age ? <span className="text-[9px] text-[var(--text-faint)] tabular-nums">{b.age}岁</span> : null}
              </button>
            ))}
          </div>
        </section>
      ) : null}

      {/* 2.8 演员剧照换批墙（纯沉浸式剧照墙，点击直达对应影片详情页） */}
      {actorStills.length > 0 ? (
        <section>
          <SectionHeader
            title="精选剧照墙"
            badge={`${actorStills.length} 张`}
            subtitle="点击任意剧照直达对应影片详情，支持换一批探索更多作品瞬间"
            action={
              <GlassCapsule size="sm" onClick={() => setStillsSeed((s) => s + 1)}>
                <RefreshCw className={`w-3.5 h-3.5 ${stillsLoading ? 'animate-spin' : ''}`} /> 换一批剧照
              </GlassCapsule>
            }
          />
          <div className="columns-2 sm:columns-3 md:columns-4 gap-3 space-y-3">
            {actorStills.map((st, idx) => {
              const url = String(st.url || st.image || '');
              const mid = Number(st.metadata_id || st.item_id || st.id || 0);
              return (
                <button
                  key={`${url}-${idx}`}
                  type="button"
                  onClick={() => {
                    if (mid > 0) {
                      navigate(`/item/${mid}`);
                    }
                  }}
                  title={mid > 0 ? '点击前往对应影片详情' : undefined}
                  className="block w-full text-left break-inside-avoid glass-card overflow-hidden cursor-pointer group hover:border-[rgba(var(--ink-rgb),0.55)] transition-colors"
                >
                  <img
                    src={transport.resolveMediaUrl(url)}
                    alt=""
                    loading="lazy"
                    className="w-full block group-hover:scale-[1.03] transition-transform duration-300"
                  />
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* 3. 参演作品 */}
      <section>
        <SectionHeader title="参演作品" badge={`${media.length} 部`} />
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {media.map((item) => (
            <PosterCard key={item.id} item={item} list={media} />
          ))}
        </div>
      </section>

      {/* 4. 常合作共演 */}
      {coActors.length > 0 ? (
        <section>
          <SectionHeader title="常合作共演" />
          <div className="flex flex-wrap gap-3">
            {coActors.map((ca) => (
              <button
                key={ca.id}
                type="button"
                onClick={() => navigate(`/actors/${ca.id}`)}
                className="glass-card px-3.5 py-2 flex items-center gap-2.5 cursor-pointer"
              >
                <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" />
                <span className="text-xs font-medium text-white">{ca.name}</span>
                {ca.count ? <span className="text-[11px] text-[var(--text-faint)]">{ca.count} 次</span> : null}
              </button>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
};
