import React, { useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ExternalLink,
  Heart,
  Image as ImageIcon,
  Radar,
  RefreshCw,
  Shirt,
  Trash2,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchActorStillsV1 } from '@/api/averaV1';
import {
  fetchActorCoActors,
  fetchActorGallery,
  updateActorGallery,
  type GalleryPhoto,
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

function ActorOverview({ text }: { text: string }) {
  const ref = React.useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [long, setLong] = useState(false);
  React.useLayoutEffect(() => {
    const el = ref.current;
    if (!el || expanded) return;
    const measure = () => setLong(el.scrollHeight > el.clientHeight + 1);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [text, expanded]);
  return (
    <div className="text-sm leading-relaxed text-[var(--text-dim)]">
      <p ref={ref} className={`whitespace-pre-line break-words ${expanded ? '' : 'line-clamp-3'}`}>{text}</p>
      {long && <button aria-expanded={expanded} className="mt-1 cursor-pointer text-[var(--ink)]"
        onClick={() => setExpanded(!expanded)}>{expanded ? '收起' : '展开完整简介'}</button>}
    </div>
  );
}

function ActorGallery({ id, name, avatars }: { id: number; name: string; avatars?: string[] }) {
  const { openLightbox, pushToast } = useApp();
  const qc = useQueryClient();
  const input = React.useRef<HTMLInputElement>(null);
  const [link, setLink] = useState('');
  const [adding, setAdding] = useState(false);
  const [broken, setBroken] = useState<Set<string>>(new Set());
  const { data = [], isError, refetch } = useQuery({
    queryKey: ['actor-gallery', id],
    queryFn: () => fetchActorGallery(id),
  });
  const edit = useMutation({
    mutationFn: (change: Parameters<typeof updateActorGallery>[1]) => updateActorGallery(id, change),
    onSuccess: async (_, change) => {
      if ('add' in change) { setAdding(false); setLink(''); }
      setBroken(new Set());
      await Promise.all(['actor-gallery', 'actor'].map(key => qc.invalidateQueries({ queryKey: [key, id] })));
      pushToast('写真画廊已更新', 'accent');
    },
    onError: (err) => pushToast(err.message || '写真更新失败，请检查图片和操作权限', 'danger'),
  });
  const visible = data.filter(p => p.url && !broken.has(p.url));
  const photos: GalleryPhoto[] = visible.length ? visible : (avatars || [])
    .filter(url => url && !broken.has(url)).map(url => ({ url }));
  const busy = edit.isPending || transport.isDemoMode();
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-bold text-lg">生活化写真画廊</h2>
        <div className="flex flex-wrap gap-2">
          <input ref={input} hidden type="file" accept="image/jpeg,image/png,image/webp"
            onChange={e => {
              const upload = e.target.files?.[0];
              e.target.value = '';
              if (upload) edit.mutate({ upload });
            }} />
          <GlassCapsule size="sm" disabled={busy} onClick={() => input.current?.click()}>
            <ImageIcon className="w-3.5 h-3.5" /> 上传本地写真
          </GlassCapsule>
          <GlassCapsule size="sm" active={adding} disabled={busy} onClick={() => setAdding(!adding)}>添加图片链接</GlassCapsule>
        </div>
      </div>
      {isError && <GlassCapsule size="sm" onClick={() => void refetch()}>写真加载失败，点击重试</GlassCapsule>}
      {adding && (
        <form className="flex gap-2" onSubmit={e => {
          e.preventDefault();
          if (!busy && link.trim()) edit.mutate({ add: link.trim() });
        }}>
          <input autoFocus required type="url" pattern="https?://.+" value={link} onChange={e => setLink(e.target.value)}
            aria-label="图片链接" placeholder="https://…" className="min-w-0 flex-1 px-3 py-2 text-sm rounded-xl border border-[var(--stroke)] bg-white/5" />
          <GlassCapsule type="submit" disabled={busy || !link.trim()}>添加</GlassCapsule>
        </form>
      )}
      {photos.length > 0 && (
        <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6 gap-3">
          {photos.map((p, i) => (
            <div key={p.raw_url || p.url} className="group relative aspect-[3/4] rounded-2xl overflow-hidden">
              <button className="w-full h-full cursor-zoom-in"
                onClick={() => openLightbox(photos.map(({ url }) => ({ url, title: name })), i)}>
                <img loading="lazy" src={transport.resolveMediaUrl(p.url)} alt={`${name} 写真 ${i + 1}`}
                  className="w-full h-full object-cover object-top transition-transform group-hover:scale-105"
                  onError={() => setBroken(prev => new Set(prev).add(p.url))} />
              </button>
              {['gallery', 'user', 'upload', 'manual', 'link'].includes(p.source || '') && (
                <button aria-label="删除写真" disabled={busy}
                  onClick={() => { if (window.confirm('从写真画廊移除这张图片？')) edit.mutate({ remove: p.raw_url || p.url }); }}
                  className="absolute top-2 right-2 rounded-full bg-black/70 p-2 cursor-pointer md:opacity-0 group-hover:opacity-100 focus:opacity-100">
                  <Trash2 className="w-4 h-4" />
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export const ActorDetailPage: React.FC = () => {
  const { id } = useParams();
  const actorId = Number(id || 0);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast, openLightbox } = useApp();
  const [outfit, setOutfit] = useState('');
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

  if (isLoading && !actor) {
    return <SkeletonBlock className="h-64 rounded-3xl" />;
  }

  if (!actor) return <GlassCapsule onClick={() => void qc.invalidateQueries({ queryKey: ['actor', actorId] })}>演员档案暂不可用，点击重试</GlassCapsule>;
  const avatar = transport.resolveMediaUrl(actor.avatar || actor.avatars?.[0] || actor.image);
  const measurements = actor.measurements || [actor.bust && `B${actor.bust}`, actor.waist && `W${actor.waist}`, actor.hip && `H${actor.hip}`].filter(Boolean).join('-');
  const selected = wardrobe.find(w => w.name === outfit);
  const overview = actor.overview || actor.bio;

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

        <div className="w-28 aspect-[3/4] md:w-44 rounded-3xl overflow-hidden border border-[var(--stroke-hi)] shrink-0 mt-8 md:mt-0 md:ml-10 shadow-2xl bg-black/40">
          {avatar ? (
            <img key={avatar} src={avatar} alt={actor.name} onError={e => { e.currentTarget.hidden = true; }} className="w-full h-full object-cover object-top" />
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
            {actor.birthplace && <span>出生地 {actor.birthplace}</span>}
            {actor?.height ? <span>身高 {actor.height} cm</span> : null}
            {measurements ? <span>三围 {measurements}</span> : null}
            {actor?.cup ? <span className="text-[var(--ink)]">罩杯 {actor.cup}</span> : null}
          </div>

          {actor.tagline && <p className="font-medium text-[var(--ink)]">{actor.tagline}</p>}
          {overview && <ActorOverview key={actorId} text={overview} />}

          {/* 动作按钮 + 官方 SNS */}
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <GlassCapsule
              size="sm"
              active={Boolean(actor?.favorite)}
              onClick={async () => {
                try {
                  await toggleActorFavorite(actorId, !actor.favorite);
                } catch {
                  pushToast('收藏更新失败，请稍后重试', 'danger');
                  return;
                }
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
            {(sns.length ? sns : actor.sns || []).filter(s => /^https?:\/\//i.test(s.url)).map((s) => (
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

      <ActorGallery key={actorId} id={actorId} name={actor.name} avatars={actor.avatars} />

      {wardrobe.length > 0 && (
        <section>
          <SectionHeader title="人设衣橱" />
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3.5">
            {wardrobe.map(w => {
              const cover = w.cover || w.preview_urls?.[0] || w.items?.[0]?.still_url || w.sample_url
                || w.items?.find(it => it.still_url)?.still_url;
              return (
                <button key={w.name} aria-expanded={selected === w} onClick={() => setOutfit(selected === w ? '' : w.name)}
                  className={`aspect-[16/10] rounded-2xl overflow-hidden border border-[var(--stroke)] relative group cursor-pointer bg-[var(--soft)] ${selected === w ? 'ring-2 ring-[var(--accent)]' : ''}`}>
                  <Shirt className="absolute top-1/3 left-1/2 -translate-x-1/2 text-[var(--ink)]" />
                  {cover && <img loading="lazy" alt="" src={transport.resolveMediaUrl(cover)}
                    onError={e => { e.currentTarget.hidden = true; }}
                    className="relative object-cover w-full h-full transition-transform group-hover:scale-105" />}
                  <span className="absolute inset-x-0 bottom-0 flex gap-2 items-end justify-between bg-gradient-to-t from-black/90 to-transparent p-3 pt-10 text-white text-sm">
                    <strong className="truncate">{w.name}</strong><span className="shrink-0 text-xs">{w.count} 部</span>
                  </span>
                </button>
              );
            })}
          </div>
          {selected && (
            <div className="glass-card mt-4 p-4 space-y-3">
              <div className="flex gap-3 overflow-x-auto">
                {selected.items?.filter(it => it.id > 0).map(it => {
                  const film = media.find(m => m.id === it.id);
                  const url = it.still_url || it.poster || film?.fanart || film?.poster;
                  return (
                    <button key={it.id} onClick={() => navigate(`/item/${it.id}`)}
                      className="w-44 shrink-0 text-left text-xs space-y-2 cursor-pointer hover:text-[var(--ink)]">
                      {url && <img loading="lazy" alt="" src={transport.resolveMediaUrl(url)}
                        className="w-full aspect-video rounded-xl object-cover" onError={e => { e.currentTarget.hidden = true; }} />}
                      <span className="block truncate">{it.number || it.title || film?.title || '查看影片'}</span>
                    </button>
                  );
                })}
              </div>
              <GlassCapsule size="sm" onClick={() => navigate(
                `/library?facetKind=actor&facetName=${encodeURIComponent(actor.name)}&tag=${encodeURIComponent(selected.name)}`,
                { state: { returnTo: `/actors/${actorId}`, returnLabel: `返回 ${actor.name}` } },
              )}>在片库中查看全部「{selected.name}」作品</GlassCapsule>
            </div>
          )}
        </section>
      )}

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
                    } else {
                      openLightbox([{ url, title: actor.name }]);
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
                <span className="relative w-9 h-9 rounded-full overflow-hidden bg-[var(--soft)] grid place-items-center text-sm">
                  {ca.name.slice(0, 1)}
                  {(ca.avatar || ca.image) && <img src={transport.resolveMediaUrl(ca.avatar || ca.image)} alt="" loading="lazy"
                    className="absolute inset-0 w-full h-full object-cover object-top" onError={e => { e.currentTarget.hidden = true; }} />}
                </span>
                <span className="text-left text-xs font-medium text-white">{ca.name}
                  {ca.count != null && <span className="block text-[11px] text-[var(--text-dim)]">合作 {ca.count} 次</span>}
                </span>
              </button>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
};
