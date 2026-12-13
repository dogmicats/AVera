import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Check, Download, History, RefreshCw, Sparkles, Trash2, Trophy } from 'lucide-react';
import {
  deleteTierSnapshotV1,
  fetchTierCurrentV1,
  fetchTierSnapshotDetailV1,
  fetchTierSnapshotsV1,
  generateTierV1,
  pickTierSnapshotV1,
} from '@/api/averaV1';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

const TIER_COLORS: Record<number, string> = {
  5: '#E04F5F',
  4: '#E89238',
  3: '#D9B63E',
  2: '#4BA874',
  1: '#6D7A91',
  0: '#424756',
};

const KIND_OPTIONS = [
  { key: 'film', label: '影片' },
  { key: 'actor', label: '演员' },
  { key: 'director', label: '导演' },
  { key: 'studio', label: '片商' },
  { key: 'tag', label: '标签' },
  { key: 'series', label: '系列' },
];

const RANGE_OPTIONS = [
  { days: 0, label: '全部时间' },
  { days: 30, label: '近 30 天' },
  { days: 90, label: '近 90 天' },
  { days: 365, label: '近一年' },
];

const RELEASE_PRESETS = [
  { key: '', label: '发行不限' },
  { key: '30d', label: '近 30 天新作' },
  { key: '90d', label: '近 90 天新作' },
  { key: 'year', label: '今年新作' },
];

interface TierSlotData {
  score: number;
  title: string;
  items: Array<{ id: number; kind: string; name: string; number?: string; image?: string; score?: number }>;
  more?: number;
}

function resolveReleaseBounds(preset: string): { date_from?: string; date_to?: string } {
  if (!preset) return {};
  const now = new Date();
  const fmt = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  if (preset === 'year') return { date_from: `${now.getFullYear()}-01-01`, date_to: fmt(now) };
  const days = preset === '30d' ? 30 : 90;
  return { date_from: fmt(new Date(now.getTime() - days * 86400000)), date_to: fmt(now) };
}

async function loadImageSafe(src: string): Promise<HTMLImageElement | null> {
  if (!src) return null;
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

async function exportTierBoardPng(
  title: string,
  tiers: TierSlotData[],
  withTitle: boolean,
): Promise<void> {
  const cols = 8;
  const labelW = 136;
  const cardW = 112;
  const cardH = 148;
  const gap = 10;
  const pad = 16;
  const boardW = labelW + cols * (cardW + gap) + pad * 2;
  const headerH = withTitle ? 72 : 18;
  const rowHeights = tiers.map((t) => {
    const rows = Math.max(1, Math.ceil(Math.min(t.items.length, 24) / cols));
    return rows * (cardH + gap) + pad * 2;
  });
  const boardH = headerH + rowHeights.reduce((a, b) => a + b, 0) + 32;

  const canvas = document.createElement('canvas');
  canvas.width = boardW;
  canvas.height = boardH;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  ctx.fillStyle = '#F2F2F2';
  ctx.fillRect(0, 0, boardW, boardH);

  if (withTitle) {
    ctx.fillStyle = '#18181F';
    ctx.font = 'bold 28px system-ui, -apple-system, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(title || 'AVera 座次天梯榜', boardW / 2, 46);
  }

  let y = headerH;
  for (let rIdx = 0; rIdx < tiers.length; rIdx++) {
    const slot = tiers[rIdx];
    const rh = rowHeights[rIdx];
    const color = TIER_COLORS[slot.score] || '#6D7A91';

    // Row container
    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(12, y, boardW - 24, rh - 6);
    ctx.fillStyle = color;
    ctx.fillRect(12, y, labelW, rh - 6);

    // Tier label
    ctx.fillStyle = '#FFFFFF';
    ctx.font = 'bold 22px system-ui, -apple-system, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(slot.title, 12 + labelW / 2, y + rh / 2 - 4);
    ctx.font = '13px system-ui, -apple-system, sans-serif';
    ctx.fillText(slot.score > 0 ? '★'.repeat(slot.score) : '未评', 12 + labelW / 2, y + rh / 2 + 18);

    const shown = slot.items.slice(0, 24);
    const loaded = await Promise.all(
      shown.map((it) => (it.image ? loadImageSafe(transport.resolveMediaUrl(it.image)) : Promise.resolve(null))),
    );
    shown.forEach((it, idx) => {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      const cx = 12 + labelW + pad + col * (cardW + gap);
      const cy = y + pad + row * (cardH + gap);
      ctx.fillStyle = '#1E1C26';
      ctx.fillRect(cx, cy, cardW, cardH - 20);
      const img = loaded[idx];
      if (img && img.naturalWidth > 0) {
        const ratio = Math.max(cardW / img.naturalWidth, (cardH - 20) / img.naturalHeight);
        const dw = img.naturalWidth * ratio;
        const dh = img.naturalHeight * ratio;
        ctx.save();
        ctx.beginPath();
        ctx.rect(cx, cy, cardW, cardH - 20);
        ctx.clip();
        ctx.drawImage(img, cx - (dw - cardW) / 2, cy - (dh - (cardH - 20)) * 0.15, dw, dh);
        ctx.restore();
      } else {
        ctx.fillStyle = '#D95382';
        ctx.font = 'bold 12px system-ui, sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText((it.name || it.number || '').slice(0, 8), cx + cardW / 2, cy + (cardH - 20) / 2);
      }
      ctx.fillStyle = '#22222A';
      ctx.font = '11px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText((it.number || it.name || '').slice(0, 12), cx + cardW / 2, cy + cardH - 5);
    });
    y += rh;
  }

  const now = new Date();
  const stamp = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, '0')}${String(now.getDate()).padStart(2, '0')}_${String(now.getHours()).padStart(2, '0')}${String(now.getMinutes()).padStart(2, '0')}`;
  const a = document.createElement('a');
  a.href = canvas.toDataURL('image/png');
  a.download = `AVera_Tier_${stamp}.png`;
  a.click();
}

export const TierListView: React.FC = () => {
  const navigate = useNavigate();
  const { pushToast } = useApp();

  const [kinds, setKinds] = useState<string[]>(['film']);
  const [actorGender, setActorGender] = useState<'' | 'female' | 'male'>('');
  const [ratedDays, setRatedDays] = useState(0);
  const [releasePreset, setReleasePreset] = useState('');
  const [favoriteOnly, setFavoriteOnly] = useState(false);
  const [includeUnrated, setIncludeUnrated] = useState(false);
  const [customTitle, setCustomTitle] = useState('');
  const [exportWithTitle, setExportWithTitle] = useState(true);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);

  const { data: currentRes, refetch: refetchCurrent } = useQuery({
    queryKey: ['v1-tier-current'],
    queryFn: fetchTierCurrentV1,
    enabled: !transport.isDemoMode(),
  });

  const { data: snapshots = [], refetch: refetchSnaps } = useQuery({
    queryKey: ['v1-tier-snapshots'],
    queryFn: () => fetchTierSnapshotsV1(20),
    enabled: !transport.isDemoMode(),
  });

  const current = currentRes?.data;
  const tiers = (current?.tiers || []) as TierSlotData[];

  const toggleKind = (k: string) => {
    setKinds((prev) => {
      if (prev.includes(k)) {
        return prev.length > 1 ? prev.filter((x) => x !== k) : prev;
      }
      return [...prev, k];
    });
  };

  const handleGenerate = async () => {
    setBusy(true);
    try {
      const rel = resolveReleaseBounds(releasePreset);
      const res = await generateTierV1({
        kinds,
        rated_days: ratedDays,
        favorite_only: favoriteOnly,
        include_unrated: includeUnrated,
        ...(kinds.includes('actor') && actorGender ? { actor_gender: actorGender } : {}),
        ...rel,
        title: customTitle.trim() || undefined,
      } as Parameters<typeof generateTierV1>[0]);
      if (res.data?.id) {
        await pickTierSnapshotV1(res.data.id);
      }
      setCustomTitle('');
      pushToast('已生成并切换为最新座次天梯榜', 'accent');
      await Promise.all([refetchCurrent(), refetchSnaps()]);
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '生成天梯榜失败', 'danger');
    } finally {
      setBusy(false);
    }
  };

  const handleExportCurrent = async () => {
    if (!current || tiers.length === 0) return;
    setExporting(true);
    try {
      await exportTierBoardPng(String(current.title || 'AVera 座次榜'), tiers, exportWithTitle);
      pushToast('已导出天梯分享图 (PNG)', 'accent');
    } catch {
      pushToast('导出分享图失败', 'danger');
    } finally {
      setExporting(false);
    }
  };

  const handleExportSnapshot = async (sid: number, fallbackTitle: string) => {
    setExporting(true);
    try {
      const res = await fetchTierSnapshotDetailV1(sid);
      const d = (res.data || res) as { title?: string; tiers?: TierSlotData[] };
      if (!d.tiers || d.tiers.length === 0) {
        pushToast('该历史快照没有可导出条目', 'info');
        return;
      }
      await exportTierBoardPng(d.title || fallbackTitle, d.tiers, exportWithTitle);
      pushToast(`已导出「${d.title || fallbackTitle}」分享图`, 'accent');
    } catch {
      pushToast('导出历史快照失败', 'danger');
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. 条件配置 + 一键生成（支持多类型混搭） */}
      <div className="glass-card p-5 space-y-4">
        <SectionHeader
          title="从夯到拉 · 个人座次天梯榜"
          subtitle="按你的真实评分自动分档（夯 / 顶级 / 人上人 / NPC / 拉完了），支持多类型混搭、历史快照与一键出图分享"
        />
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-[var(--text-dim)]">对象（可多选混搭）：</span>
          {KIND_OPTIONS.map((k) => (
            <GlassCapsule key={k.key} size="sm" active={kinds.includes(k.key)} onClick={() => toggleKind(k.key)}>
              {k.label}
            </GlassCapsule>
          ))}
          {kinds.includes('actor') ? (
            <div className="flex items-center gap-1 pl-2 border-l border-[var(--stroke)]">
              <span className="text-[var(--text-dim)]">演员性别：</span>
              {([
                { key: '', label: '不限' },
                { key: 'female', label: '女' },
                { key: 'male', label: '男' },
              ] as const).map((g) => (
                <GlassCapsule key={g.key || 'all'} size="sm" active={actorGender === g.key} onClick={() => setActorGender(g.key)}>
                  {g.label}
                </GlassCapsule>
              ))}
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-[var(--text-dim)]">评分时间：</span>
          {RANGE_OPTIONS.map((r) => (
            <GlassCapsule key={r.days} size="sm" active={ratedDays === r.days} onClick={() => setRatedDays(r.days)}>
              {r.label}
            </GlassCapsule>
          ))}
          <span className="text-[var(--text-dim)] pl-1">发行：</span>
          {RELEASE_PRESETS.map((rp) => (
            <GlassCapsule key={rp.key || 'all'} size="sm" active={releasePreset === rp.key} onClick={() => setReleasePreset(rp.key)}>
              {rp.label}
            </GlassCapsule>
          ))}
          <GlassCapsule size="sm" active={favoriteOnly} onClick={() => setFavoriteOnly((v) => !v)}>
            仅看收藏
          </GlassCapsule>
          <GlassCapsule size="sm" active={includeUnrated} onClick={() => setIncludeUnrated((v) => !v)}>
            包含未评分
          </GlassCapsule>
        </div>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <input
            value={customTitle}
            onChange={(e) => setCustomTitle(e.target.value)}
            placeholder="自定义榜单标题（留空由系统自动起名）…"
            className="flex-1 min-w-[200px] px-3.5 py-2 rounded-full bg-white/[0.06] border border-[var(--stroke)] text-xs text-white"
          />
          <PrimaryCta size="sm" disabled={busy || transport.isDemoMode()} onClick={() => void handleGenerate()}>
            <RefreshCw className={`w-3.5 h-3.5 ${busy ? 'animate-spin' : ''}`} />
            {busy ? '排座中…' : '生成天梯图'}
          </PrimaryCta>
        </div>
      </div>

      {/* 2. 当前展示的天梯图 */}
      {!current || tiers.length === 0 || (current.total || 0) === 0 ? (
        <EmptyGlassState
          icon={<Trophy className="w-6 h-6" />}
          title="还没有生成座次榜"
          desc={currentRes?.reason || '给几部影片或演员打星后，点上方「生成天梯图」即可排座'}
        />
      ) : (
        <div className="glass-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-base font-bold text-white flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-[var(--gold)]" /> {current.title}
              </div>
              <div className="text-xs text-[var(--text-dim)] mt-0.5">
                {current.summary} · 共 {current.total} 项 · {String(current.created_at || '').slice(0, 16).replace('T', ' ')}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)] cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={exportWithTitle}
                  onChange={(e) => setExportWithTitle(e.target.checked)}
                  className="accent-[var(--accent)]"
                />
                导出时带上标题
              </label>
              <GlassCapsule size="sm" disabled={exporting} onClick={() => void handleExportCurrent()}>
                <Download className="w-3.5 h-3.5" /> {exporting ? '生成中…' : '导出分享图'}
              </GlassCapsule>
            </div>
          </div>

          <div className="space-y-2.5">
            {tiers.map((slot) => {
              const bg = TIER_COLORS[slot.score] || '#6D7A91';
              return (
                <div key={slot.score} className="rounded-2xl overflow-hidden border border-[var(--stroke)] bg-black/25 flex flex-col sm:flex-row">
                  <div
                    className="sm:w-28 px-4 py-4 flex sm:flex-col items-center justify-center text-center font-bold shrink-0 gap-1.5"
                    style={{ backgroundColor: `${bg}44`, borderRight: `1px solid ${bg}55` }}
                  >
                    <span className="text-base text-white">{slot.title}</span>
                    <span className="text-[11px] text-white/80 tabular-nums">
                      {slot.score > 0 ? `${'★'.repeat(slot.score)}` : '未评'}
                    </span>
                  </div>
                  <div className="flex-1 p-3 flex flex-wrap gap-2.5 items-center min-h-[88px]">
                    {slot.items.length === 0 ? (
                      <span className="text-xs text-[var(--text-faint)] px-2">暂无条目</span>
                    ) : (
                      slot.items.map((entry) => {
                        const isFilm = entry.kind === 'film';
                        return (
                          <button
                            key={`${entry.kind}-${entry.id}-${entry.name}`}
                            type="button"
                            onClick={() => {
                              if (isFilm) navigate(`/item/${entry.id}`);
                              else if (entry.kind === 'actor' && entry.id > 0) navigate(`/actors/${entry.id}`);
                              else navigate(`/library?facetKind=${entry.kind}&facetName=${encodeURIComponent(entry.name)}`);
                            }}
                            className="group w-20 text-left cursor-pointer"
                          >
                            <div
                              className={`relative rounded-lg overflow-hidden border border-[var(--stroke)] group-hover:border-[var(--ink)] bg-black/50 flex items-center justify-center ${
                                isFilm ? 'aspect-[116/164]' : 'aspect-square'
                              }`}
                            >
                              {entry.image ? (
                                <img
                                  src={transport.resolveMediaUrl(entry.image)}
                                  alt={entry.number || entry.name}
                                  className="w-full h-full object-cover object-top"
                                />
                              ) : (
                                <span className="text-xs font-bold text-[var(--ink)] px-1 text-center line-clamp-3">
                                  {entry.name}
                                </span>
                              )}
                              {isFilm && entry.number ? (
                                <span className="absolute inset-x-0 bottom-0 px-1 py-0.5 bg-black/70 text-[9px] font-mono text-white/95 truncate text-center">
                                  {entry.number}
                                </span>
                              ) : null}
                            </div>
                            <div className="text-[10px] font-semibold text-white/90 truncate mt-1 tabular-nums">
                              {isFilm ? (entry.number || entry.name) : entry.name}
                            </div>
                          </button>
                        );
                      })
                    )}
                    {(slot.more || 0) > 0 ? (
                      <span className="px-2.5 py-1 rounded-full bg-white/[0.06] text-[11px] text-[var(--text-dim)]">
                        +{slot.more} 项
                      </span>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 3. 历史生成快照（切换展示 / 导出 / 确认删除） */}
      {snapshots.length > 0 ? (
        <div className="glass-card p-5 space-y-3">
          <SectionHeader title="历史天梯快照" badge={`${snapshots.length} 张`} subtitle="可随时回看、直接导出分享图、设为展示或清理" />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {snapshots.map((snap) => (
              <div
                key={snap.id}
                className={[
                  'p-3.5 rounded-2xl border flex items-center justify-between gap-3 text-xs',
                  snap.picked
                    ? 'bg-[rgba(var(--accent-rgb),0.14)] border-[rgba(var(--ink-rgb),0.5)]'
                    : 'bg-white/[0.03] border-[var(--stroke)]',
                ].join(' ')}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <div className="flex -space-x-2 shrink-0">
                    {(snap.thumbs || []).slice(0, 3).map((th, i) => (
                      <img
                        key={`${th}-${i}`}
                        src={transport.resolveMediaUrl(th)}
                        alt=""
                        className="w-8 h-11 rounded object-cover object-top border border-black/60"
                      />
                    ))}
                    {(!snap.thumbs || snap.thumbs.length === 0) ? (
                      <div className="w-8 h-11 rounded bg-white/[0.06] flex items-center justify-center">
                        <History className="w-3.5 h-3.5 text-[var(--text-faint)]" />
                      </div>
                    ) : null}
                  </div>
                  <div className="min-w-0">
                    <div className="font-bold text-white truncate">{snap.title}</div>
                    <div className="text-[11px] text-[var(--text-dim)] truncate">{snap.summary}</div>
                    <div className="text-[10px] text-[var(--text-faint)] tabular-nums">
                      {String(snap.created_at || '').slice(0, 16).replace('T', ' ')}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    title="导出此快照分享图"
                    disabled={exporting}
                    onClick={() => void handleExportSnapshot(snap.id, snap.title)}
                    className="p-1.5 rounded-full bg-white/[0.06] hover:bg-white/15 text-white/80 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" />
                  </button>
                  {snap.picked ? (
                    <span className="px-2 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[11px] flex items-center gap-1">
                      <Check className="w-3 h-3" /> 展示中
                    </span>
                  ) : (
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        await pickTierSnapshotV1(snap.id);
                        pushToast(`已切换展示「${snap.title}」`, 'accent');
                        await Promise.all([refetchCurrent(), refetchSnaps()]);
                      }}
                    >
                      设为展示
                    </GlassCapsule>
                  )}
                  {confirmDeleteId === snap.id ? (
                    <button
                      type="button"
                      onClick={async () => {
                        await deleteTierSnapshotV1(snap.id);
                        setConfirmDeleteId(null);
                        pushToast('已删除该历史快照', 'info');
                        await Promise.all([refetchCurrent(), refetchSnaps()]);
                      }}
                      className="px-2 py-1 rounded-full bg-rose-500/80 text-white text-[10px] font-semibold cursor-pointer"
                    >
                      确认删
                    </button>
                  ) : (
                    <button
                      type="button"
                      title="删除快照"
                      onClick={() => setConfirmDeleteId(snap.id)}
                      className="p-1.5 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
};
