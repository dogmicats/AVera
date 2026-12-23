import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Film,
  Folder,
  Loader2,
  Lock,
  RefreshCw,
  RotateCcw,
  Sparkles,
  UserPlus,
  UserRound,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  applySourceCorrectionV1,
  fetchSourceCorrectionContextV1,
  previewSourceCorrectionV1,
  undoSourceCorrectionV1,
  type SourceCorrectionApplyResponse,
  type SourceCorrectionCreatorCandidate,
  type SourceCorrectionWorkCandidate,
} from '@/api/averaV1';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { useApp } from '@/state/appStore';

export interface SourceOptionItem {
  id: number;
  label: string;
  sizeText?: string;
}

interface SourceCorrectionSheetProps {
  sourceId: number | null;
  availableSources?: SourceOptionItem[];
  onClose: () => void;
  onChanged?: () => void;
  onJumpRescrape?: (suggestedNumber: string) => void;
}

type SelectedChoice =
  | { kind: 'work'; candidate: SourceCorrectionWorkCandidate }
  | { kind: 'creator'; candidate: SourceCorrectionCreatorCandidate }
  | { kind: 'new_creator'; name: string }
  | null;

export const SourceCorrectionSheet: React.FC<SourceCorrectionSheetProps> = ({
  sourceId: initialSourceId,
  availableSources,
  onClose,
  onChanged,
  onJumpRescrape,
}) => {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { pushToast, authUser } = useApp();
  const authScope = authUser ? `${authUser.id ?? 'u'}:${authUser.role ?? ''}` : 'guest';

  const [activeSourceId, setActiveSourceId] = useState<number>(initialSourceId ?? 0);
  const [inputTerm, setInputTerm] = useState<string>('');
  const [searchTerm, setSearchTerm] = useState<string>('');
  const [replaceCreatorId, setReplaceCreatorId] = useState<number | null | undefined>(undefined);
  const [choice, setChoice] = useState<SelectedChoice>(null);
  const [siblingsOpen, setSiblingsOpen] = useState<boolean>(false);
  const [selectedExtraIds, setSelectedExtraIds] = useState<Set<number>>(() => new Set());
  const [saveFolderRule, setSaveFolderRule] = useState<boolean>(false);
  const [receipt, setReceipt] = useState<{
    result: SourceCorrectionApplyResponse;
    action: 'move_to_work' | 'set_creator';
    targetCreatorId?: number;
    canonicalKey: string;
    undone?: boolean;
  } | null>(null);
  const [errorMsg, setErrorMsg] = useState<string>('');
  const initializedForSourceRef = useRef<number>(0);

  useEffect(() => {
    if (initialSourceId && initialSourceId > 0) {
      setActiveSourceId(initialSourceId);
    }
  }, [initialSourceId]);

  // Esc key closes sheet cleanly
  useEffect(() => {
    if (!initialSourceId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [initialSourceId, onClose]);

  // Reset per-source selection when switching files
  useEffect(() => {
    initializedForSourceRef.current = 0;
    setChoice(null);
    setSiblingsOpen(false);
    setSelectedExtraIds(new Set());
    setSaveFolderRule(false);
    setReceipt(null);
    setErrorMsg('');
    setReplaceCreatorId(undefined);
  }, [activeSourceId]);

  const contextQuery = useQuery({
    queryKey: ['v1-source-correction-ctx', authScope, activeSourceId],
    queryFn: () => fetchSourceCorrectionContextV1(activeSourceId),
    enabled: activeSourceId > 0,
    staleTime: 0,
    retry: false,
  });

  // Pre-fill suggested term once context loads for this source
  useEffect(() => {
    const ctx = contextQuery.data;
    if (!ctx || initializedForSourceRef.current === ctx.source.id) return;
    initializedForSourceRef.current = ctx.source.id;
    const suggested = (ctx.suggested_term || '').trim();
    setInputTerm(suggested);
    setSearchTerm(suggested);
    if (ctx.current_creators.length === 1) {
      setReplaceCreatorId(ctx.current_creators[0].id);
    } else {
      setReplaceCreatorId(null);
    }
  }, [contextQuery.data]);

  const previewQuery = useQuery({
    queryKey: [
      'v1-source-correction-preview',
      authScope,
      activeSourceId,
      searchTerm,
      siblingsOpen,
      replaceCreatorId ?? null,
    ],
    queryFn: () =>
      previewSourceCorrectionV1(activeSourceId, {
        term: searchTerm,
        include_siblings: siblingsOpen,
        replace_creator_id: replaceCreatorId ?? null,
      }),
    enabled: activeSourceId > 0 && Boolean(contextQuery.data),
    staleTime: 0,
    retry: false,
  });

  const invalidateCatalogCaches = (itemIds: number[] = []) => {
    for (const iid of itemIds) {
      if (iid > 0) {
        for (const k of ['item', 'item-v1', 'streams', 'stream-choice', 'chapters']) {
          void qc.invalidateQueries({ queryKey: [k, iid] });
        }
      }
    }
    for (const k of [
      'browse',
      'home',
      'actors',
      'smart-groups',
      'v1-creators-wall',
      'v1-creators-stories',
      'v1-creators-quick',
      'v1-creator-detail',
      'v1-cn-feed',
      'v1-creator-discover',
      'local-file-matches',
      'v1-source-correction-ctx',
      'v1-source-correction-preview',
    ]) {
      void qc.invalidateQueries({ queryKey: [k] });
    }
  };

  const applyMutation = useMutation({
    mutationFn: async () => {
      const ctx = contextQuery.data;
      const pv = previewQuery.data;
      if (!ctx || !pv || !choice) throw new Error('请先选择一个目标后再确认');
      if (choice.kind === 'work') {
        return applySourceCorrectionV1(activeSourceId, {
          action: 'move_to_work',
          source_version: pv.source_version,
          target_item_id: choice.candidate.item_id,
        });
      }
      const extraIds = Array.from(selectedExtraIds);
      const extraStamps: Record<string, string> = {};
      for (const s of pv.siblings ?? []) {
        if (selectedExtraIds.has(s.item_id)) {
          extraStamps[String(s.item_id)] = s.item_stamp;
        }
      }
      return applySourceCorrectionV1(activeSourceId, {
        action: 'set_creator',
        source_version: pv.source_version,
        item_stamp: pv.item_stamp,
        target_creator_id: choice.kind === 'creator' ? choice.candidate.creator_id : undefined,
        create_creator_name: choice.kind === 'new_creator' ? choice.name : '',
        replace_creator_id: replaceCreatorId ?? null,
        extra_item_ids: extraIds,
        extra_item_stamps: extraStamps,
        save_folder_rule: saveFolderRule,
      });
    },
    onSuccess: (res) => {
      setErrorMsg('');
      const ctx = contextQuery.data;
      const action = choice?.kind === 'work' ? 'move_to_work' : 'set_creator';
      const targetCreatorId = choice?.kind === 'creator' ? choice.candidate.creator_id : undefined;
      setReceipt({
        result: res,
        action,
        targetCreatorId,
        canonicalKey: ctx?.source.canonical_key || '',
      });
      pushToast(res.receipt_text || '修正已完成', 'accent');
      invalidateCatalogCaches([
        ctx?.source.item_id ?? 0,
        choice?.kind === 'work' ? choice.candidate.item_id : 0,
      ]);
      onChanged?.();
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : '修正失败，请重新核对后再试');
    },
  });

  const undoMutation = useMutation({
    mutationFn: (opId: number) => undoSourceCorrectionV1(opId),
    onSuccess: (res) => {
      setErrorMsg('');
      setReceipt((prev) => (prev ? { ...prev, undone: true } : prev));
      pushToast(res.receipt_text || '已撤销本次修正', 'info');
      invalidateCatalogCaches([contextQuery.data?.source.item_id ?? 0]);
      onChanged?.();
    },
    onError: (err) => {
      setErrorMsg(err instanceof Error ? err.message : '无法撤销本次修正，请刷新后核对');
    },
  });

  // Deduplicate siblings by item_id so work counts are exact (never raw video count)
  const siblingWorks = useMemo(() => {
    const raw = previewQuery.data?.siblings ?? [];
    const byItem = new Map<
      number,
      {
        item_id: number;
        title: string;
        files: string[];
        poster_url: string;
        current_creators: Array<{ id: number; name: string }>;
        protected: boolean;
        protected_reason: string;
      }
    >();
    const primaryItemId = contextQuery.data?.source.item_id ?? 0;
    for (const s of raw) {
      if (s.item_id === primaryItemId) continue;
      const existing = byItem.get(s.item_id);
      if (!existing) {
        byItem.set(s.item_id, {
          item_id: s.item_id,
          title: s.title,
          files: [s.file_name],
          poster_url: s.poster_url,
          current_creators: s.current_creators,
          protected: s.protected,
          protected_reason: s.protected_reason,
        });
      } else {
        existing.files.push(s.file_name);
        if (s.protected) {
          existing.protected = true;
          existing.protected_reason = existing.protected_reason || s.protected_reason;
        }
      }
    }
    return Array.from(byItem.values());
  }, [previewQuery.data?.siblings, contextQuery.data?.source.item_id]);

  const editableSiblingIds = useMemo(
    () => siblingWorks.filter((w) => !w.protected).map((w) => w.item_id),
    [siblingWorks],
  );
  const protectedSiblingCount = useMemo(
    () => siblingWorks.filter((w) => w.protected).length,
    [siblingWorks],
  );
  const selectedEditableCount = useMemo(
    () => editableSiblingIds.filter((id) => selectedExtraIds.has(id)).length,
    [editableSiblingIds, selectedExtraIds],
  );
  const unselectedSiblingCount = Math.max(0, siblingWorks.length - selectedEditableCount - protectedSiblingCount);
  const totalTargetWorks = 1 + selectedEditableCount;
  const allFolderSelected =
    Boolean(previewQuery.data?.can_save_folder_rule) &&
    siblingWorks.length === editableSiblingIds.length &&
    selectedEditableCount === editableSiblingIds.length;

  useEffect(() => {
    if (!allFolderSelected && saveFolderRule) {
      setSaveFolderRule(false);
    }
  }, [allFolderSelected, saveFolderRule]);

  if (!initialSourceId || initialSourceId <= 0) return null;

  const ctx = contextQuery.data;
  const pv = previewQuery.data;
  const isCreatorChoice = choice?.kind === 'creator' || choice?.kind === 'new_creator';
  const showSiblingsTrigger =
    isCreatorChoice && Boolean(ctx && ctx.siblings_summary.distinct_other_items > 0);

  const primaryCtaLabel = (() => {
    if (!choice) return '请先选择上方候选项';
    if (choice.kind === 'work') return '确认移到这部作品';
    if (totalTargetWorks > 1) return `确认修正这 ${totalTargetWorks} 部作品`;
    return '确认修正这部作品';
  })();

  const handleRefreshSearch = (e?: React.FormEvent) => {
    e?.preventDefault();
    setErrorMsg('');
    setChoice(null);
    setSearchTerm(inputTerm.trim());
    void previewQuery.refetch();
  };

  const handleRecheck = () => {
    setErrorMsg('');
    setChoice(null);
    setSelectedExtraIds(new Set());
    setSaveFolderRule(false);
    void contextQuery.refetch();
    void previewQuery.refetch();
  };

  const handleOpenResult = () => {
    if (!receipt) return;
    const rawUrl = receipt.result.target_url || '';
    onClose();
    if (receipt.action === 'set_creator') {
      const m = rawUrl.match(/\/actors\/(\d+)/);
      const cid = receipt.targetCreatorId || (m ? Number(m[1]) : 0);
      if (cid > 0) {
        navigate(`/influencers?creator=${cid}`);
        return;
      }
    }
    if (rawUrl) navigate(rawUrl);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="识别错了？"
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-end sm:items-center justify-center sm:p-4"
      onClick={onClose}
    >
      <div
        className="w-full sm:max-w-xl max-h-[90vh] flex flex-col rounded-t-3xl sm:rounded-3xl bg-[#14111D]/98 border border-white/[0.12] shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-white/[0.08] flex items-center justify-between gap-3 shrink-0">
          <div className="min-w-0">
            <h2 className="text-base font-bold text-white">识别错了？</h2>
            <p className="text-[11px] text-[var(--text-dim)] mt-0.5">
              只修正片库归属，绝不改动或删除磁盘原文件
            </p>
          </div>
          <button
            type="button"
            aria-label="关闭"
            onClick={onClose}
            className="p-1.5 rounded-full hover:bg-white/10 text-[var(--text-dim)] hover:text-white cursor-pointer shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {contextQuery.isLoading ? (
            <div className="py-12 flex flex-col items-center gap-2 text-xs text-[var(--text-dim)]">
              <Loader2 className="w-5 h-5 animate-spin text-[var(--ink)]" />
              <span>正在读取文件与归属信息…</span>
            </div>
          ) : contextQuery.isError || !ctx ? (
            <div className="py-8 text-center space-y-3">
              <p className="text-xs text-rose-300">
                {contextQuery.error instanceof Error
                  ? contextQuery.error.message
                  : '暂时无法读取当前文件，请刷新后重试。'}
              </p>
              <GlassCapsule size="sm" onClick={() => void contextQuery.refetch()}>
                <RefreshCw className="w-3.5 h-3.5" /> 重新加载
              </GlassCapsule>
            </div>
          ) : receipt ? (
            /* ==================== 成功回执视图（含精确撤销与查看结果） ==================== */
            <div className="py-4 space-y-4">
              <div
                className={`rounded-2xl p-4 border space-y-2 ${
                  receipt.undone
                    ? 'bg-white/[0.04] border-white/[0.12]'
                    : 'bg-emerald-500/10 border-emerald-400/35'
                }`}
              >
                <div className="flex items-start gap-2.5">
                  <CheckCircle2
                    className={`w-5 h-5 shrink-0 mt-0.5 ${
                      receipt.undone ? 'text-white/60' : 'text-emerald-300'
                    }`}
                  />
                  <div className="space-y-1 min-w-0">
                    <div className="text-sm font-semibold text-white">
                      {receipt.undone ? '已撤销本次修正' : '修正已生效'}
                    </div>
                    <p className="text-xs text-white/85 leading-relaxed">
                      {receipt.undone
                        ? '已精确恢复到修正前的归属状态，你可以重新选择或直接关闭。'
                        : receipt.result.receipt_text}
                    </p>
                  </div>
                </div>
              </div>

              {errorMsg ? (
                <div className="rounded-xl p-3 bg-rose-500/12 border border-rose-400/30 text-xs text-rose-200">
                  {errorMsg}
                </div>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                {!receipt.undone ? (
                  <>
                    <PrimaryCta size="sm" onClick={handleOpenResult}>
                      查看结果 <ExternalLink className="w-3.5 h-3.5" />
                    </PrimaryCta>
                    <GlassCapsule
                      size="sm"
                      disabled={undoMutation.isPending}
                      onClick={() => undoMutation.mutate(receipt.result.op_id)}
                    >
                      <RotateCcw className={`w-3.5 h-3.5 ${undoMutation.isPending ? 'animate-spin' : ''}`} />
                      {undoMutation.isPending ? '撤销中…' : '撤销本次修正'}
                    </GlassCapsule>
                    {receipt.canonicalKey ? (
                      <button
                        type="button"
                        onClick={() => {
                          onClose();
                          navigate(`/admin?tab=organizer&work=${encodeURIComponent(receipt.canonicalKey)}`);
                        }}
                        className="ml-auto text-xs text-[var(--text-dim)] hover:text-white cursor-pointer"
                      >
                        去整理文件 →
                      </button>
                    ) : null}
                  </>
                ) : (
                  <GlassCapsule
                    size="sm"
                    onClick={() => {
                      setReceipt(null);
                      handleRecheck();
                    }}
                  >
                    重新修正
                  </GlassCapsule>
                )}
              </div>
            </div>
          ) : (
            /* ==================== 主修正视图 ==================== */
            <>
              {/* 1. 当前文件与目录信息（多版本时允许先选文件） */}
              <div className="rounded-2xl bg-white/[0.035] border border-white/[0.08] p-3.5 space-y-2 text-xs">
                {availableSources && availableSources.length > 1 ? (
                  <div className="space-y-1.5">
                    <div className="text-[11px] text-[var(--text-dim)]">先确认要修正哪一个文件：</div>
                    <div className="flex flex-wrap gap-1.5">
                      {availableSources.map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => setActiveSourceId(opt.id)}
                          className={`px-2.5 py-1 rounded-full text-[11px] border transition-colors cursor-pointer max-w-full truncate ${
                            opt.id === activeSourceId
                              ? 'bg-[var(--soft)] text-[var(--ink)] border-[rgba(var(--ink-rgb),0.45)] font-medium'
                              : 'bg-white/[0.04] text-white/75 border-white/[0.08] hover:text-white'
                          }`}
                        >
                          {opt.label}
                          {opt.sizeText ? ` · ${opt.sizeText}` : ''}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : null}

                <div className="space-y-1 min-w-0">
                  <div className="flex items-start gap-2 min-w-0">
                    <Film className="w-3.5 h-3.5 text-[var(--ink)] shrink-0 mt-0.5" />
                    <span className="text-white/95 font-medium break-all">{ctx.source.file_name}</span>
                  </div>
                  {ctx.source.folder_name ? (
                    <div className="flex items-start gap-2 min-w-0 text-[11px] text-[var(--text-dim)]">
                      <Folder className="w-3.5 h-3.5 shrink-0 mt-0.5 opacity-70" />
                      <span className="break-all">
                        {ctx.source.library_name ? `${ctx.source.library_name} / ` : ''}
                        {ctx.source.folder_name}
                      </span>
                    </div>
                  ) : null}
                </div>

                {/* 当前归属摘要 + 多合作者精确选择替换对象 */}
                <div className="pt-1.5 border-t border-white/[0.06] flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="text-[var(--text-faint)]">当前归属：</span>
                  <span className="text-white/85 truncate max-w-[16rem]">{ctx.source.title || ctx.source.number}</span>
                  {ctx.current_creators.length > 0 ? (
                    <>
                      <span className="text-white/25">·</span>
                      {ctx.current_creators.map((c) => {
                        const selectedForReplace = replaceCreatorId === c.id;
                        return (
                          <button
                            key={c.id}
                            type="button"
                            title={
                              ctx.current_creators.length > 1
                                ? '点选要替换掉的错误博主（其余合作者会保留）'
                                : '当前博主'
                            }
                            onClick={() => {
                              if (ctx.current_creators.length > 1) {
                                setReplaceCreatorId(selectedForReplace ? null : c.id);
                                setChoice(null);
                              }
                            }}
                            className={`px-2 py-0.5 rounded-full border transition-colors ${
                              ctx.current_creators.length > 1 ? 'cursor-pointer' : 'cursor-default'
                            } ${
                              selectedForReplace
                                ? 'bg-rose-500/20 text-rose-200 border-rose-400/40'
                                : 'bg-white/[0.06] text-white/80 border-white/[0.1]'
                            }`}
                          >
                            {c.name}
                            {selectedForReplace && ctx.current_creators.length > 1 ? '（将替换）' : ''}
                          </button>
                        );
                      })}
                      {ctx.current_creators.length > 1 ? (
                        <span className="text-[10.5px] text-[var(--text-faint)]">
                          点选要换掉的人，其他人保留
                        </span>
                      ) : null}
                    </>
                  ) : null}
                </div>
              </div>

              {/* 2. 可编辑「用于识别的名称」+ 重新识别（仅刷新候选，不改磁盘、不发外站） */}
              <form onSubmit={handleRefreshSearch} className="space-y-1.5">
                <label className="text-xs font-medium text-white/90 block">用于识别的名称</label>
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={inputTerm}
                    onChange={(e) => setInputTerm(e.target.value)}
                    placeholder="删掉多余广告字、改博主名，或贴入正确番号…"
                    maxLength={120}
                    className="flex-1 min-w-0 px-3.5 py-2 rounded-xl bg-black/35 border border-white/[0.14] text-sm text-white placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
                  />
                  <GlassCapsule
                    size="sm"
                    type="submit"
                    disabled={previewQuery.isFetching}
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${previewQuery.isFetching ? 'animate-spin' : ''}`} />
                    重新识别
                  </GlassCapsule>
                </div>
                <p className="text-[11px] text-[var(--text-faint)]">
                  直接删掉广告、日期或合集字样即可刷新候选，不会修改磁盘文件名。
                </p>
              </form>

              {/* 多版本提醒 */}
              {pv?.multi_version_warning ? (
                <div className="rounded-xl px-3 py-2 bg-amber-500/10 border border-amber-400/30 flex items-start gap-2 text-[11.5px] text-amber-200">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>{pv.multi_version_warning}</span>
                </div>
              ) : null}

              {/* 错误提示与一键重新核对 */}
              {errorMsg ? (
                <div
                  role="alert"
                  className="rounded-xl p-3 bg-rose-500/12 border border-rose-400/30 flex items-center justify-between gap-2 text-xs text-rose-200"
                >
                  <span className="leading-relaxed">{errorMsg}</span>
                  <button
                    type="button"
                    onClick={handleRecheck}
                    className="px-2.5 py-1 rounded-full bg-white/10 hover:bg-white/20 text-white shrink-0 cursor-pointer"
                  >
                    重新核对
                  </button>
                </div>
              ) : null}

              {/* 3. 候选结果区（不自动预选，让每张卡直接说明改完会发生什么） */}
              {previewQuery.isFetching && !pv ? (
                <div className="py-8 text-center text-xs text-[var(--text-dim)] flex items-center justify-center gap-2">
                  <Loader2 className="w-4 h-4 animate-spin text-[var(--ink)]" /> 正在片库中查找候选…
                </div>
              ) : pv ? (
                <div className="space-y-3.5">
                  {/* 博主候选 */}
                  {pv.creator_candidates.length > 0 || pv.can_create_creator.allowed ? (
                    <div className="space-y-2">
                      <div className="text-[11.5px] font-medium text-[var(--text-dim)] flex items-center gap-1.5">
                        <UserRound className="w-3.5 h-3.5 text-[var(--ink)]" /> 改归正确博主
                      </div>
                      <div className="space-y-1.5">
                        {pv.creator_candidates.map((c) => {
                          const active =
                            choice?.kind === 'creator' && choice.candidate.creator_id === c.creator_id;
                          return (
                            <button
                              key={c.creator_id}
                              type="button"
                              onClick={() => {
                                setChoice(active ? null : { kind: 'creator', candidate: c });
                                setErrorMsg('');
                              }}
                              className={`w-full text-left p-3 rounded-2xl border transition-all cursor-pointer flex items-start justify-between gap-3 ${
                                active
                                  ? 'bg-[var(--soft)]/80 border-[var(--ink)] ring-1 ring-[var(--ink)]/50'
                                  : 'bg-white/[0.03] border-white/[0.08] hover:bg-white/[0.07]'
                              }`}
                            >
                              <div className="min-w-0 space-y-1">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="text-sm font-semibold text-white">{c.name}</span>
                                  <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                                    已有 {c.item_count} 部
                                  </span>
                                  {c.aliases.length > 0 ? (
                                    <span className="text-[10.5px] text-[var(--text-faint)] truncate max-w-[14rem]">
                                      · {c.aliases.slice(0, 2).join(' / ')}
                                    </span>
                                  ) : null}
                                </div>
                                <p className="text-[11.5px] text-white/75 leading-relaxed">{c.impact_text}</p>
                              </div>
                              <span
                                className={`w-5 h-5 rounded-full border flex items-center justify-center shrink-0 mt-0.5 ${
                                  active
                                    ? 'bg-[var(--accent)] border-transparent text-[var(--on-accent)]'
                                    : 'border-white/25'
                                }`}
                              >
                                {active ? <Check className="w-3 h-3" /> : null}
                              </span>
                            </button>
                          );
                        })}

                        {/* 显式新建博主选项（永不隐式自动创建） */}
                        {pv.can_create_creator.allowed ? (
                          <button
                            type="button"
                            onClick={() => {
                              const active = choice?.kind === 'new_creator';
                              setChoice(
                                active ? null : { kind: 'new_creator', name: pv.can_create_creator.clean_name },
                              );
                              setErrorMsg('');
                            }}
                            className={`w-full text-left p-3 rounded-2xl border transition-all cursor-pointer flex items-start justify-between gap-3 ${
                              choice?.kind === 'new_creator'
                                ? 'bg-[var(--soft)]/80 border-[var(--ink)] ring-1 ring-[var(--ink)]/50'
                                : 'bg-white/[0.025] border-dashed border-white/[0.15] hover:bg-white/[0.06]'
                            }`}
                          >
                            <div className="min-w-0 space-y-1">
                              <div className="flex items-center gap-1.5 text-sm font-semibold text-white">
                                <UserPlus className="w-3.5 h-3.5 text-[var(--ink)]" />
                                新建博主「{pv.can_create_creator.clean_name}」并归属
                              </div>
                              <p className="text-[11.5px] text-white/70">
                                片库里还没有这位博主，确认后将建立新档案并修正归属。
                              </p>
                            </div>
                            <span
                              className={`w-5 h-5 rounded-full border flex items-center justify-center shrink-0 mt-0.5 ${
                                choice?.kind === 'new_creator'
                                  ? 'bg-[var(--accent)] border-transparent text-[var(--on-accent)]'
                                  : 'border-white/25'
                              }`}
                            >
                              {choice?.kind === 'new_creator' ? <Check className="w-3 h-3" /> : null}
                            </span>
                          </button>
                        ) : null}
                      </div>
                    </div>
                  ) : null}

                  {/* 已有作品候选 */}
                  {pv.work_candidates.length > 0 ? (
                    <div className="space-y-2">
                      <div className="text-[11.5px] font-medium text-[var(--text-dim)] flex items-center gap-1.5">
                        <Film className="w-3.5 h-3.5 text-[var(--ink)]" /> 移到片库已有作品
                      </div>
                      <div className="space-y-1.5">
                        {pv.work_candidates.map((w) => {
                          const active = choice?.kind === 'work' && choice.candidate.item_id === w.item_id;
                          const poster = w.poster_url ? transport.resolveMediaUrl(w.poster_url) : '';
                          return (
                            <button
                              key={w.item_id}
                              type="button"
                              onClick={() => {
                                setChoice(active ? null : { kind: 'work', candidate: w });
                                setSiblingsOpen(false);
                                setSelectedExtraIds(new Set());
                                setSaveFolderRule(false);
                                setErrorMsg('');
                              }}
                              className={`w-full text-left p-2.5 rounded-2xl border transition-all cursor-pointer flex items-center gap-3 ${
                                active
                                  ? 'bg-[var(--soft)]/80 border-[var(--ink)] ring-1 ring-[var(--ink)]/50'
                                  : 'bg-white/[0.03] border-white/[0.08] hover:bg-white/[0.07]'
                              }`}
                            >
                              <div className="w-12 h-16 rounded-lg overflow-hidden bg-black/40 border border-white/10 shrink-0 flex items-center justify-center">
                                {poster ? (
                                  <img src={poster} alt="" className="w-full h-full object-cover" />
                                ) : (
                                  <Film className="w-4 h-4 text-white/25" />
                                )}
                              </div>
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  {w.number ? (
                                    <span className="px-1.5 py-0.5 rounded bg-white/10 text-[10.5px] font-semibold text-[var(--ink)]">
                                      {w.number}
                                    </span>
                                  ) : null}
                                  <span className="text-xs font-semibold text-white line-clamp-1">{w.title}</span>
                                </div>
                                <p className="text-[11px] text-white/75 leading-relaxed line-clamp-2">
                                  {w.impact_text}
                                </p>
                              </div>
                              <span
                                className={`w-5 h-5 rounded-full border flex items-center justify-center shrink-0 ${
                                  active
                                    ? 'bg-[var(--accent)] border-transparent text-[var(--on-accent)]'
                                    : 'border-white/25'
                                }`}
                              >
                                {active ? <Check className="w-3 h-3" /> : null}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ) : null}

                  {/* 无匹配结果时的温和兜底 */}
                  {pv.creator_candidates.length === 0 &&
                  pv.work_candidates.length === 0 &&
                  !pv.can_create_creator.allowed ? (
                    <div className="rounded-2xl bg-white/[0.03] border border-white/[0.08] p-4 text-center space-y-2">
                      <p className="text-xs text-white/85">
                        {searchTerm ? `片库里暂未找到「${searchTerm}」对应的作品或博主` : '请输入要识别的博主名或番号'}
                      </p>
                      {pv.can_create_creator.reason ? (
                        <p className="text-[11px] text-[var(--text-dim)]">{pv.can_create_creator.reason}</p>
                      ) : null}
                      {pv.parsed_number && onJumpRescrape ? (
                        <div className="pt-1">
                          <GlassCapsule
                            size="sm"
                            onClick={() => {
                              onClose();
                              onJumpRescrape(pv.parsed_number);
                            }}
                          >
                            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" />
                            用「{pv.parsed_number}」去联网刮削 →
                          </GlassCapsule>
                        </div>
                      ) : null}
                    </div>
                  ) : null}

                  {/* 4. 折叠式同目录批量区（默认收起，先看缩略图和文件名再勾选） */}
                  {showSiblingsTrigger ? (
                    <div className="rounded-2xl border border-white/[0.09] bg-white/[0.025] overflow-hidden">
                      <button
                        type="button"
                        onClick={() => setSiblingsOpen((v) => !v)}
                        className="w-full px-3.5 py-2.5 flex items-center justify-between gap-2 text-xs text-white/90 hover:bg-white/[0.04] cursor-pointer"
                      >
                        <span className="inline-flex items-center gap-1.5 font-medium">
                          {siblingsOpen ? (
                            <ChevronDown className="w-4 h-4 text-[var(--ink)]" />
                          ) : (
                            <ChevronRight className="w-4 h-4 text-[var(--text-dim)]" />
                          )}
                          同目录还有 {ctx.siblings_summary.distinct_other_items} 部其他作品也认错了？
                        </span>
                        {selectedEditableCount > 0 ? (
                          <span className="px-2 py-0.5 rounded-full text-[10.5px] bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                            已多选 {selectedEditableCount} 部
                          </span>
                        ) : null}
                      </button>

                      {siblingsOpen ? (
                        <div className="px-3.5 pb-3.5 pt-1 border-t border-white/[0.06] space-y-2.5">
                          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                            <span className="text-[var(--text-dim)] tabular-nums">
                              将修改 <strong className="text-white">{totalTargetWorks}</strong> 部作品
                              {unselectedSiblingCount > 0 ? `，另 ${unselectedSiblingCount} 部未选` : ''}
                              {protectedSiblingCount > 0 ? `，${protectedSiblingCount} 部受保护` : ''}
                            </span>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => setSelectedExtraIds(new Set(editableSiblingIds))}
                                className="text-[var(--ink)] hover:underline cursor-pointer"
                              >
                                全选可改
                              </button>
                              <button
                                type="button"
                                onClick={() => setSelectedExtraIds(new Set())}
                                className="text-[var(--text-dim)] hover:text-white cursor-pointer"
                              >
                                清空
                              </button>
                            </div>
                          </div>

                          {previewQuery.isFetching && !pv.siblings ? (
                            <div className="py-4 text-center text-[11px] text-[var(--text-dim)]">
                              正在加载同目录作品…
                            </div>
                          ) : (
                            <div className="max-h-52 overflow-y-auto space-y-1.5 pr-1">
                              {siblingWorks.map((sw) => {
                                const checked = selectedExtraIds.has(sw.item_id);
                                const thumb = sw.poster_url ? transport.resolveMediaUrl(sw.poster_url) : '';
                                return (
                                  <label
                                    key={sw.item_id}
                                    className={`flex items-center gap-2.5 p-2 rounded-xl border text-xs transition-colors ${
                                      sw.protected
                                        ? 'bg-white/[0.015] border-white/[0.05] opacity-65 cursor-not-allowed'
                                        : checked
                                          ? 'bg-[var(--soft)]/45 border-[rgba(var(--ink-rgb),0.4)] cursor-pointer'
                                          : 'bg-white/[0.025] border-white/[0.07] hover:bg-white/[0.05] cursor-pointer'
                                    }`}
                                  >
                                    <input
                                      type="checkbox"
                                      disabled={sw.protected}
                                      checked={checked}
                                      onChange={(e) => {
                                        setSelectedExtraIds((prev) => {
                                          const next = new Set(prev);
                                          if (e.target.checked) next.add(sw.item_id);
                                          else next.delete(sw.item_id);
                                          return next;
                                        });
                                      }}
                                      className="accent-[var(--ink)] shrink-0"
                                    />
                                    <div className="w-12 h-8 rounded-md overflow-hidden bg-black/40 shrink-0 flex items-center justify-center">
                                      {thumb ? (
                                        <img src={thumb} alt="" className="w-full h-full object-cover" />
                                      ) : (
                                        <Film className="w-3.5 h-3.5 text-white/25" />
                                      )}
                                    </div>
                                    <div className="min-w-0 flex-1">
                                      <div className="text-white/90 truncate">{sw.files[0]}</div>
                                      <div className="text-[10.5px] text-[var(--text-dim)] truncate">
                                        {sw.protected ? (
                                          <span className="inline-flex items-center gap-1 text-amber-300/90">
                                            <Lock className="w-2.5 h-2.5" /> 受保护 · {sw.protected_reason}
                                          </span>
                                        ) : sw.current_creators.length > 0 ? (
                                          `当前：${sw.current_creators.map((c) => c.name).join(' / ')}`
                                        ) : (
                                          '未归属'
                                        )}
                                      </div>
                                    </div>
                                  </label>
                                );
                              })}
                            </div>
                          )}

                          {/* 以后目录规则单独确认（混装/未全选自动禁用） */}
                          <label
                            className={`flex items-start gap-2 pt-2 border-t border-white/[0.06] text-[11px] ${
                              allFolderSelected ? 'text-white/85 cursor-pointer' : 'text-[var(--text-faint)] cursor-not-allowed'
                            }`}
                          >
                            <input
                              type="checkbox"
                              disabled={!allFolderSelected}
                              checked={saveFolderRule}
                              onChange={(e) => setSaveFolderRule(e.target.checked)}
                              className="accent-[var(--ink)] mt-0.5 shrink-0"
                            />
                            <span>
                              同时记住：以后这个目录的新视频默认归给这位博主
                              {!allFolderSelected ? (
                                <span className="block text-[10.5px] opacity-80">
                                  {ctx.siblings_summary.has_mixed_creators
                                    ? '当前目录混装了多位博主，不建议保存目录规则。'
                                    : '需全选独立且无受保护作品的目录后才可保存规则。'}
                                </span>
                              ) : null}
                            </span>
                          </label>
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </>
          )}
        </div>

        {/* Sticky Footer */}
        <div className="px-5 py-3.5 border-t border-white/[0.08] bg-black/25 flex items-center justify-between gap-3 shrink-0">
          {receipt ? (
            <div className="ml-auto">
              <GlassCapsule size="sm" onClick={onClose}>
                完成
              </GlassCapsule>
            </div>
          ) : (
            <>
              <button
                type="button"
                onClick={onClose}
                className="text-xs text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                取消
              </button>
              <PrimaryCta
                size="sm"
                disabled={!choice || applyMutation.isPending || !pv}
                onClick={() => applyMutation.mutate()}
              >
                {applyMutation.isPending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                {applyMutation.isPending ? '正在修正…' : primaryCtaLabel}
              </PrimaryCta>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
