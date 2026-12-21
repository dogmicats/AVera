import React from 'react';

export type SourceReport = {
  source: string; seen: number; matched: number; added?: number; discarded: number;
  status: 'failed' | 'partial' | 'filtered' | 'matched' | 'empty';
};
const names: Record<string, string> = { saved: '我的线索', chart_archive: '热榜原始发布', csv_index: 'Torrents CSV', bay_index: 'API Bay', sukebei_recent: 'Sukebei 近期发布', sukebei: 'Sukebei', btdig: 'BTDig', bt4g: 'BT4G' };

export function SourceReportList({ rows }: { rows?: SourceReport[] }) {
  if (!rows?.length) return null;
  return <div role="status" className="flex gap-2 flex-wrap text-xs text-[var(--text-dim)]">
    {rows.map(row => <span key={row.source} className="rounded-lg border border-[var(--stroke)] px-2 py-1 break-all">
      {names[row.source] || row.source} · {row.status === 'failed' ? '连接失败' :
        row.status === 'empty' ? '未找到' :
        <>{row.status === 'partial' ? '部分失败 · ' : ''}匹配 {row.matched} 条{row.added != null && ' · 去重后新增 ' + row.added + ' 条'}{row.discarded > 0 && ` · 过滤 ${row.discarded} 条`}</>}
    </span>)}
  </div>;
}

export function PublicSources({ value, onChange }: { value: string[]; onChange: (ids: string[]) => void }) {
  return <details className="text-xs text-[var(--text-dim)] max-w-full">
    <summary className="cursor-pointer">公开搜索来源 · {value.length}</summary>
    <div className="flex gap-3 flex-wrap py-2">
      {['sukebei', 'csv_index', 'bay_index', 'btdig', 'bt4g'].map(id => <label key={id} className="inline-flex items-center gap-1">
        <input type="checkbox" checked={value.includes(id)}
          onChange={e => onChange(e.target.checked ? [...value, id] : value.filter(v => v !== id))} />
        {names[id]}{['btdig', 'bt4g'].includes(id) && '（试用）'}
      </label>)}
    </div>
    <p className="max-w-xs">点击「搜片源」后才发送搜索词。服务器指定来源或停用外部索引时，以服务器设置为准。</p>
  </details>;
}
