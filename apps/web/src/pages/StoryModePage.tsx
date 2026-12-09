import React, { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, BookOpen, Download, Play, RefreshCw, Sparkles } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatMs } from '@/adapters/player';
import { fetchItemDetail, fetchStoryScript } from '@/api/client';
import { AmbientBackdrop, GlassCapsule, GlassIconButton, PrimaryCta, SkeletonBlock } from '@/components/ui/GlassKit';

const STORY_STYLES = [
  { key: 'ultimate', label: '完整小说' },
  { key: 'light_novel', label: '轻小说' },
  { key: 'noir', label: '冷峻电影' },
  { key: 'poetic', label: '诗意散文' },
  { key: 'diary', label: '私密日记' },
  { key: 'script', label: '分镜剧本' },
];

export const StoryModePage: React.FC = () => {
  const { id } = useParams();
  const metaId = Number(id || 0);
  const navigate = useNavigate();

  const [style, setStyle] = useState('ultimate');
  const [regenSeed, setRegenSeed] = useState(0);
  const [plotOnly, setPlotOnly] = useState(false);

  const { data: detail } = useQuery({
    queryKey: ['item', metaId],
    queryFn: () => fetchItemDetail(metaId),
    enabled: metaId > 0,
  });

  const { data: story, isLoading, isFetching } = useQuery({
    queryKey: ['story', metaId, style, regenSeed],
    queryFn: () => fetchStoryScript(metaId, style, regenSeed > 0),
    enabled: metaId > 0,
  });

  const pages = (story?.pages ?? []).filter((p) => !plotOnly || p.kind === 'plot');

  const handleExportHtml = () => {
    if (!story) return;
    const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>${story.story_title || detail?.title || ''}</title><style>body{background:#0B0B0F;color:#F4F4F7;font-family:system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 24px;line-height:1.9}h1{color:#FF9EBF}blockquote{border-left:3px solid #F2C14E;padding-left:14px;color:#F2C14E;margin:16px 0}</style></head><body><h1>${story.story_title || detail?.title || ''}</h1><p>${story.epigraph || ''}</p>${pages
      .map(
        (p) =>
          `<section><h2>${p.title}</h2><p>${p.narration}</p>${p.quote ? `<blockquote>${p.quote}</blockquote>` : ''}</section>`,
      )
      .join('')}</body></html>`;
    const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${detail?.number || metaId}-${style}.html`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="min-h-screen relative pb-20">
      <AmbientBackdrop
        dominant={detail?.palette?.dominant}
        secondary={detail?.palette?.secondary}
      />

      {/* 顶部沉浸阅读栏 */}
      <header className="sticky top-0 z-30 px-4 md:px-8 py-3.5 glass-bar border-b border-[var(--stroke)] flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <GlassIconButton round onClick={() => navigate(-1)} title="返回">
            <ArrowLeft className="w-4 h-4" />
          </GlassIconButton>
          <div className="min-w-0">
            <div className="text-xs font-bold text-[var(--ink)] flex items-center gap-1.5">
              <BookOpen className="w-3.5 h-3.5" /> 视觉小说 · {detail?.number}
            </div>
            <div className="text-sm font-semibold text-white truncate">
              {story?.story_title || detail?.title}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {STORY_STYLES.map((st) => (
            <GlassCapsule key={st.key} size="sm" active={style === st.key} onClick={() => setStyle(st.key)}>
              {st.label}
            </GlassCapsule>
          ))}
          <GlassCapsule size="sm" active={plotOnly} onClick={() => setPlotOnly((v) => !v)}>
            只读剧情幕
          </GlassCapsule>
          <GlassCapsule size="sm" onClick={() => setRegenSeed((n) => n + 1)} disabled={isFetching}>
            <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? 'animate-spin' : ''}`} /> 重写
          </GlassCapsule>
          <GlassCapsule size="sm" onClick={handleExportHtml}>
            <Download className="w-3.5 h-3.5" /> 导出
          </GlassCapsule>
        </div>
      </header>

      {/* 阅读器主体 */}
      <div className="relative z-10 max-w-3xl mx-auto px-5 pt-10 space-y-12">
        {/* 扉页 */}
        <div className="text-center space-y-4 pb-8 border-b border-[var(--stroke)]">
          <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[var(--soft)] text-[var(--ink)] text-xs font-semibold">
            <Sparkles className="w-3.5 h-3.5" /> {STORY_STYLES.find((s) => s.key === style)?.label}
            {story?.word_count ? ` · 约 ${story.word_count} 字` : ''}
          </div>
          <h1 className="text-2xl md:text-4xl font-bold text-white leading-tight">
            {story?.story_title || detail?.title}
          </h1>
          {story?.epigraph ? (
            <p className="text-sm text-[var(--gold)] max-w-xl mx-auto leading-relaxed">
              {story.epigraph}
            </p>
          ) : null}
          <div className="pt-2">
            <PrimaryCta size="sm" onClick={() => navigate(`/play/${metaId}`)}>
              <Play className="w-3.5 h-3.5 fill-current" /> 随时切回正片观看
            </PrimaryCta>
          </div>
        </div>

        {isLoading ? (
          <div className="space-y-6">
            <SkeletonBlock className="h-64 rounded-3xl" />
            <SkeletonBlock className="h-44 rounded-3xl" />
          </div>
        ) : (
          pages.map((p) => (
            <article key={p.idx} className="space-y-5">
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-xl font-bold text-white">{p.title}</h2>
                <GlassCapsule
                  size="sm"
                  onClick={() => navigate(`/play/${metaId}?t=${Math.floor(p.start_ms / 1000)}`)}
                >
                  <Play className="w-3 h-3 fill-current" /> 跳至 {formatMs(p.start_ms)}
                </GlassCapsule>
              </div>

              {p.thumb ? (
                <div
                  onClick={() => navigate(`/play/${metaId}?t=${Math.floor(p.start_ms / 1000)}`)}
                  className="rounded-3xl overflow-hidden border border-[var(--stroke-hi)] shadow-2xl cursor-pointer group"
                >
                  <img
                    src={transport.resolveMediaUrl(p.thumb)}
                    alt={p.title}
                    className="w-full aspect-video object-cover group-hover:scale-[1.02] transition-transform duration-500"
                  />
                </div>
              ) : null}

              {p.context ? (
                <p className="text-xs text-[var(--text-dim)] leading-relaxed">{p.context}</p>
              ) : null}

              <p className="text-[16px] text-[var(--text-primary)]/95 leading-9 tracking-wide whitespace-pre-wrap">
                {p.narration}
              </p>

              {p.quote ? (
                <blockquote className="pl-4 py-1 border-l-2 border-[var(--gold)] text-[15px] text-[var(--gold)] font-medium leading-relaxed">
                  {p.quote}
                </blockquote>
              ) : null}
            </article>
          ))
        )}
      </div>
    </div>
  );
};
