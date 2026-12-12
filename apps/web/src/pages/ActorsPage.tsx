import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Heart, Search, Users } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { fetchActors } from '@/api/client';
import { EmptyGlassState, GlassCapsule, SkeletonBlock } from '@/components/ui/GlassKit';

const ACTOR_CT_TABS: Array<{ key: string; label: string }> = [
  { key: 'jav', label: '日本影片' },
  { key: 'western', label: '欧美' },
  { key: 'cn', label: '国产' },
  { key: 'all', label: '全部大类' },
];

export const ActorsPage: React.FC = () => {
  const navigate = useNavigate();
  const [q, setQ] = useState('');
  const [gender, setGender] = useState<'female' | 'male' | 'all'>('female');
  const [contentType, setContentType] = useState<string>('jav');
  const [favOnly, setFavOnly] = useState(false);

  const { data, isLoading } = useQuery({
    queryKey: ['actors', { q, gender, contentType, favOnly }],
    queryFn: () => fetchActors({ q, gender, contentType, favorite: favOnly, limit: 80 }),
  });

  const items = data?.items ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold text-white tracking-tight">演员</h1>
          <div className="flex items-center gap-1 p-1 rounded-full glass-bar edge-light-subtle">
            {ACTOR_CT_TABS.map((ct) => (
              <GlassCapsule
                key={ct.key}
                size="sm"
                active={contentType === ct.key}
                onClick={() => setContentType(ct.key)}
              >
                {ct.label}
              </GlassCapsule>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="w-4 h-4 text-[var(--text-faint)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="搜索演员姓名或别名…"
              className="pl-9 pr-3 py-1.5 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)] w-52"
            />
          </div>
          {(['female', 'male', 'all'] as const).map((g) => (
            <GlassCapsule key={g} size="sm" active={gender === g} onClick={() => setGender(g)}>
              {g === 'female' ? '女演员' : g === 'male' ? '男演员' : '全部性别'}
            </GlassCapsule>
          ))}
          <GlassCapsule size="sm" active={favOnly} onClick={() => setFavOnly((v) => !v)}>
            <Heart className={`w-3.5 h-3.5 ${favOnly ? 'fill-current' : ''}`} /> 仅收藏
          </GlassCapsule>
        </div>
      </div>

      {isLoading ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <SkeletonBlock key={i} className="aspect-[3/4]" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <EmptyGlassState icon={<Users className="w-6 h-6" />} title="未找到匹配演员" />
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {items.map((actor) => {
            const avatar = transport.resolveMediaUrl(actor.image || actor.avatar);
            return (
              <div
                key={actor.id}
                onClick={() => navigate(`/actors/${actor.id}`)}
                className="group glass-card p-3 flex flex-col items-center text-center cursor-pointer"
              >
                <div className="relative w-full aspect-square rounded-2xl overflow-hidden bg-black/40 border border-[var(--stroke)] mb-3">
                  {avatar ? (
                    <img
                      src={avatar}
                      alt={actor.name}
                      loading="lazy"
                      className="w-full h-full object-cover object-top group-hover:scale-105 transition-transform duration-500"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-2xl font-bold text-[var(--text-faint)]">
                      {actor.name.slice(0, 1)}
                    </div>
                  )}
                  {actor.favorite ? (
                    <span className="absolute top-2 right-2 w-6 h-6 rounded-full bg-black/60 backdrop-blur-md flex items-center justify-center text-[var(--accent)]">
                      <Heart className="w-3.5 h-3.5 fill-current" />
                    </span>
                  ) : null}
                </div>
                <div className="text-sm font-semibold text-white group-hover:text-[var(--ink)] transition-colors truncate w-full">
                  {actor.name}
                </div>
                <div className="text-[11px] text-[var(--text-dim)] mt-0.5 tabular-nums">
                  {actor.count ?? actor.media_count ?? 0} 部作品
                  {actor.cup ? ` · ${actor.cup} Cup` : ''}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
