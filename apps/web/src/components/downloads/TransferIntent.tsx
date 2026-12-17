import type { DownloadIntent } from '@/api/downloads';

export function TransferIntent({ value, booked = false }: { value: DownloadIntent; booked?: boolean }) {
  const service = value.service?.trim() || '';
  const folder = value.folder?.trim() || '';
  const explanation = value.explanation?.trim() || '';
  const fallback = value.fallback?.trim() || '';

  const details: Array<{ label: string; text: string }> = [];
  if (value.rule?.trim() && value.rule.trim() !== '对应的默认目录') {
    details.push({ label: '选址依据', text: value.rule.trim() });
  }
  if (value.destination_label?.trim()) {
    details.push({ label: '保存用途', text: value.destination_label.trim() });
  }
  if (value.source?.trim()) details.push({ label: '来源', text: value.source.trim() });
  if (value.decision?.trim()) details.push({ label: '决定', text: value.decision.trim() });
  if (value.purpose?.trim()) details.push({ label: '目的', text: value.purpose.trim() });
  if (value.marks?.length) details.push({ label: '属性', text: value.marks.join('、') });
  if (value.protocol) {
    details.push({ label: '协议', text: value.protocol === 'ed2k' ? 'ED2K' : '磁力' });
  }
  if (!booked && value.library?.trim()) {
    details.push({ label: '关联片库', text: value.library.trim() });
  }

  return (
    <div className="space-y-1 break-words text-xs leading-5">
      <div className="flex flex-wrap items-baseline gap-1 font-medium text-[var(--ink)]">
        <span>{service || '未选服务'}</span>
        <span aria-hidden="true" className="text-[var(--text-dim)]">→</span>
        <span className={folder ? 'text-[var(--ink)]' : 'text-[var(--gold)]'}>
          {folder || '未选文件夹'}
        </span>
      </div>

      {explanation && <p className="text-[var(--text-primary)]">{explanation}</p>}

      {fallback && <p className="text-[11px] text-[var(--gold)]">{fallback}</p>}

      {details.length > 0 && (
        <details className="text-[11px] text-[var(--text-dim)]">
          <summary className="cursor-pointer select-none hover:text-[var(--text-primary)]">
            展开去向细节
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
