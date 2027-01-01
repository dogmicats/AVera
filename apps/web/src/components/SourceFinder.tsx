import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, FileSearch, Magnet, Plus } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { transport } from '@/adapters/transport';
import { assignLibraryFile, findLibraryFiles, pasteLinksForItem, sniffLinksForItem, type FileCandidate, type SniffSource } from '@/api/averaV1';
import { assignRadarShelfFile, findRadarShelfFiles } from '@/api/radarShelf';
import { SiteRepairLink } from '@/components/SiteRepairLink';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import type { MediaItem } from '@/types/amane';
import { SaveResource, resourceLabel } from '@/components/downloads/SaveResource';
import { copyToClipboard } from '@/utils/clipboard';

export interface ShelfFileTarget {
  number: string;
  title?: string;
}

type LibraryMatchProps =
  | {
      item: MediaItem;
      shelf?: undefined;
      scope: string;
      onAssigned?: (result: { item_id: number; old_item_id: number }) => void;
      externalOpen?: boolean;
      onExternalOpenChange?: (open: boolean) => void;
      hideTrigger?: boolean;
    }
  | {
      item?: undefined;
      shelf: ShelfFileTarget;
      scope: string;
      onAssigned?: (result: { item_id: number; old_item_id: number }) => void;
      externalOpen?: boolean;
      onExternalOpenChange?: (open: boolean) => void;
      hideTrigger?: boolean;
    };

export function LibraryMatch({
  item,
  shelf,
  scope,
  onAssigned,
  externalOpen,
  onExternalOpenChange,
  hideTrigger = false,
}: LibraryMatchProps) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { authUser, pushToast } = useApp();
  const isShelf = Boolean(shelf);
  const current = useRef(false);
  useLayoutEffect(() => {
    current.current = true;
    return () => { current.current = false; };
  }, [scope]);
  const canUseShelf = Boolean(authUser && authUser.role === 'admin' && !transport.isDemoMode());
  const shelfNumber = shelf?.number.trim() ?? '';
  const itemId = item?.id ?? 0;
  const targetNumber = shelf ? shelfNumber : (item?.number || '');
  const targetTitle = shelf ? (shelf.title || '') : (item?.title || '');
  const [internalOpen, setInternalOpen] = useState(false);
  const isControlled = typeof externalOpen === 'boolean';
  const open = isControlled ? externalOpen : internalOpen;
  const setOpen = (next: boolean) => {
    if (isControlled) onExternalOpenChange?.(next);
    else setInternalOpen(next);
  };
  const [input, setInput] = useState(targetNumber);
  const [term, setTerm] = useState('');
  const [page, setPage] = useState(0);
  const [pick, setPick] = useState<FileCandidate | null>(null);
  const prevControlledOpenRef = useRef(false);
  useEffect(() => {
    if (!isControlled) return;
    if (open && !prevControlledOpenRef.current) {
      setTerm(input.trim());
      setPage(0);
      setPick(null);
    }
    prevControlledOpenRef.current = open;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isControlled, open]);
  const files = useQuery({
    queryKey: isShelf
      ? ['radar-shelf-files', scope, shelfNumber, term, page]
      : ['local-file-matches', scope, itemId, term, page],
    queryFn: () =>
      isShelf
        ? findRadarShelfFiles(shelfNumber, term, page * 20)
        : findLibraryFiles(itemId, term, page * 20),
    enabled: isShelf ? open && canUseShelf && Boolean(shelfNumber) : itemId > 0 && (open || !hideTrigger),
    staleTime: 0,
    retry: false,
  });
  const pair = useMutation({
    mutationFn: ({ file, target }: { file: FileCandidate; target: string }) =>
      isShelf
        ? assignRadarShelfFile(shelfNumber, target, file, file.assigned)
        : assignLibraryFile(itemId, target, file, file.assigned),
    onSuccess: (result, { file }) => {
      // A late response must never pull another account or a different page into this title.
      if (!current.current) {
        void qc.invalidateQueries({ queryKey: ['radar-shelf-list', scope], refetchType: 'none' });
        void qc.invalidateQueries({ queryKey: ['radar-shelf-detail', scope], refetchType: 'none' });
        return;
      }
      setPick(null);
      setOpen(false);
      setTerm('');
      pushToast(
        isShelf
          ? '已加入共享片库并指定文件，可在片库详情页撤销'
          : file.assigned
            ? '已恢复原归属'
            : '已关联，可在文件页撤销',
        'accent',
      );
      void Promise.all([
        ...[result.item_id, result.old_item_id]
          .filter((id) => id > 0)
          .flatMap((id) =>
            ['item', 'streams', 'stream-choice', 'chapters'].map((k) => qc.invalidateQueries({ queryKey: [k, id] })),
          ),
        ...[
          'local-file-matches',
          'radar-shelf-files',
          'radar-shelf-list',
          'radar-shelf-detail',
          'browse',
          'home',
          'client-config',
          'local-copies',
          'smart-groups',
          'tonight',
          'actors',
        ].map((k) => qc.invalidateQueries({ queryKey: [k] })),
      ]);
      onAssigned?.(result);
      if (isShelf && result.item_id > 0) {
        navigate(`/item/${result.item_id}`);
      }
    },
    onError: () => {
      if (!current.current) return;
      setPick(null);
      if (!isShelf || open) void files.refetch();
    },
  });
  if (isShelf && !canUseShelf) return null;
  const search = () => { setTerm(input.trim()); setPage(0); setPick(null); pair.reset(); };
  const fromLabel = pick ? [pick.number, pick.title].filter(Boolean).join(' ') : '';
  const toLabel = [targetNumber, targetTitle].filter(Boolean).join(' ');
  if (hideTrigger && !open && !pick && !(files.data?.assigned?.length)) return null;
  return (
    <div className="space-y-2 min-w-0">
      {!isShelf && files.data?.assigned.map(f => (
        <div className="flex flex-wrap gap-2 items-center" key={f.id}>
          <span className="break-all">已指定 · {f.file}</span>
          <GlassCapsule size="sm" disabled={pair.isPending} onClick={() => setPick(f)}>撤销指定</GlassCapsule>
        </div>
      ))}
      {!hideTrigger ? (
        <GlassCapsule size="sm" disabled={pair.isPending} active={open} onClick={() => {
          if (!open) search();
          setPick(null);
          setOpen(!open);
        }}>
          <FileSearch className="size-4" />{open ? '收起查找' : '指定库内文件'}
        </GlassCapsule>
      ) : null}
      {open && !pick && (
        <div className="space-y-2">
          <form className="flex gap-2 items-center" onSubmit={e => { e.preventDefault(); search(); }}>
            <input aria-label="查找库内文件" placeholder="搜原文件名、片名或番号" maxLength={128}
              className="min-w-0 flex-1 px-3 py-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]"
              value={input} onChange={e => setInput(e.target.value)} />
            <button className="cursor-pointer px-2 py-2 text-[var(--ink)]" type="submit">查找</button>
          </form>
          {files.isFetching ? <p>正在查找…</p> : files.isError ? (
            <GlassCapsule onClick={() => void files.refetch()}>
              {isShelf ? '暂时无法查看，请核对片库或权限后重试' : '暂时无法查看，请核对片库后重试'}
            </GlassCapsule>
          ) : (isShelf || term) && files.data && !files.data.items.length ? <p>没在其他条目中找到在线文件。试试原文件名中的几个字。</p> : null}
          {files.data?.items.map(f => (
            <div key={f.id} className="flex items-center gap-2 p-3 rounded-xl bg-[var(--card-hi)]">
              <div className="min-w-0 grow">
                <p className="break-all text-[var(--text-primary)]">{f.file}</p>
                <p className="break-all my-1">{[f.library, f.is_strm ? 'STRM' : '', f.duration ? Math.round(f.duration / 60) + ' 分钟' : '',
                  f.size ? (f.size / 1048576).toFixed(1) + ' MB' : ''].filter(Boolean).join(' · ')}</p>
                <button type="button" className="text-left text-[var(--ink)] cursor-pointer break-all" onClick={() => navigate(`/item/${f.owner_id}`)}>
                  当前归属 · {f.number} {f.title}
                </button>
              </div>
              {f.assigned ? <span className="shrink-0">已手动指定</span> :
                <GlassCapsule size="sm" onClick={() => setPick(f)}>选择</GlassCapsule>}
            </div>
          ))}
          {(page > 0 || files.data?.more) && (
            <div className="flex flex-wrap gap-2">
              {page > 0 && <GlassCapsule size="sm" onClick={() => setPage(page - 1)}>上一页</GlassCapsule>}
              {files.data?.more && <GlassCapsule size="sm" onClick={() => setPage(page + 1)}>下一页</GlassCapsule>}
            </div>
          )}
        </div>
      )}
      {pick && (
        <div className="space-y-2 p-3 rounded-xl bg-[var(--card-hi)]" role="group" aria-label="核对文件归属">
          <p className="text-[var(--text-primary)] break-all">{pick.file}</p>
          {isShelf ? (
            <>
              <p className="break-words text-[var(--text-primary)]">
                将现有文件从「{fromLabel}」指定到「{toLabel}」？
              </p>
              <p className="leading-relaxed">
                确认后，这部作品会加入共享片库。只改这一个文件的归属，原文件保留在原处。可在详情的「文件」页撤销指定，作品资料会保留。
              </p>
            </>
          ) : (
            <>
              <p className="break-words">{pick.assigned ? '将这个文件还给原条目？' : `从「${pick.number} ${pick.title}」改到「${item!.number} ${item!.title}」？`}</p>
              <p>仅更改这一个文件的归属。原件、其他版本、两边的收藏和观看记录都保留。</p>
            </>
          )}
          <div className="flex flex-wrap gap-2">
            <PrimaryCta size="sm" disabled={pair.isPending || !files.data}
              onClick={() => pair.mutate({ file: pick, target: files.data!.target })}>
              {pair.isPending ? '正在更新…' : isShelf ? '确认加入片库并指定' : pick.assigned ? '确认撤销' : '确认指定'}
            </PrimaryCta>
            <GlassCapsule size="sm" disabled={pair.isPending} onClick={() => setPick(null)}>取消</GlassCapsule>
          </div>
        </div>
      )}
      {pair.isError && <p role="alert">未更改归属。请检查文件是否正在入库或已改动，再重新选择。</p>}
    </div>
  );
}

export function LinkFinder({ code, scope, catalogId }: { code: string; scope: string; catalogId?: number }) {
  const { pushToast } = useApp();
  const [failed, setFailed] = useState<SniffSource[]>([]);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteText, setPasteText] = useState('');
  const [pasting, setPasting] = useState(false);
  const links = useQuery({
    queryKey: ['resource-links', scope, code], queryFn: () => sniffLinksForItem(code), retry: false,
  });
  const sniff = useMutation({
    mutationFn: (source?: SniffSource) => sniffLinksForItem(code, true, source),
    onSuccess: (res, source) => {
      setFailed(old => [...(source ? old.filter(k => k !== source) : []), ...(res.failed_sources || [])]);
      void links.refetch();
    },
  });
  const rows = links.data?.items ?? sniff.data?.items ?? [];
  const copy = async (value: string) => {
    if (await copyToClipboard(value)) pushToast('已复制', 'accent');
    else {
      const { showManualCopyDialog } = await import('@/components/ui/ConfirmDialog');
      await showManualCopyDialog(value);
    }
  };
  const submitPasted = async (raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed || pasting) return;
    setPasting(true);
    try {
      const res = await pasteLinksForItem(code, trimmed);
      if (res.conflicting_codes?.length) {
        pushToast(`粘贴的链接属于 ${res.conflicting_codes.join('、')}，与当前 ${code} 不一致`, 'danger');
        return;
      }
      if (!res.saved) {
        pushToast('未识别到有效的磁力或电驴视频链接', 'info');
        return;
      }
      setPasteText('');
      setPasteOpen(false);
      pushToast(`已绑定 ${res.saved} 条资源链接，可直接在下方发往下载中心`, 'accent');
      await links.refetch();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '粘贴链接失败，请重试', 'danger');
    } finally {
      setPasting(false);
    }
  };
  return (
    <div className="space-y-2 min-w-0">
      <div className="flex items-center flex-wrap gap-2">
        <GlassCapsule size="sm" disabled={sniff.isPending} onClick={() => sniff.mutate(undefined)}>
          <Magnet className="size-4" />{sniff.isPending ? '查找中…' : '嗅探资源链接'}
        </GlassCapsule>
        <GlassCapsule size="sm" onClick={() => void copy(code)}>复制番号</GlassCapsule>
        <GlassCapsule size="sm" active={pasteOpen} onClick={() => setPasteOpen(v => !v)}>
          <Plus className="size-3.5" />粘贴链接
        </GlassCapsule>
        {rows.length > 1 && <GlassCapsule size="sm" onClick={() => void copy(rows.map(x => x.uri).join('\n'))}>复制全部</GlassCapsule>}
      </div>
      {pasteOpen && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submitPasted(pasteText);
          }}
          className="flex flex-wrap items-center gap-2 rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-root)]/55 p-2 text-xs"
        >
          <input
            autoFocus
            type="text"
            value={pasteText}
            disabled={pasting}
            onChange={(e) => setPasteText(e.target.value)}
            placeholder={`粘贴 ${code} 的 magnet:? 或 ed2k:// 链接…`}
            aria-label={`粘贴 ${code} 的资源链接`}
            className="min-w-44 flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 font-mono text-xs text-white placeholder:text-[var(--text-faint)] focus:border-[var(--ink)] focus:outline-none"
          />
          <PrimaryCta size="sm" type="submit" disabled={pasting || !pasteText.trim()}>
            {pasting ? '绑定中…' : '绑定链接'}
          </PrimaryCta>
          <GlassCapsule size="sm" disabled={pasting} onClick={() => { setPasteOpen(false); setPasteText(''); }}>
            取消
          </GlassCapsule>
        </form>
      )}
      {failed.length > 0 && <div className="flex flex-wrap items-center gap-2" role="status">
        {failed.map(k => <GlassCapsule key={k} size="sm" disabled={sniff.isPending} onClick={() => sniff.mutate(k)}>补查 {k}</GlassCapsule>)}
        <SiteRepairLink group="资源嗅探" site={failed.length === 1 ? failed[0] : undefined} />
      </div>}
      {sniff.isError || links.isError ? <p>部分链接未能查完，可以再试或先复制番号。</p>
        : sniff.data?.skipped_unreleased ? <p>尚未到发行日，可先追更。</p>
        : sniff.isSuccess && !rows.length && !links.isFetching ? <p>暂时没有可用链接。</p> : null}
      {rows.map((r, idx) => (
        <div key={idx} className="flex flex-wrap gap-2 items-center">
        <button type="button" onClick={() => void copy(r.uri)}
          className="cursor-pointer flex items-center gap-2 p-3 rounded-xl text-left bg-[var(--card-hi)] min-w-0 grow basis-48 hover:bg-[var(--soft)]">
          <span className="break-all line-clamp-2 flex-1">{resourceLabel(r.title || r.label, `资源 ${idx + 1}`)} {r.size_text}</span>
          <Copy className="size-4 text-[var(--ink)]" />复制
        </button>
        <SaveResource resource={{ selected_uri: r.uri, catalog_id: catalogId, canonical_key: code, origin: 'sniff' }} />
        </div>
      ))}
    </div>
  );
}

export function SourceFinder({ item, compact = false }: { item: MediaItem; compact?: boolean }) {
  const { authUser, transportCfg } = useApp();
  const [sniffOpen, setSniffOpen] = useState(false);
  const [libMatchOpen, setLibMatchOpen] = useState(false);
  if (!authUser || transport.isDemoMode()) return null;
  const scope = getAccountSessionKey(authUser, transportCfg);
  const code = item.canonical_key || item.number;
  const canSniff = code && !['cn_selfie', 'clip', 'comic_3d'].includes(item.content_type || '')
    && !code.startsWith('NONSTD-') && !/[/?#]/.test(code);
  const isAdmin = authUser.role === 'admin';
  const needsImmediateSniff = Boolean(canSniff && (item.is_online === false || item.source_count === 0));

  if (compact) {
    if (!canSniff && !isAdmin) return null;
    return (
      <div className="space-y-2.5 text-xs text-[var(--text-dim)]" key={scope + item.id}>
        <div className="flex flex-wrap items-center gap-2">
          {canSniff ? (
            <GlassCapsule
              size="sm"
              active={sniffOpen}
              onClick={() => {
                setSniffOpen((v) => {
                  const next = !v;
                  if (next) setLibMatchOpen(false);
                  return next;
                });
              }}
            >
              <Magnet className="size-3.5 text-[var(--ink)]" />
              {sniffOpen ? '收起搜源' : '搜寻其他版本'}
            </GlassCapsule>
          ) : null}
          {isAdmin ? (
            <GlassCapsule
              size="sm"
              active={libMatchOpen}
              onClick={() => {
                setLibMatchOpen((v) => {
                  const next = !v;
                  if (next) setSniffOpen(false);
                  return next;
                });
              }}
            >
              <FileSearch className="size-3.5 text-[var(--ink)]" />
              {libMatchOpen ? '收起查找' : '指定库内文件'}
            </GlassCapsule>
          ) : null}
        </div>
        {canSniff && sniffOpen ? (
          <div className="pt-1">
            <LinkFinder code={code} scope={scope} catalogId={item.id} />
          </div>
        ) : null}
        {isAdmin ? (
          <LibraryMatch
            item={item}
            scope={scope}
            externalOpen={libMatchOpen}
            onExternalOpenChange={setLibMatchOpen}
            hideTrigger
          />
        ) : null}
      </div>
    );
  }

  return (
    <div className="space-y-3 text-xs text-[var(--text-dim)]" key={scope + item.id}>
      {canSniff && (needsImmediateSniff
        ? <LinkFinder code={code} scope={scope} catalogId={item.id} />
        : <details><summary className="cursor-pointer py-2">查找其他版本</summary>
            <LinkFinder code={code} scope={scope} catalogId={item.id} />
          </details>)}
      {isAdmin && <LibraryMatch item={item} scope={scope} />}
    </div>
  );
}
