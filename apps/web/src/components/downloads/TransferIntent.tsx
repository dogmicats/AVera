import type { DownloadIntent } from '@/api/downloads';

export function TransferIntent({ value, booked = false }: { value: DownloadIntent; booked?: boolean }) {
  const target = [value.service, value.folder || '待选文件夹'].filter(Boolean).join(' → ');
  const context = [value.source, value.decision, value.purpose, ...value.marks].filter(Boolean);
  const rule = [value.rule !== '对应的默认目录' ? value.rule : '', value.destination_label].filter(Boolean);
  return (
    <div className="space-y-1 break-words text-xs leading-5 text-[var(--text-dim)]">
      <div className="font-medium text-[var(--text-primary)]">{target}</div>
      {!booked && rule.length > 0 && <div>{rule.join(' · ')}</div>}
      <div>{context.join(' · ')}</div>
      {!booked && value.library && <div>片库 · {value.library}</div>}
    </div>
  );
}
