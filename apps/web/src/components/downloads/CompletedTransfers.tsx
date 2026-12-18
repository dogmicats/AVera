import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Cloud, HardDrive, RefreshCw } from 'lucide-react';
import { completedWorks, TRANSFERS_CHANGED, type CompletedWork } from '@/api/downloads';
import { useApp } from '@/state/appStore';

const PAGE = 30;
const button = 'min-h-9 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 text-xs disabled:opacity-40';
const link = 'shrink-0 py-2 text-[var(--ink)] underline underline-offset-4';
const file = (item: number, source: number) => `/item/${item}?tab=files&via=downloads&arrival=${source}`;

export function CompletedTransfers() {
  const { captureSession, bossMode } = useApp();
  const [offset, setOffset] = useState(0);
  const [version, refresh] = useState(0);
  const [page, setPage] = useState<{ total: number; items: CompletedWork[] }>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const reload = () => refresh(v => v + 1);
    window.addEventListener(TRANSFERS_CHANGED, reload);
    return () => window.removeEventListener(TRANSFERS_CHANGED, reload);
  }, []);
  useEffect(() => {
    setPage(undefined);
    setFailed(false);
    if (bossMode) return;
    const current = captureSession();
    let stopped = false;
    completedWorks(offset, PAGE).then(result => {
      if (stopped || !current()) return;
      if (offset && result.total <= offset) setOffset(Math.max(0, Math.ceil(result.total / PAGE) - 1) * PAGE);
      else setPage(result);
    }).catch(() => {
      if (!stopped && current()) setFailed(true);
    });
    return () => { stopped = true; };
  }, [offset, version, captureSession, bossMode]);

  if (bossMode) return null;
  return (
    <section aria-label="完成的作品" className="overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--card)] text-sm">
      <header className="flex items-center justify-between gap-2 p-4">
        <h2 className="font-semibold text-[var(--ink)]">已完成{page && ` · ${page.total} 部`}</h2>
        <button className={button} onClick={() => refresh(v => v + 1)}>
          <RefreshCw className="mr-1 inline size-3.5" />刷新
        </button>
      </header>
      {(!page || !page.total) && (
        <p role="status" className="px-4 pb-8 pt-4 text-center leading-6 text-[var(--text-dim)]">
          {failed ? '完成记录暂时无法读取，请刷新重试。' : !page ? '正在读取完成记录…' :
            '云端下载或本地保存完成后会出现在这里。同一部作品只计一次。'}
        </p>
      )}
      {page?.items.map(work => (
        <article key={work.number} className="space-y-1 border-t border-[var(--stroke)] p-4 [overflow-wrap:anywhere]">
          <h3 className="mb-2 font-medium">{work.title.toUpperCase().includes(work.number.toUpperCase()) ? work.title : work.number + ' · ' + work.title}</h3>
          {work.cloud.map(row => {
            const receiptUncertain = row.state === 'completed' && row.receipt_uncertain === true;
            return (
              <div key={row.task_id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs leading-5">
                <Cloud className="size-4 shrink-0 text-[var(--gold)]" />
                <span className={receiptUncertain ? 'font-medium text-[var(--gold)]' : undefined}>
                  {receiptUncertain ? '片库已有 · 网盘回执未知' : row.already_present ? '原片库已有' : row.state === 'downloaded' ? '云端下载完成' : '云端已入库'}
                </span>
                <span className="text-[var(--text-dim)]">{[row.intent?.service || row.provider, row.intent?.folder, ...(row.intent?.marks || [])].filter(Boolean).join(' · ')}</span>
                {row.matched_item_id && row.matched_source_id ?
                  <Link className={link} to={file(row.matched_item_id, row.matched_source_id)}>{receiptUncertain ? '查看片库文件' : '查看云端文件'}</Link> :
                  !receiptUncertain && row.state === 'downloaded' && <Link className={link} to="/downloads">回到队列核对</Link>}
                {row.reason && <p className="w-full text-[var(--text-dim)]">{row.reason}</p>}
              </div>
            );
          })}
          {work.local.map(row => (
            <div key={row.local_source_id} className="flex flex-wrap items-center gap-x-2 text-xs leading-5">
              <HardDrive className="size-4 text-[var(--gold)]" />
              <span>本地副本已就绪</span>
              <span className="text-[var(--text-dim)]">{row.target_name}</span>
              <Link className={link} to={file(row.item_id, row.local_source_id)}>查看本地文件</Link>
            </div>
          ))}
        </article>
      ))}
      {page && page.total > PAGE && (
        <footer className="flex items-center justify-center gap-2 p-3">
          <button className={button} disabled={!offset} onClick={() => setOffset(offset - PAGE)}>上一页</button>
          <span>{offset / PAGE + 1} / {Math.ceil(page.total / PAGE)}</span>
          <button className={button} disabled={offset + PAGE >= page.total} onClick={() => setOffset(offset + PAGE)}>下一页</button>
        </footer>
      )}
    </section>
  );
}
