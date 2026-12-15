import React from 'react';
import { GlassCapsule } from '@/components/ui/GlassKit';

export type Criteria = Record<string, string>;
type Options = Record<string, string>;

const yesNo = (name: string) => ({ '1': '有' + name, '0': '无' + name });
const stock: Options = {
  owned: '有片源', missing: '仅资料', all: '全部条目', online: '在线片源',
  offline: '暂时离线', local: '有本地文件', remote: '有云端片源', strm: '有 STRM', mixed: '云端和本地都有',
};
const fields: [string, string, Options][] = [
  ['has_metadata', '元数据', yesNo('元数据')],
  ['has_cover', '封面', yesNo('封面')],
  ['has_stills', '剧照', yesNo('剧照')],
  ['has_plot', '简介', yesNo('简介')],
  ['has_cast', '演员', yesNo('演员')],
  ['has_tags', '作品标签', yesNo('标签')],
  ['has_trailer', '预告片', yesNo('预告片')],
  ['has_episode', '分集信息', yesNo('分集信息')],
  ['sub', '字幕', yesNo('字幕标记')],
  ['orientation', '画幅', { landscape: '横屏', portrait: '竖屏', square: '方形' }],
  ['duration_bucket', '片长', { short: '10 分钟内', medium: '10 至 45 分钟', feature: '45 至 150 分钟', long: '超过 150 分钟' }],
  ['non_standard', '识别', { '0': '标准条目', '1': '非标准条目' }],
];

export function describeCriterion(key: string, value: string) {
  return (key === 'stock' ? stock : fields.find(([k]) => k === key)?.[2])?.[value] ?? '';
}

type Props = {
  values: Criteria;
  change: (key: string, next: string) => void;
};

export function StockFilter({ values, change }: Props) {
  const current = values.stock;
  const more = Object.entries(stock).slice(3);
  return (
    <div className="flex items-center flex-wrap gap-1.5" role="group" aria-label="片源范围">
      {Object.entries(stock).slice(0, 3).map(([key, label]) => (
        <GlassCapsule key={key} size="sm" aria-pressed={current === key} active={current === key} onClick={() => change('stock', key)}>{label}</GlassCapsule>
      ))}
      <select aria-label="片源位置" value={more.some(([k]) => k === current) ? current : ''}
        className={`rounded-xl cursor-pointer text-xs bg-[var(--bg-raised)] border border-[var(--stroke)] py-1.5 px-2 max-w-full ${more.some(([k]) => k === current) ? 'text-[var(--ink)]' : 'text-[var(--text-dim)]'}`}
        onChange={(e) => change('stock', e.target.value)}>
        <option value="">更多片源</option>
        {more.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </div>
  );
}

export function MaterialFilters({ values, change }: Props) {
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,132px),1fr))] gap-2" role="group" aria-label="资料与文件条件">
      {fields.map(([key, title, valuesMap]) => (
        <label key={key} className={`flex items-center gap-1 rounded-xl border p-2 text-xs bg-[var(--bg-raised)] ${values[key] ? 'text-[var(--ink)] border-[var(--ink)]' : 'text-[var(--text-dim)] border-[var(--stroke)]'}`}>
          <span className="shrink-0">{title}</span>
          <select aria-label={title} value={values[key] ?? ''} onChange={(e) => change(key, e.target.value)}
            className="min-w-0 flex-1 text-right cursor-pointer bg-[var(--bg-raised)]">
            <option value="">不限</option>
            {Object.entries(valuesMap).map(([v, label]) => (
              <option key={v} value={v}>{label}</option>
            ))}
          </select>
        </label>
      ))}
    </div>
  );
}
