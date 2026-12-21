import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, type LinkProps } from 'react-router-dom';
import { Cloud, HardDrive, RefreshCw } from 'lucide-react';
import { completedWorks, currentInventoryMatch, TRANSFERS_CHANGED, type CompletedWork } from '@/api/downloads';
import { useApp } from '@/state/appStore';

const PAGE = 30;
const button = 'min-h-9 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-3 text-xs disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2';
const link = 'shrink-0 py-2 text-[var(--ink)] underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2';
const file = (item: number, source: number) => `/item/${item}?tab=files&via=downloads&arrival=${source}`;

function formatCheckedAt(ts?: number): string {
  if (typeof ts !== 'number' || !Number.isFinite(ts) || ts <= 0) return '';
  const parsed = new Date(ts * 1000);
  if (Number.isNaN(parsed.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  const nowYear = new Date().getFullYear();
  const prefix = parsed.getFullYear() !== nowYear ? `${parsed.getFullYear()}-` : '';
  return `${prefix}${parsed.getMonth() + 1}-${pad(parsed.getDate())} ${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

// Only the independently verified shortcut needs another local lookup. The
// owner can lose access, or a source can go offline while this page is open.
export function ArrivalLink({ task, refreshList, ...props }: LinkProps & {
  task: Pick<CompletedWork['cloud'][number], 'task_id' | 'matched_item_id' | 'matched_source_id' | 'receipt_uncertain'>;
  refreshList: () => void;
}) {
  const { captureSession, bossMode, pushToast } = useApp();
  const navigate = useNavigate();
  const current = useRef(0);
  const [checking, setChecking] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const { task_id: id, matched_item_id: item, matched_source_id: source } = task;
  useEffect(() => {
    setChecking(false);
    setUnavailable(false);
    return () => { current.current++; };
  }, [task, bossMode]);
  if (!task.receipt_uncertain) return <Link {...props} />;
  if (unavailable) return <span role="status">暂时无法查看，请刷新记录</span>;
  return (
    <Link {...props} aria-busy={checking} onClick={async event => {
      event.preventDefault();
      if (checking || bossMode) return;
      const seq = ++current.current;
      const active = captureSession();
      setChecking(true);
      try {
        const match = await currentInventoryMatch(id);
        if (current.current !== seq || !active()) return;
        if (item && source && match.item_id === item && match.source_id === source) {
          navigate(file(item, source));
          return;
        }
        setUnavailable(true);
        pushToast('文件或查看权限有变化，正在刷新记录。', 'info');
        refreshList();
      } catch {
        if (current.current !== seq || !active()) return;
        setUnavailable(true);
        pushToast('暂时无法核对这个版本，请刷新记录后再试。', 'danger');
        refreshList();
      } finally {
        if (current.current === seq && active()) setChecking(false);
      }
    }}>
      {checking ? '核对中…' : props.children}
    </Link>
  );
}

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
            const matchedItemId =
              typeof row.matched_item_id === 'number' &&
              Number.isInteger(row.matched_item_id) &&
              row.matched_item_id > 0
                ? row.matched_item_id
                : null;
            const matchedSourceId =
              typeof row.matched_source_id === 'number' &&
              Number.isInteger(row.matched_source_id) &&
              row.matched_source_id > 0
                ? row.matched_source_id
                : null;
            const hasMatchedTarget = matchedItemId !== null && matchedSourceId !== null;
            const checkedAt = formatCheckedAt(row.inventory_checked_at);
            const outcomeNote = receiptUncertain
              ? row.remote_outcome === 'failed'
                ? '网盘回报失败'
                : row.remote_outcome === 'downloaded'
                  ? '网盘已确认下载完成'
                  : '网盘回执未确认'
              : '';
            const detailParts = [
              row.intent?.service || row.provider,
              row.intent?.folder,
              ...(row.intent?.marks || []),
              receiptUncertain && row.intent?.purpose?.trim()
                ? `提交时选择${row.intent.purpose.trim()}`
                : '',
            ].filter(Boolean);
            const reasonText = row.reason?.trim() || '';

            return (
              <div key={row.task_id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs leading-5">
                <Cloud className="size-4 shrink-0 text-[var(--gold)]" />
                <span className={receiptUncertain ? 'font-medium text-[var(--ink)]' : undefined}>
                  {receiptUncertain
                    ? hasMatchedTarget
                      ? '目标版本已入库'
                      : '曾核实入库'
                    : row.already_present
                      ? '原片库已有'
                      : row.state === 'downloaded'
                        ? '云端下载完成'
                        : '云端已入库'}
                </span>
                {outcomeNote && (
                  <span
                    className={
                      row.remote_outcome
                        ? 'text-[var(--text-dim)]'
                        : 'font-medium text-[var(--gold)]'
                    }
                  >
                    {outcomeNote}
                  </span>
                )}
                {detailParts.length > 0 && (
                  <span className="text-[var(--text-dim)]">{detailParts.join(' · ')}</span>
                )}
                {checkedAt && (
                  <span className="text-[var(--text-dim)] tabular-nums">核实于 {checkedAt}</span>
                )}
                {matchedItemId !== null && matchedSourceId !== null ? (
                  <ArrivalLink
                    task={row}
                    refreshList={() => refresh(v => v + 1)}
                    className={link}
                    to={file(matchedItemId, matchedSourceId)}
                  >
                    {receiptUncertain ? '查看此版本' : '查看云端文件'}
                  </ArrivalLink>
                ) : (
                  !receiptUncertain &&
                  row.state === 'downloaded' && (
                    <Link className={link} to="/downloads">
                      回到队列核对
                    </Link>
                  )
                )}
                {reasonText ? (
                  <p className="w-full text-[var(--text-dim)]">{reasonText}</p>
                ) : receiptUncertain && !hasMatchedTarget ? (
                  <p className="w-full text-[var(--text-dim)]">
                    当前无可直达的可用文件，请以片库当前权限与在线状态为准。
                  </p>
                ) : null}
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
