import React, { useEffect, useState } from 'react';
import { GlassCapsule } from '@/components/ui/GlassKit';
import { formatFileBytes } from '@/components/FileFacts';

export type Criteria = Record<string, string>;
type Options = Record<string, string>;

const MIB = 1024 * 1024;
const POS_INT_RE = /^[1-9]\d*$/;
const POS_NUM_RE = /^\d+(?:\.\d+)?$/;

export const FILE_CRITERIA_KEYS = [
  'file_min_bytes',
  'file_max_bytes',
  'file_size_known',
  'file_min_seconds',
  'file_max_seconds',
  'file_duration_known',
] as const;

const yesNo = (name: string) => ({ '1': '有' + name, '0': '无' + name });
const knownOptions: Options = { yes: '已知', no: '未知' };
const stock: Options = {
  owned: '有片源', missing: '仅资料', all: '全部条目', online: '在线片源',
  offline: '暂时离线', local: '有本地文件', remote: '有云端片源', strm: '有云端快捷链接', mixed: '云端和本地都有',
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
  ['duration_bucket', '资料片长', { short: '10 分钟内', medium: '10 至 45 分钟', feature: '45 至 150 分钟', long: '超过 150 分钟' }],
  ['non_standard', '识别', { '0': '标准条目', '1': '非标准条目' }],
];

function formatDecimal(n: number): string {
  return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(2)));
}

function bytesToMibInput(raw?: string): string {
  if (!raw || !POS_INT_RE.test(raw)) return '';
  const n = Number(raw);
  return Number.isSafeInteger(n) && n > 0 ? formatDecimal(n / MIB) : '';
}

function secondsToMinInput(raw?: string): string {
  if (!raw || !POS_INT_RE.test(raw)) return '';
  const n = Number(raw);
  return Number.isSafeInteger(n) && n > 0 ? formatDecimal(n / 60) : '';
}

function formatMinutesLabel(seconds: number): string {
  const mins = seconds / 60;
  return `${Number.isInteger(mins) ? mins : Number(mins.toFixed(1))} 分钟`;
}

function parseScaledInt(raw: string, unit: number): number | null | 'invalid' {
  const s = raw.trim();
  if (!s) return null;
  if (!POS_NUM_RE.test(s)) return 'invalid';
  const num = Number(s);
  if (!Number.isFinite(num) || num <= 0) return 'invalid';
  const scaled = Math.round(num * unit);
  if (!Number.isSafeInteger(scaled) || scaled <= 0) return 'invalid';
  return scaled;
}

export function describeCriterion(key: string, value: string) {
  if (key === 'file_min_bytes') return POS_INT_RE.test(value) ? `文件大小 ≥ ${formatFileBytes(Number(value))}` : '';
  if (key === 'file_max_bytes') return POS_INT_RE.test(value) ? `文件大小 ≤ ${formatFileBytes(Number(value))}` : '';
  if (key === 'file_size_known') return value === 'yes' ? '文件大小已知' : value === 'no' ? '文件大小未知' : '';
  if (key === 'file_min_seconds') return POS_INT_RE.test(value) ? `实测时长 ≥ ${formatMinutesLabel(Number(value))}` : '';
  if (key === 'file_max_seconds') return POS_INT_RE.test(value) ? `实测时长 ≤ ${formatMinutesLabel(Number(value))}` : '';
  if (key === 'file_duration_known') return value === 'yes' ? '实测时长已知' : value === 'no' ? '实测时长未知' : '';
  return (key === 'stock' ? stock : fields.find(([k]) => k === key)?.[2])?.[value] ?? '';
}

type Props = {
  values: Criteria;
  change: (key: string, next: string) => void;
  changeMany?: (patch: Criteria) => void;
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

export function MaterialFilters({ values, change, changeMany }: Props) {
  const [sizeMin, setSizeMin] = useState(() => (values.file_size_known === 'no' ? '' : bytesToMibInput(values.file_min_bytes)));
  const [sizeMax, setSizeMax] = useState(() => (values.file_size_known === 'no' ? '' : bytesToMibInput(values.file_max_bytes)));
  const [sizeKnown, setSizeKnown] = useState(() => (values.file_size_known === 'yes' || values.file_size_known === 'no' ? values.file_size_known : ''));
  const [durMin, setDurMin] = useState(() => (values.file_duration_known === 'no' ? '' : secondsToMinInput(values.file_min_seconds)));
  const [durMax, setDurMax] = useState(() => (values.file_duration_known === 'no' ? '' : secondsToMinInput(values.file_max_seconds)));
  const [durKnown, setDurKnown] = useState(() => (values.file_duration_known === 'yes' || values.file_duration_known === 'no' ? values.file_duration_known : ''));
  const [error, setError] = useState('');

  useEffect(() => {
    const nextSizeKnown = values.file_size_known === 'yes' || values.file_size_known === 'no' ? values.file_size_known : '';
    const nextDurKnown = values.file_duration_known === 'yes' || values.file_duration_known === 'no' ? values.file_duration_known : '';
    setSizeMin(nextSizeKnown === 'no' ? '' : bytesToMibInput(values.file_min_bytes));
    setSizeMax(nextSizeKnown === 'no' ? '' : bytesToMibInput(values.file_max_bytes));
    setSizeKnown(nextSizeKnown);
    setDurMin(nextDurKnown === 'no' ? '' : secondsToMinInput(values.file_min_seconds));
    setDurMax(nextDurKnown === 'no' ? '' : secondsToMinInput(values.file_max_seconds));
    setDurKnown(nextDurKnown);
    setError('');
  }, [
    values.file_min_bytes,
    values.file_max_bytes,
    values.file_size_known,
    values.file_min_seconds,
    values.file_max_seconds,
    values.file_duration_known,
  ]);

  const commitBatch = (patch: Criteria) => {
    if (changeMany) {
      changeMany(patch);
      return;
    }
    for (const [k, v] of Object.entries(patch)) change(k, v);
  };

  const handleSizeKnownChange = (next: string) => {
    setSizeKnown(next);
    if (next === 'no') {
      setSizeMin('');
      setSizeMax('');
    }
    setError('');
  };

  const handleDurKnownChange = (next: string) => {
    setDurKnown(next);
    if (next === 'no') {
      setDurMin('');
      setDurMax('');
    }
    setError('');
  };

  const applyFileFacts = () => {
    const minBytes = sizeKnown === 'no' ? null : parseScaledInt(sizeMin, MIB);
    const maxBytes = sizeKnown === 'no' ? null : parseScaledInt(sizeMax, MIB);
    if (minBytes === 'invalid' || maxBytes === 'invalid') {
      setError('文件大小请输入大于 0 的 MiB 数值');
      return;
    }
    if (minBytes !== null && maxBytes !== null && minBytes > maxBytes) {
      setError('文件大小下限不能大于上限');
      return;
    }
    const minSec = durKnown === 'no' ? null : parseScaledInt(durMin, 60);
    const maxSec = durKnown === 'no' ? null : parseScaledInt(durMax, 60);
    if (minSec === 'invalid' || maxSec === 'invalid') {
      setError('实测时长请输入大于 0 的分钟数');
      return;
    }
    if (minSec !== null && maxSec !== null && minSec > maxSec) {
      setError('实测时长下限不能大于上限');
      return;
    }
    setError('');
    commitBatch({
      file_min_bytes: minBytes !== null ? String(minBytes) : '',
      file_max_bytes: maxBytes !== null ? String(maxBytes) : '',
      file_size_known: sizeKnown === 'yes' || sizeKnown === 'no' ? sizeKnown : '',
      file_min_seconds: minSec !== null ? String(minSec) : '',
      file_max_seconds: maxSec !== null ? String(maxSec) : '',
      file_duration_known: durKnown === 'yes' || durKnown === 'no' ? durKnown : '',
    });
  };

  const clearFileFacts = () => {
    setSizeMin('');
    setSizeMax('');
    setSizeKnown('');
    setDurMin('');
    setDurMax('');
    setDurKnown('');
    setError('');
    commitBatch({
      file_min_bytes: '',
      file_max_bytes: '',
      file_size_known: '',
      file_min_seconds: '',
      file_max_seconds: '',
      file_duration_known: '',
    });
  };

  const hasDraftOrApplied = Boolean(
    sizeMin || sizeMax || sizeKnown || durMin || durMax || durKnown ||
    FILE_CRITERIA_KEYS.some((k) => Boolean(values[k])),
  );

  const onInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      applyFileFacts();
    }
  };

  return (
    <div className="space-y-2.5" role="group" aria-label="资料与文件条件">
      <div className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)]/70 p-2.5 space-y-2 text-xs">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[var(--text-dim)] shrink-0">文件大小 (MiB)</span>
            <input
              type="text"
              inputMode="decimal"
              disabled={sizeKnown === 'no'}
              value={sizeMin}
              onChange={(e) => { setSizeMin(e.target.value); setError(''); }}
              onKeyDown={onInputKeyDown}
              placeholder="最小"
              aria-label="文件大小下限 MiB"
              className="w-16 px-2 py-1 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] text-center text-[var(--text-primary)] placeholder:text-[var(--text-faint)] tabular-nums focus:outline-none focus:border-[var(--ink)] disabled:opacity-45 disabled:cursor-not-allowed"
            />
            <span className="text-[var(--text-faint)]">–</span>
            <input
              type="text"
              inputMode="decimal"
              disabled={sizeKnown === 'no'}
              value={sizeMax}
              onChange={(e) => { setSizeMax(e.target.value); setError(''); }}
              onKeyDown={onInputKeyDown}
              placeholder="最大"
              aria-label="文件大小上限 MiB"
              className="w-16 px-2 py-1 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] text-center text-[var(--text-primary)] placeholder:text-[var(--text-faint)] tabular-nums focus:outline-none focus:border-[var(--ink)] disabled:opacity-45 disabled:cursor-not-allowed"
            />
            <select
              aria-label="文件大小是否已知"
              value={sizeKnown}
              onChange={(e) => handleSizeKnownChange(e.target.value)}
              className={`rounded-lg cursor-pointer bg-[var(--bg-root)] border border-[var(--stroke)] py-1 px-1.5 ${sizeKnown ? 'text-[var(--ink)] border-[var(--ink)]' : 'text-[var(--text-dim)]'}`}
            >
              <option value="">不限</option>
              {Object.entries(knownOptions).map(([v, label]) => (
                <option key={v} value={v}>大小{label}</option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[var(--text-dim)] shrink-0">实测时长 (分钟)</span>
            <input
              type="text"
              inputMode="decimal"
              disabled={durKnown === 'no'}
              value={durMin}
              onChange={(e) => { setDurMin(e.target.value); setError(''); }}
              onKeyDown={onInputKeyDown}
              placeholder="最小"
              aria-label="实测时长下限 分钟"
              className="w-16 px-2 py-1 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] text-center text-[var(--text-primary)] placeholder:text-[var(--text-faint)] tabular-nums focus:outline-none focus:border-[var(--ink)] disabled:opacity-45 disabled:cursor-not-allowed"
            />
            <span className="text-[var(--text-faint)]">–</span>
            <input
              type="text"
              inputMode="decimal"
              disabled={durKnown === 'no'}
              value={durMax}
              onChange={(e) => { setDurMax(e.target.value); setError(''); }}
              onKeyDown={onInputKeyDown}
              placeholder="最大"
              aria-label="实测时长上限 分钟"
              className="w-16 px-2 py-1 rounded-lg bg-[var(--bg-root)] border border-[var(--stroke)] text-center text-[var(--text-primary)] placeholder:text-[var(--text-faint)] tabular-nums focus:outline-none focus:border-[var(--ink)] disabled:opacity-45 disabled:cursor-not-allowed"
            />
            <select
              aria-label="实测时长是否已知"
              value={durKnown}
              onChange={(e) => handleDurKnownChange(e.target.value)}
              className={`rounded-lg cursor-pointer bg-[var(--bg-root)] border border-[var(--stroke)] py-1 px-1.5 ${durKnown ? 'text-[var(--ink)] border-[var(--ink)]' : 'text-[var(--text-dim)]'}`}
            >
              <option value="">不限</option>
              {Object.entries(knownOptions).map(([v, label]) => (
                <option key={v} value={v}>时长{label}</option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-1.5 ml-auto">
            {hasDraftOrApplied ? (
              <button
                type="button"
                onClick={clearFileFacts}
                className="px-2 py-1 rounded-lg text-[11px] text-[var(--text-dim)] hover:text-[var(--ink)] cursor-pointer"
              >
                清空
              </button>
            ) : null}
            <button
              type="button"
              onClick={applyFileFacts}
              className="px-3 py-1 rounded-lg bg-[var(--soft)] border border-[var(--stroke-hi)] text-[11px] font-medium text-[var(--ink)] hover:border-[var(--ink)] cursor-pointer"
            >
              确定
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <span className="text-[var(--text-faint)]">
            同一份文件须同时满足字幕、大小和实测时长。未知值不计入范围。
          </span>
          {error ? (
            <span role="alert" className="text-[var(--gold)] font-medium">
              {error}
            </span>
          ) : null}
        </div>
      </div>
      <details className="rounded-xl border border-[var(--stroke)]/80 px-3 py-2">
        <summary className="cursor-pointer text-xs text-[var(--text-dim)] hover:text-white">资料片长、封面与其他资料条件</summary>
        <p className="text-[11px] text-[var(--text-faint)] py-2">资料片长缺失时参考文件。只按实测值查找请用上方范围。</p>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,132px),1fr))] gap-2">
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
      </details>
    </div>
  );
}
