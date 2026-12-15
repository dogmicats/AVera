import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, FileSearch, Magnet } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { transport } from '@/adapters/transport';
import { assignLibraryFile, findLibraryFiles, sniffLinksForItem, type FileCandidate, type SniffSource } from '@/api/averaV1';
import { SiteRepairLink } from '@/components/SiteRepairLink';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import type { MediaItem } from '@/types/amane';
import { copyToClipboard } from '@/utils/clipboard';

function LibraryMatch({ item, scope }: { item: MediaItem; scope: string }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { pushToast } = useApp();
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState(item.number || '');
  const [term, setTerm] = useState('');
  const [page, setPage] = useState(0);
  const [pick, setPick] = useState<FileCandidate | null>(null);
  const files = useQuery({
    queryKey: ['local-file-matches', scope, item.id, term, page],
    queryFn: () => findLibraryFiles(item.id, term, page * 20), staleTime: 0, retry: false,
  });
  const pair = useMutation({
    mutationFn: ({ file, target }: { file: FileCandidate; target: string }) =>
      assignLibraryFile(item.id, target, file, file.assigned),
    onSuccess: async (result, { file }) => {
      setPick(null);
      setOpen(false);
      setTerm('');
      pushToast(file.assigned ? '已恢复原归属' : '已关联，可在文件页撤销', 'accent');
      await Promise.all([
        ...[result.item_id, result.old_item_id].flatMap(id =>
          ['item', 'streams', 'stream-choice', 'chapters'].map(k => qc.invalidateQueries({ queryKey: [k, id] }))),
        ...['local-file-matches', 'browse', 'home', 'client-config', 'local-copies', 'smart-groups', 'tonight', 'actors']
          .map(k => qc.invalidateQueries({ queryKey: [k] })),
      ]);
    },
    onError: () => { setPick(null); void files.refetch(); },
  });
  const search = () => { setTerm(input.trim()); setPage(0); setPick(null); pair.reset(); };
  return (
    <div className="space-y-2 min-w-0">
      {files.data?.assigned.map(f => (
        <div className="flex flex-wrap gap-2 items-center" key={f.id}>
          <span className="break-all">已指定 · {f.file}</span>
          <GlassCapsule size="sm" disabled={pair.isPending} onClick={() => setPick(f)}>撤销指定</GlassCapsule>
        </div>
      ))}
      <GlassCapsule size="sm" disabled={pair.isPending} active={open} onClick={() => {
        if (!open) search();
        setPick(null);
        setOpen(!open);
      }}>
        <FileSearch className="size-4" />{open ? '收起查找' : '指定库内文件'}
      </GlassCapsule>
      {open && !pick && (
        <div className="space-y-2">
          <form className="flex gap-2 items-center" onSubmit={e => { e.preventDefault(); search(); }}>
            <input aria-label="查找库内文件" placeholder="搜原文件名、片名或番号" maxLength={128}
              className="min-w-0 flex-1 px-3 py-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]"
              value={input} onChange={e => setInput(e.target.value)} />
            <button className="cursor-pointer px-2 py-2 text-[var(--ink)]" type="submit">查找</button>
          </form>
          {files.isFetching ? <p>正在查找…</p> : files.isError ? (
            <GlassCapsule onClick={() => void files.refetch()}>暂时无法查看，请核对片库后重试</GlassCapsule>
          ) : term && !files.data?.items.length ? <p>没在其他条目中找到在线文件。试试原文件名中的几个字。</p> : null}
          {files.data?.items.map(f => (
            <div key={f.id} className="flex items-center gap-2 p-3 rounded-xl bg-[var(--card-hi)]">
              <div className="min-w-0 grow">
                <p className="break-all text-[var(--text-primary)]">{f.file}</p>
                <p className="break-all my-1">{[f.library, f.is_strm ? 'STRM' : '', f.duration ? Math.round(f.duration / 60) + ' 分钟' : '',
                  f.size ? (f.size / 1048576).toFixed(1) + ' MB' : ''].filter(Boolean).join(' · ')}</p>
                <button className="text-left text-[var(--ink)] cursor-pointer break-all" onClick={() => navigate(`/item/${f.owner_id}`)}>
                  当前归属 · {f.number} {f.title}
                </button>
              </div>
              {f.assigned ? <span className="shrink-0">已手动指定</span> :
                <GlassCapsule size="sm" onClick={() => setPick(f)}>选择</GlassCapsule>}
            </div>
          ))}
          {page > 0 && <GlassCapsule size="sm" onClick={() => setPage(page - 1)}>上一页</GlassCapsule>}
          {files.data?.more && <GlassCapsule size="sm" onClick={() => setPage(page + 1)}>下一页</GlassCapsule>}
        </div>
      )}
      {pick && (
        <div className="space-y-2 p-3 rounded-xl bg-[var(--card-hi)]" role="group" aria-label="核对文件归属">
          <p className="text-[var(--text-primary)] break-all">{pick.file}</p>
          <p className="break-words">{pick.assigned ? '将这个文件还给原条目？' : `从「${pick.number} ${pick.title}」改到「${item.number} ${item.title}」？`}</p>
          <p>仅更改这一个文件的归属。原件、其他版本、两边的收藏和观看记录都保留。</p>
          <div className="flex flex-wrap gap-2">
            <PrimaryCta size="sm" disabled={pair.isPending || !files.data}
              onClick={() => pair.mutate({ file: pick, target: files.data!.target })}>
              {pair.isPending ? '正在更新…' : pick.assigned ? '确认撤销' : '确认指定'}
            </PrimaryCta>
            <GlassCapsule size="sm" disabled={pair.isPending} onClick={() => setPick(null)}>取消</GlassCapsule>
          </div>
        </div>
      )}
      {pair.isError && <p role="alert">未更改归属。请检查文件是否正在入库或已改动，再重新选择。</p>}
    </div>
  );
}

export function LinkFinder({ code, scope }: { code: string; scope: string }) {
  const { pushToast } = useApp();
  const [failed, setFailed] = useState<SniffSource[]>([]);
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
    else window.prompt('浏览器未允许自动复制，请手动复制', value);
  };
  return (
    <div className="space-y-2 min-w-0">
      <div className="flex items-center flex-wrap gap-2">
        <GlassCapsule size="sm" disabled={sniff.isPending} onClick={() => sniff.mutate(undefined)}>
          <Magnet className="size-4" />{sniff.isPending ? '查找中…' : '嗅探资源链接'}
        </GlassCapsule>
        <GlassCapsule size="sm" onClick={() => void copy(code)}>复制番号</GlassCapsule>
        {rows.length > 1 && <GlassCapsule size="sm" onClick={() => void copy(rows.map(x => x.uri).join('\n'))}>复制全部</GlassCapsule>}
      </div>
      {failed.length > 0 && <div className="flex flex-wrap items-center gap-2" role="status">
        {failed.map(k => <GlassCapsule key={k} size="sm" disabled={sniff.isPending} onClick={() => sniff.mutate(k)}>补查 {k}</GlassCapsule>)}
        <SiteRepairLink group="资源嗅探" site={failed.length === 1 ? failed[0] : undefined} />
      </div>}
      {sniff.isError || links.isError ? <p>部分链接未能查完，可以再试或先复制番号。</p>
        : sniff.data?.skipped_unreleased ? <p>尚未到发行日，可先追更。</p>
        : sniff.isSuccess && !rows.length && !links.isFetching ? <p>暂时没有可用链接。</p> : null}
      {rows.map((r, idx) => (
        <button key={r.uri} type="button" onClick={() => void copy(r.uri)}
          className="cursor-pointer flex items-center gap-2 p-3 rounded-xl text-left bg-[var(--card-hi)] w-full hover:bg-[var(--soft)]">
          <span className="break-all line-clamp-2 flex-1">{r.title || r.label || `资源 ${idx + 1}`} {r.size_text}</span>
          <Copy className="size-4 text-[var(--ink)]" />复制
        </button>
      ))}
    </div>
  );
}

export function SourceFinder({ item }: { item: MediaItem }) {
  const { authUser, transportCfg } = useApp();
  if (!authUser || transport.isDemoMode()) return null;
  const scope = getAccountSessionKey(authUser, transportCfg);
  const code = item.canonical_key || item.number;
  const canSniff = code && !['cn_selfie', 'clip', 'comic_3d'].includes(item.content_type || '')
    && !code.startsWith('NONSTD-') && !/[/?#]/.test(code);
  return (
    <div className="space-y-3 text-xs text-[var(--text-dim)]" key={scope + item.id}>
      {canSniff && item.is_online === false && <LinkFinder code={code} scope={scope} />}
      {authUser.role === 'admin' && <LibraryMatch item={item} scope={scope} />}
    </div>
  );
}
