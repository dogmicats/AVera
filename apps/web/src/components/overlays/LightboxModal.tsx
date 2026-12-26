import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { ChevronLeft, ChevronRight, ExternalLink, Play, X, ZoomIn, ZoomOut } from 'lucide-react';
import { MemoryImage } from '@/components/MemoryImage';
import { useReplayMoment } from '@/components/PersonalMemory';
import { transport } from '@/adapters/transport';
import { formatTime } from '@/adapters/player';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { GlassCapsule, GlassIconButton } from '@/components/ui/GlassKit';
import { ExploreStill, type ExploreStillSelectPayload } from './ExploreStill';

type LightboxState = NonNullable<ReturnType<typeof useApp>['lightbox']>;

interface ExploreReturnSnapshot {
  originLocationKey: string;
  originPath: string;
  scope: string;
  lightbox: LightboxState;
  stillKey: string;
  groupKey: string;
  scrollLeft: number;
  leftOrigin: boolean;
}

interface PendingExploreRestore {
  stillKey: string;
  groupKey: string;
  scrollLeft: number;
}

export const LightboxModal: React.FC = () => {
  const {
    authUser,
    connected,
    bossMode,
    transportCfg,
    lightbox,
    openLightbox,
    closeLightbox,
    stepLightbox,
    pushToast,
  } = useApp();
  const navigate = useNavigate();
  const location = useLocation();
  const navigationType = useNavigationType();
  const [zoomed, setZoomed] = useState(false);

  const [exploreExpanded, setExploreExpanded] = useState(false);
  const [selectedGroupKey, setSelectedGroupKey] = useState<string | null>(null);
  const [restoreScrollLeft, setRestoreScrollLeft] = useState<number | null>(null);
  const [restoreTick, setRestoreTick] = useState(0);

  const scope = authUser ? getAccountSessionKey(authUser, transportCfg) : "";
  const canExplore =
    Boolean(authUser) &&
    connected &&
    !bossMode &&
    !transport.isDemoMode() &&
    Boolean(scope);

  const currentPath = `${location.pathname}${location.search}${location.hash}`;
  const returnSnapRef = useRef<ExploreReturnSnapshot | null>(null);
  const pendingRestoreRef = useRef<PendingExploreRestore | null>(null);
  const openLightboxRef = useRef(openLightbox);
  openLightboxRef.current = openLightbox;
  const prevScopeRef = useRef(scope);

  const cur = lightbox ? lightbox.images[lightbox.index] : undefined;
  const stillItemId =
    cur &&
    typeof cur.metadataId === 'number' &&
    Number.isInteger(cur.metadataId) &&
    cur.metadataId > 0
      ? cur.metadataId
      : null;
  const stillIndex =
    cur &&
    typeof cur.stillIndex === 'number' &&
    Number.isInteger(cur.stillIndex) &&
    cur.stillIndex >= 0
      ? cur.stillIndex
      : null;
  const currentStillKey =
    canExplore && stillItemId !== null
      ? `${scope}:${stillItemId}:${stillIndex ?? -1}`
      : null;

  useEffect(() => {
    setZoomed(false);
  }, [lightbox?.index]);

  // 退出、切账号、老板键、断连或 demo 模式时彻底清理内存条件
  useEffect(() => {
    const scopeChanged = prevScopeRef.current !== scope;
    prevScopeRef.current = scope;
    if (!canExplore || scopeChanged) {
      returnSnapRef.current = null;
      pendingRestoreRef.current = null;
      setExploreExpanded(false);
      setSelectedGroupKey(null);
      setRestoreScrollLeft(null);
    }
  }, [canExplore, scope]);

  // 仅用户 POP 回原 location.key 时自动恢复原图及选择
  useEffect(() => {
    const snap = returnSnapRef.current;
    if (!snap) return;

    if (!canExplore || snap.scope !== scope) {
      returnSnapRef.current = null;
      pendingRestoreRef.current = null;
      return;
    }

    if (!snap.leftOrigin) {
      if (location.key !== snap.originLocationKey) {
        snap.leftOrigin = true;
      }
      return;
    }

    if (
      navigationType === 'POP' &&
      location.key === snap.originLocationKey &&
      currentPath === snap.originPath
    ) {
      returnSnapRef.current = null;
      pendingRestoreRef.current = {
        stillKey: snap.stillKey,
        groupKey: snap.groupKey,
        scrollLeft: snap.scrollLeft,
      };
      setRestoreTick((t) => t + 1);
      openLightboxRef.current(snap.lightbox.images, snap.lightbox.index);
    }
  }, [location.key, currentPath, navigationType, canExplore, scope]);

  // 换图或关闭时清临时条件；POP 恢复时应用保存的展开与选项
  useEffect(() => {
    const pending = pendingRestoreRef.current;
    if (currentStillKey && pending && pending.stillKey === currentStillKey) {
      pendingRestoreRef.current = null;
      setExploreExpanded(true);
      setSelectedGroupKey(pending.groupKey);
      setRestoreScrollLeft(pending.scrollLeft);
      return;
    }
    if (!currentStillKey && pending) {
      return;
    }
    pendingRestoreRef.current = null;
    if (
      returnSnapRef.current &&
      !returnSnapRef.current.leftOrigin &&
      currentStillKey &&
      currentStillKey !== returnSnapRef.current.stillKey
    ) {
      returnSnapRef.current = null;
    }
    setExploreExpanded(false);
    setSelectedGroupKey(null);
    setRestoreScrollLeft(null);
  }, [currentStillKey, restoreTick]);

  useEffect(() => {
    if (!lightbox || bossMode) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (e.key === 'Escape') {
        if (exploreExpanded) setExploreExpanded(false);
        else closeLightbox();
      } else if (e.key === 'ArrowRight') {
        stepLightbox(1);
      } else if (e.key === 'ArrowLeft') {
        stepLightbox(-1);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [lightbox, bossMode, exploreExpanded, closeLightbox, stepLightbox]);

  const handleScrollRestored = useCallback(() => {
    setRestoreScrollLeft(null);
  }, []);

  const handleSelectExploreItem = useCallback(
    ({ itemId, groupKey, scrollLeft }: ExploreStillSelectPayload) => {
      if (!canExplore || !lightbox || !currentStillKey) return;
      const targetPath = `/item/${itemId}`;
      if (stillItemId !== null && itemId !== stillItemId) {
        returnSnapRef.current = {
          originLocationKey: location.key,
          originPath: currentPath,
          scope,
          lightbox: {
            images: [...lightbox.images],
            index: lightbox.index,
          },
          stillKey: currentStillKey,
          groupKey,
          scrollLeft,
          leftOrigin: false,
        };
      } else {
        returnSnapRef.current = null;
      }
      closeLightbox();
      navigate(targetPath);
    },
    [
      canExplore,
      lightbox,
      currentStillKey,
      stillItemId,
      location.key,
      currentPath,
      scope,
      closeLightbox,
      navigate,
    ],
  );

  const handleNavigateGallery = useCallback(
    (termIds: string[]) => {
      const clean = termIds.map((t) => t.trim()).filter(Boolean);
      if (clean.length === 0) return;
      returnSnapRef.current = null;
      closeLightbox();
      navigate(`/discover?tab=gallery&gterms=${clean.map((id) => encodeURIComponent(id)).join(',')}`);
    },
    [closeLightbox, navigate],
  );

  const replay = useReplayMoment(`${location.key}:${cur?.url ?? ''}:${lightbox?.index ?? ''}`);
  const verification = useRef<AbortController | null>(null);
  useEffect(() => () => verification.current?.abort(), [cur, location.key, canExplore, scope]);
  if (!lightbox || !cur || bossMode) return null;

  const jump = async () => {
    if (!cur.metadataId || cur.timestampSec === undefined) return;
    const ms = cur.momentMs ?? Math.round(cur.timestampSec * 1000);
    if (cur.picked && !transport.isDemoMode()) {
      await replay(cur.metadataId, 'pick', 0, cur.fileKey, ms, closeLightbox);
      return;
    }
    if (cur.revision) {
      const controller = new AbortController();
      verification.current?.abort();
      verification.current = controller;
      try {
        const result = await transport.request<{ ok: boolean }>(`/api/v1/memories/${cur.metadataId}/preview`, {
          method: 'POST', signal: controller.signal,
          body: JSON.stringify({ source_id: Number(cur.fileKey?.replace(/^f/, '')), ms, revision: cur.revision }),
        });
        if (!result?.ok) throw new Error('changed');
        if (controller.signal.aborted) return;
      } catch {
        if (!controller.signal.aborted) pushToast('这版影片有变化，请重新打开影片再试。', 'info');
        return;
      }
    }
    closeLightbox();
    const key = cur.fileKey ? `&key=${encodeURIComponent(cur.fileKey)}` : '';
    navigate(`/play/${cur.metadataId}?t=${ms / 1000}${key}`);
  };

  return (
    <div
      className="fixed inset-0 z-[70] bg-black/90 backdrop-blur-lg flex flex-col justify-between p-4 md:p-6 select-none overflow-x-hidden"
      onClick={closeLightbox}
    >
      {/* 顶栏 */}
      <div className="flex items-center justify-between gap-3 z-10" onClick={(e) => e.stopPropagation()}>
        <div className="min-w-0">
          <div className="text-xs font-bold text-[var(--ink)] tabular-nums truncate">
            {lightbox.index + 1} / {lightbox.images.length} {cur.title ? `· ${cur.title}` : ''}
          </div>
          {cur.subtitle ? <div className="text-xs text-[var(--text-dim)] truncate">{cur.subtitle}</div> : null}
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {cur.metadataId && cur.timestampSec !== undefined ? (
            <GlassCapsule
              size="sm"
              onClick={() => void jump()}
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
      <div className="flex-1 min-h-0 relative flex items-center justify-center overflow-auto my-3">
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

        <MemoryImage
          url={cur.url}
          alt={cur.title || ''}
          onClick={(e) => {
            e.stopPropagation();
            setZoomed((z) => !z);
          }}
          className={[
            'rounded-2xl shadow-2xl transition-transform duration-300 cursor-zoom-in',
            zoomed
              ? 'max-w-none scale-150 cursor-zoom-out'
              : exploreExpanded
                ? 'max-h-full max-w-[92vw] object-contain'
                : 'max-h-[80vh] max-w-[92vw] object-contain',
          ].join(' ')}
        />
      </div>

      {/* 底部「画面元素」与「沿这张找」轻入口（有预置标签即刻 0ms 展示；缩放查看时自动隐藏以免遮挡） */}
      {canExplore && ((cur.galleryTerms && cur.galleryTerms.length > 0) || stillItemId !== null) ? (
        <ExploreStill
          itemId={stillItemId ?? 0}
          stillIndex={stillIndex ?? -1}
          originalUrl={cur.url}
          scope={scope}
          enabled={canExplore}
          hidden={zoomed}
          initialGalleryTerms={cur.galleryTerms}
          expanded={exploreExpanded}
          selectedGroupKey={selectedGroupKey}
          restoreScrollLeft={restoreScrollLeft}
          onExpandedChange={setExploreExpanded}
          onGroupKeyChange={setSelectedGroupKey}
          onScrollRestored={handleScrollRestored}
          onSelectItem={handleSelectExploreItem}
          onNavigateGallery={handleNavigateGallery}
        />
      ) : null}
    </div>
  );
};
