import { useState } from 'react';
import type { FileMeasurement } from '@/types/amane';
import { factOrigin, formatFileBytes, formatFileDuration } from './FileFacts';
import { SavedPreview } from './SavedPreview';

export function FileEvidence({ fact }: { fact: FileMeasurement }) {
  const [open, setOpen] = useState(false);
  const date = fact.added_at ? new Date(fact.added_at) : null;
  return <div className="space-y-1 text-[11px] text-[var(--text-dim)]">
    {Boolean(fact.group_parts) && <div className="font-medium">
      同版 {fact.group_parts} 段合计 · {formatFileBytes(fact.group_bytes)} · {formatFileDuration(fact.group_seconds)}
    </div>}
    <details className="group" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer w-fit min-h-6 flex items-center gap-2 hover:text-[var(--ink)]">
        <span className="group-open:rotate-90" aria-hidden>›</span> 文件信息
      </summary>
      <div className="flex gap-x-3 gap-y-1 flex-wrap tabular-nums py-1">
        <span>{fact.bytes ? `${fact.bytes.toLocaleString()} 字节` : '大小未知'}</span>
        {fact.origin && fact.evidence !== 'playback' && <span>{factOrigin(fact.origin)}</span>}
        {!!fact.played_fields?.length && <span>播放时识别 · {[
          fact.played_fields.includes('seconds') && '时长',
          fact.played_fields.includes('width') && '画面尺寸',
        ].filter(Boolean).join('、')}</span>}
        {fact.conflict && <span>来源参数有差异，待核实</span>}
        {fact.bitrate && <span>{(fact.bitrate / 1000000).toFixed(2)} Mbps</span>}
        {fact.codec && <span>编码 {fact.codec.toUpperCase()}</span>}
        {date && !Number.isNaN(date.getTime()) && <span>片源加入于 {date.toLocaleString()}</span>}
        {fact.evidence === 'reference' && <span>播放引用未记录原片大小和时长，仍可尝试播放。</span>}
        {fact.evidence === 'verified' && <span>取自已核对的相同版本副本</span>}
      </div>
      {open ? <SavedPreview fact={fact} /> : null}
    </details>
  </div>;
}
