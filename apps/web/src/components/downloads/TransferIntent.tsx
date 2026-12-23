import type { DownloadIntent } from '@/api/downloads';

export function TransferIntent({
  value,
  booked = false,
  historical = false,
}: {
  value: DownloadIntent;
  booked?: boolean;
  historical?: boolean;
}) {
  const service = (value.service?.trim() || '').replace(/\s*[（(]OpenList[)）]/gi, '').trim();
  const folder = value.folder?.trim() || '';
  const explanation = value.explanation?.trim() || '';
  const fallback = value.fallback?.trim() || '';
  const marksText = value.marks?.length ? value.marks.join('、') : '';

  const details: Array<{ label: string; text: string }> = [];
  if (historical && value.purpose?.trim()) {
    details.push({ label: '提交时选择', text: value.purpose.trim() });
  }
  if (historical && explanation) {
    details.push({ label: '原选择理由', text: explanation });
  }
  if (historical && fallback) {
    details.push({ label: '原备选说明', text: fallback });
  }
  if (value.rule?.trim() && value.rule.trim() !== '对应的默认目录') {
    details.push({ label: historical ? '当时的目录选择' : '目录选择', text: value.rule.trim() });
  }
  if (value.destination_label?.trim()) {
    details.push({ label: '保存用途', text: value.destination_label.trim() });
  }
  if (value.source?.trim()) details.push({ label: '来源', text: value.source.trim() });
  if (value.decision?.trim()) {
    details.push({ label: historical ? '提交时决定' : '决定', text: value.decision.trim() });
  }
  if (!historical && value.purpose?.trim()) details.push({ label: '目的', text: value.purpose.trim() });
  if (!historical && marksText) details.push({ label: '属性', text: marksText });
  if (value.protocol) {
    details.push({ label: '协议', text: value.protocol === 'ed2k' ? 'ED2K' : '磁力' });
  }
  if (!booked && value.library?.trim()) {
    details.push({ label: '关联片库', text: value.library.trim() });
  }

  return (
    <div className="space-y-1 break-words text-xs leading-5">
      <div hidden={!(booked || historical || service || folder)} className="flex flex-wrap items-baseline gap-1 font-medium text-[var(--ink)]">
        {historical && <span className="font-normal text-[var(--text-dim)]">提交时去向：</span>}
        {(booked || historical || service || folder) && <>
          <span>{service || '未选服务'}</span>
          <span aria-hidden="true" className="text-[var(--text-dim)]">→</span>
          <span className={folder ? 'text-[var(--ink)]' : 'text-[var(--gold)]'}>{folder || '未选文件夹'}</span>
        </>}
        {historical && marksText && (
          <span className="font-normal text-[var(--text-dim)]">· {marksText}</span>
        )}
      </div>

      {!historical && explanation && <p className="text-[var(--text-primary)]">{explanation}</p>}

      {!historical && fallback && <p className="text-[11px] text-[var(--gold)]">{fallback}</p>}

      {details.length > 0 && (
        <details className="text-[11px] text-[var(--text-dim)]">
          <summary className="cursor-pointer select-none hover:text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)] focus-visible:outline-offset-2">
            {historical ? '查看提交时去向与选择详情' : '展开去向细节'}
          </summary>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1.5">
            {details.map((d) => (
              <span key={d.label}>
                <span className="text-[var(--text-dim)]">{d.label}：</span>
                <span className="text-[var(--text-primary)]">{d.text}</span>
              </span>
            ))}
          </div>
        </details>
      )}
    </div>
  );
}
