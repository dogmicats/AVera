import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronLeft, ChevronRight, ExternalLink, Play, X, ZoomIn, ZoomOut } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { formatTime } from '@/adapters/player';
import { useApp } from '@/state/appStore';
import { GlassCapsule, GlassIconButton } from '@/components/ui/GlassKit';

export const LightboxModal: React.FC = () => {
  const { lightbox, closeLightbox, stepLightbox } = useApp();
  const navigate = useNavigate();
  const [zoomed, setZoomed] = useState(false);

  useEffect(() => {
    setZoomed(false);
  }, [lightbox?.index]);

  useEffect(() => {
    if (!lightbox) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeLightbox();
      else if (e.key === 'ArrowRight') stepLightbox(1);
      else if (e.key === 'ArrowLeft') stepLightbox(-1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [lightbox, closeLightbox, stepLightbox]);

  if (!lightbox) return null;
  const cur = lightbox.images[lightbox.index];
  if (!cur) return null;

  return (
    <div
      className="fixed inset-0 z-[70] bg-black/90 backdrop-blur-lg flex flex-col justify-between p-4 md:p-6 select-none"
      onClick={closeLightbox}
    >
      {/* 顶栏 */}
      <div className="flex items-center justify-between gap-3 z-10" onClick={(e) => e.stopPropagation()}>
        <div className="min-w-0">
          <div className="text-xs font-bold text-[var(--ink)] tabular-nums">
            {lightbox.index + 1} / {lightbox.images.length} {cur.title ? `· ${cur.title}` : ''}
          </div>
          {cur.subtitle ? <div className="text-xs text-[var(--text-dim)] truncate">{cur.subtitle}</div> : null}
        </div>
        <div className="flex items-center gap-2">
          {cur.metadataId && cur.timestampSec !== undefined ? (
            <GlassCapsule
              size="sm"
              onClick={() => {
                closeLightbox();
                navigate(`/play/${cur.metadataId}?t=${Math.floor(cur.timestampSec!)}`);
              }}
            >
              <Play className="w-3.5 h-3.5 fill-current" /> 跳至 {formatTime(cur.timestampSec)}
            </GlassCapsule>
          ) : cur.metadataId ? (
            <GlassCapsule
              size="sm"
              onClick={() => {
                closeLightbox();
                navigate(`/item/${cur.metadataId}`);
              }}
            >
              <ExternalLink className="w-3.5 h-3.5" /> 进入影片详情
            </GlassCapsule>
          ) : null}
          <GlassIconButton round onClick={() => setZoomed((z) => !z)} title="缩放查看">
            {zoomed ? <ZoomOut className="w-4 h-4" /> : <ZoomIn className="w-4 h-4" />}
          </GlassIconButton>
          <GlassIconButton round onClick={closeLightbox} title="关闭 (Esc)">
            <X className="w-4 h-4" />
          </GlassIconButton>
        </div>
      </div>

      {/* 中央高清大图 */}
      <div className="flex-1 relative flex items-center justify-center overflow-auto my-3">
        {lightbox.images.length > 1 ? (
          <>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                stepLightbox(-1);
              }}
              className="fixed left-4 top-1/2 -translate-y-1/2 z-20 w-11 h-11 rounded-full glass-capsule flex items-center justify-center cursor-pointer"
            >
              <ChevronLeft className="w-5 h-5" />
            </button>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                stepLightbox(1);
              }}
              className="fixed right-4 top-1/2 -translate-y-1/2 z-20 w-11 h-11 rounded-full glass-capsule flex items-center justify-center cursor-pointer"
            >
              <ChevronRight className="w-5 h-5" />
            </button>
          </>
        ) : null}

        <img
          src={transport.resolveMediaUrl(cur.url)}
          alt={cur.title || ''}
          onClick={(e) => {
            e.stopPropagation();
            setZoomed((z) => !z);
          }}
          className={[
            'rounded-2xl shadow-2xl transition-transform duration-300 cursor-zoom-in',
            zoomed ? 'max-w-none scale-150 cursor-zoom-out' : 'max-h-[80vh] max-w-[92vw] object-contain',
          ].join(' ')}
        />
      </div>
    </div>
  );
};
