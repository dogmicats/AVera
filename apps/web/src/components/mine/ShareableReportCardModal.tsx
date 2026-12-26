import React, { useMemo, useState } from 'react';
import { Download, ShieldCheck, Sparkles, Flame, X } from 'lucide-react';
import { GlassCapsule } from '@/components/ui/GlassKit';
import type { SatisfactionLabelMode } from '@/components/ui/SatisfactionButton';

export interface ShareReportPayload {
  year: number;
  personaTitle: string;
  personaSubtitle: string;
  totalHours: number;
  totalFilms: number;
  activeDays: number;
  maxStreak: number;
  satCount: number;
  satUniqueFilms: number;
  avgMinute: number;
  peakHour: number;
  hourCurve: number[];
  topTags: string[];
}

function formatPeakHour(hr: number): string {
  if (hr < 0 || hr > 23) return '深夜时段';
  const next = (hr + 1) % 24;
  return `${String(hr).padStart(2, '0')}:00 – ${String(next).padStart(2, '0')}:00`;
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function renderReportPng(data: ShareReportPayload, mode: SatisfactionLabelMode): string {
  const W = 1080;
  const H = 1440;
  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext('2d');
  if (!ctx) return '';

  // Obsidian ambient background
  const bg = ctx.createLinearGradient(0, 0, W, H);
  bg.addColorStop(0, '#0d0c14');
  bg.addColorStop(0.55, '#151120');
  bg.addColorStop(1, '#0b0a10');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  // Rose & violet ambient glow orbs
  const glow1 = ctx.createRadialGradient(220, 220, 20, 220, 220, 520);
  glow1.addColorStop(0, 'rgba(244, 63, 94, 0.28)');
  glow1.addColorStop(1, 'rgba(244, 63, 94, 0)');
  ctx.fillStyle = glow1;
  ctx.fillRect(0, 0, W, H);

  const glow2 = ctx.createRadialGradient(880, 1080, 20, 880, 1080, 520);
  glow2.addColorStop(0, 'rgba(139, 92, 246, 0.22)');
  glow2.addColorStop(1, 'rgba(139, 92, 246, 0)');
  ctx.fillStyle = glow2;
  ctx.fillRect(0, 0, W, H);

  const isDirect = mode === 'direct';
  const titleText = isDirect ? `${data.year} 年度社保战报` : `${data.year} 年度心动高光报告`;
  const satMetricLabel = isDirect ? '累计社保打卡' : '累计心动高光';
  const peakMinuteLabel = isDirect ? '平均交卷时刻' : '平均高光时刻';

  // Header badge
  ctx.fillStyle = 'rgba(255,255,255,0.08)';
  drawRoundedRect(ctx, 72, 72, 340, 50, 25);
  ctx.fill();
  ctx.strokeStyle = 'rgba(255,255,255,0.16)';
  ctx.lineWidth = 1.5;
  ctx.stroke();

  ctx.fillStyle = '#fda4af';
  ctx.font = '600 22px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText('AVera · 隐私脱敏战报', 102, 105);

  // Main title
  ctx.fillStyle = '#ffffff';
  ctx.font = '800 58px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText(titleText, 72, 205);

  // Persona Card
  ctx.fillStyle = 'rgba(255,255,255,0.05)';
  drawRoundedRect(ctx, 72, 248, W - 144, 210, 32);
  ctx.fill();
  ctx.strokeStyle = 'rgba(244, 63, 94, 0.35)';
  ctx.lineWidth = 2;
  ctx.stroke();

  ctx.fillStyle = 'rgba(255,255,255,0.55)';
  ctx.font = '500 24px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText('你的专属观影人格', 112, 304);

  ctx.fillStyle = '#fff1f2';
  ctx.font = '800 48px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText(data.personaTitle, 112, 372);

  ctx.fillStyle = 'rgba(255,255,255,0.72)';
  ctx.font = '400 24px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText(data.personaSubtitle.slice(0, 36), 112, 424);

  // 2x2 Bento KPI Grid
  const cards = [
    { label: '年度沉浸时长', val: `${data.totalHours.toFixed(1)} h`, sub: `累计看过 ${data.totalFilms} 部作品` },
    { label: satMetricLabel, val: `${data.satCount} 次`, sub: `分布于 ${data.satUniqueFilms} 部私藏` },
    { label: '活跃天数 / 最长连看', val: `${data.activeDays} 天`, sub: `最长连续 ${data.maxStreak} 天打卡` },
    {
      label: peakMinuteLabel,
      val: data.avgMinute > 0 ? `第 ${Math.round(data.avgMinute)} 分` : '待片内打卡',
      sub:
        data.avgMinute <= 0
          ? data.peakHour >= 0
            ? `常在 ${String(data.peakHour).padStart(2, '0')}:00 时段打卡 · 播放时打卡记分钟`
            : '播放视频时点打卡可记录片内分钟'
          : data.peakHour >= 0
            ? `常在 ${String(data.peakHour).padStart(2, '0')}:00 时段打卡`
            : '按播放器内打卡时刻统计',
    },
  ];
  const cardW = (W - 144 - 28) / 2;
  const cardH = 190;
  cards.forEach((c, idx) => {
    const col = idx % 2;
    const row = Math.floor(idx / 2);
    const x = 72 + col * (cardW + 28);
    const y = 492 + row * (cardH + 26);
    ctx.fillStyle = idx === 1 ? 'rgba(244, 63, 94, 0.14)' : 'rgba(255,255,255,0.045)';
    drawRoundedRect(ctx, x, y, cardW, cardH, 28);
    ctx.fill();
    ctx.strokeStyle = idx === 1 ? 'rgba(251, 113, 133, 0.42)' : 'rgba(255,255,255,0.1)';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    ctx.fillStyle = idx === 1 ? '#fda4af' : 'rgba(255,255,255,0.58)';
    ctx.font = '600 22px system-ui, -apple-system, "Segoe UI", sans-serif';
    ctx.fillText(c.label, x + 32, y + 52);

    ctx.fillStyle = '#ffffff';
    ctx.font = '800 46px system-ui, -apple-system, "Segoe UI", sans-serif';
    ctx.fillText(c.val, x + 32, y + 118);

    ctx.fillStyle = 'rgba(255,255,255,0.52)';
    ctx.font = '400 21px system-ui, -apple-system, "Segoe UI", sans-serif';
    ctx.fillText(c.sub, x + 32, y + 158);
  });

  // 24h Rhythm Chart Card
  const chartY = 936;
  ctx.fillStyle = 'rgba(255,255,255,0.04)';
  drawRoundedRect(ctx, 72, chartY, W - 144, 240, 28);
  ctx.fill();
  ctx.strokeStyle = 'rgba(255,255,255,0.1)';
  ctx.stroke();

  ctx.fillStyle = '#ffffff';
  ctx.font = '600 24px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText('24 小时深夜作息波形', 106, chartY + 48);

  const curve = data.hourCurve.length === 24 ? data.hourCurve : Array(24).fill(0);
  const maxV = Math.max(1, ...curve);
  const barAreaX = 106;
  const barAreaW = W - 212;
  const barW = barAreaW / 24 - 8;
  const baseLine = chartY + 195;
  curve.forEach((v, hr) => {
    const h = v > 0 ? Math.max(14, Math.round((v / maxV) * 118)) : 8;
    const x = barAreaX + hr * (barAreaW / 24);
    const barGrad = ctx.createLinearGradient(x, baseLine - h, x, baseLine);
    barGrad.addColorStop(0, v > 0 ? '#fb7185' : 'rgba(255,255,255,0.12)');
    barGrad.addColorStop(1, v > 0 ? '#8b5cf6' : 'rgba(255,255,255,0.06)');
    ctx.fillStyle = barGrad;
    drawRoundedRect(ctx, x, baseLine - h, barW, h, 6);
    ctx.fill();
    if (hr % 4 === 0) {
      ctx.fillStyle = 'rgba(255,255,255,0.45)';
      ctx.font = '500 18px system-ui, -apple-system, "Segoe UI", sans-serif';
      ctx.fillText(`${hr}h`, x, baseLine + 26);
    }
  });

  // Abstract Style Tags (no titles / no covers)
  const tagY = 1210;
  ctx.fillStyle = 'rgba(255,255,255,0.55)';
  ctx.font = '500 22px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText('年度口味关键词（已隐藏全部封面与片名）', 72, tagY);

  let curX = 72;
  const safeTags = (data.topTags.length ? data.topTags : ['深夜沉浸', '高光重温', '私藏精选']).slice(0, 6);
  ctx.font = '600 24px system-ui, -apple-system, "Segoe UI", sans-serif';
  for (const tg of safeTags) {
    const label = `# ${tg}`;
    const tw = Math.min(280, ctx.measureText(label).width + 44);
    if (curX + tw > W - 72) break;
    ctx.fillStyle = 'rgba(255,255,255,0.08)';
    drawRoundedRect(ctx, curX, tagY + 24, tw, 50, 25);
    ctx.fill();
    ctx.fillStyle = '#f8fafc';
    ctx.fillText(label, curX + 22, tagY + 57);
    curX += tw + 14;
  }

  // Footer Watermark
  ctx.fillStyle = 'rgba(255,255,255,0.38)';
  ctx.font = '500 20px system-ui, -apple-system, "Segoe UI", sans-serif';
  ctx.fillText('Generated locally by AVera · 零封面 · 零片名 · 安全分享', 72, H - 56);

  return canvas.toDataURL('image/png');
}

export const ShareableReportCardModal: React.FC<{
  open: boolean;
  onClose: () => void;
  data: ShareReportPayload;
  defaultMode: SatisfactionLabelMode;
}> = ({ open, onClose, data, defaultMode }) => {
  const [cardMode, setCardMode] = useState<SatisfactionLabelMode>(defaultMode);
  const [downloading, setDownloading] = useState(false);

  React.useEffect(() => {
    if (!open) return;
    setCardMode(defaultMode);
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, defaultMode, onClose]);

  const maxHourVal = useMemo(() => Math.max(1, ...(data.hourCurve.length ? data.hourCurve : [1])), [data.hourCurve]);

  if (!open) return null;

  const handleDownload = () => {
    setDownloading(true);
    try {
      const url = renderReportPng(data, cardMode);
      if (!url) return;
      const a = document.createElement('a');
      a.href = url;
      a.download = `avera-report-${data.year}-${cardMode}.png`;
      a.click();
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-md p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg max-h-[92vh] overflow-y-auto rounded-3xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] edge-light p-5 shadow-2xl space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <h3 className="text-base font-bold text-white">一键脱敏战报卡片</h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="p-1.5 rounded-full bg-white/[0.08] hover:bg-white/[0.16] text-white/80 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 text-emerald-300">
            <ShieldCheck className="w-4 h-4" /> 已自动隐藏全部封面、番号与片名，可放心晒图
          </span>
          <div className="flex items-center gap-1">
            <GlassCapsule size="sm" active={cardMode === 'direct'} onClick={() => setCardMode('direct')}>
              <Flame className="w-3 h-3 text-rose-400" /> 直球版
            </GlassCapsule>
            <GlassCapsule size="sm" active={cardMode === 'subtle'} onClick={() => setCardMode('subtle')}>
              <Sparkles className="w-3 h-3 text-[var(--gold)]" /> 隐晦版
            </GlassCapsule>
          </div>
        </div>

        {/* Live Poster Preview */}
        <div
          className="rounded-3xl p-5 border border-[rgba(244,63,94,0.3)] space-y-4 relative overflow-hidden"
          style={{
            background:
              'radial-gradient(circle at 18% 12%, rgba(244,63,94,0.22), transparent 52%), radial-gradient(circle at 88% 85%, rgba(139,92,246,0.20), transparent 52%), #100e17',
          }}
        >
          <div className="flex items-center justify-between">
            <span className="px-2.5 py-1 rounded-full bg-white/10 text-[10px] font-semibold text-rose-200 tracking-wide">
              AVera · 隐私脱敏战报
            </span>
            <span className="text-[11px] text-[var(--text-faint)] tabular-nums">{data.year}</span>
          </div>

          <div>
            <div className="text-lg font-extrabold text-white">
              {cardMode === 'direct' ? `${data.year} 年度社保战报` : `${data.year} 年度心动高光报告`}
            </div>
            <div className="mt-2 p-3.5 rounded-2xl bg-white/[0.05] border border-white/10">
              <div className="text-[10px] text-[var(--text-faint)]">专属观影人格</div>
              <div className="text-base font-bold text-rose-100 mt-0.5">{data.personaTitle}</div>
              <div className="text-[11px] text-[var(--text-dim)] mt-0.5">{data.personaSubtitle}</div>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2.5 text-xs">
            <div className="p-3 rounded-2xl bg-white/[0.05] border border-white/10">
              <div className="text-[10px] text-[var(--text-dim)]">年度沉浸时长</div>
              <div className="text-lg font-extrabold text-white mt-0.5 tabular-nums">{data.totalHours.toFixed(1)} h</div>
              <div className="text-[10px] text-[var(--text-faint)]">{data.totalFilms} 部作品</div>
            </div>
            <div className="p-3 rounded-2xl bg-rose-500/15 border border-rose-400/35">
              <div className="text-[10px] text-rose-200">
                {cardMode === 'direct' ? '累计社保打卡' : '累计心动高光'}
              </div>
              <div className="text-lg font-extrabold text-white mt-0.5 tabular-nums">{data.satCount} 次</div>
              <div className="text-[10px] text-rose-200/75">涉及 {data.satUniqueFilms} 部私藏</div>
            </div>
            <div className="p-3 rounded-2xl bg-white/[0.05] border border-white/10">
              <div className="text-[10px] text-[var(--text-dim)]">活跃 / 最长连看</div>
              <div className="text-lg font-extrabold text-white mt-0.5 tabular-nums">{data.activeDays} 天</div>
              <div className="text-[10px] text-[var(--text-faint)]">最长连续 {data.maxStreak} 天</div>
            </div>
            <div className="p-3 rounded-2xl bg-white/[0.05] border border-white/10">
              <div className="text-[10px] text-[var(--text-dim)]">
                {cardMode === 'direct' ? '平均交卷时刻' : '平均高光时刻'}
              </div>
              <div className="text-lg font-extrabold text-white mt-0.5 tabular-nums">
                {data.avgMinute > 0 ? `第 ${Math.round(data.avgMinute)} 分` : '待片内打卡'}
              </div>
              <div className="text-[10px] text-[var(--text-faint)]">
                {data.avgMinute <= 0
                  ? data.peakHour >= 0
                    ? `常在 ${String(data.peakHour).padStart(2, '0')}:00 时段打卡 · 播放时打卡记分钟`
                    : '播放视频时点打卡可记录片内分钟'
                  : data.peakHour >= 0
                    ? `常在 ${String(data.peakHour).padStart(2, '0')}:00 时段打卡`
                    : '按播放器内打卡时刻统计'}
              </div>
            </div>
          </div>

          {/* Mini 24h wave */}
          <div className="p-3 rounded-2xl bg-white/[0.04] border border-white/10 space-y-2">
            <div className="text-[10px] text-[var(--text-dim)]">24 小时作息波形</div>
            <div className="grid grid-cols-24 gap-0.5 items-end h-12">
              {(data.hourCurve.length === 24 ? data.hourCurve : Array(24).fill(0)).map((v, hr) => (
                <div
                  key={hr}
                  className="rounded-t-[2px]"
                  style={{
                    height: `${v > 0 ? Math.max(15, Math.round((v / maxHourVal) * 100)) : 8}%`,
                    background:
                      v > 0
                        ? 'linear-gradient(180deg, #fb7185, #8b5cf6)'
                        : 'rgba(255,255,255,0.1)',
                  }}
                />
              ))}
            </div>
          </div>

          {data.topTags.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {data.topTags.slice(0, 6).map((tg) => (
                <span key={tg} className="px-2.5 py-1 rounded-full bg-white/10 text-[11px] text-white/90">
                  # {tg}
                </span>
              ))}
            </div>
          ) : null}
        </div>

        <div className="flex justify-end gap-2">
          <GlassCapsule size="md" onClick={onClose}>
            关闭
          </GlassCapsule>
          <GlassCapsule size="md" active disabled={downloading} onClick={handleDownload}>
            <Download className="w-4 h-4" /> {downloading ? '生成中…' : '保存高清脱敏长图 (PNG)'}
          </GlassCapsule>
        </div>
      </div>
    </div>
  );
};
