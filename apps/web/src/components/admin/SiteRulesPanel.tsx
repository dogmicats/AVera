import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Cable, ChevronDown, ChevronRight, FileUp, Globe2, RefreshCw, Search, Undo2, X } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMemoryAccess } from '@/components/PersonalMemory';
import { useApp } from '@/state/appStore';
import { siteRequest, type RuleAction, type RuleOffer, type RuleRequest, type RuleState, type SiteRule } from '@/api/siteRules';

const btn = 'inline-flex shrink-0 items-center justify-center gap-1.5 rounded-full border border-[var(--stroke)] px-3 min-h-9 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--soft)] hover:text-[var(--ink)] disabled:opacity-50 transition-colors';
const accept = `${btn} bg-[var(--soft)] !text-[var(--ink)] font-semibold`;
const field = 'min-h-10 min-w-0 max-w-full flex-1 rounded-xl border border-[var(--stroke)] bg-transparent px-3 text-[var(--text-primary)] placeholder:text-[var(--text-faint)] text-sm';
const line = 'rounded-2xl border border-[var(--stroke)]';
const gold = 'text-[var(--gold)]';
const compactHost = (address: string) => address.replace(/^https:\/\//, '') || '未安装';
const when = (value: string) => value && new Date(value).toLocaleString('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const confirmLabel: Partial<Record<RuleAction, string>> = {
  unpin: '更换维护者', pause: '停用', resume: '恢复使用', reset: '恢复内置', rollback: '撤回更新', 'clear-address': '恢复原地址',
};
const MAX_APPROVED_COVERS = 4;
const isHttpsOrigin = (value: unknown): value is string =>
  typeof value === 'string' && /^https:\/\/[^\s<>'"\\]+$/i.test(value.trim());

type Props = { compact?: boolean; focus?: string; onChanged?: () => void };
type Call = (input: RuleRequest) => Promise<void>;

// Keep a new action or result out from under the fixed phone navigation. Only react
// to an explicit expansion or a new reply, never to every keystroke or to the whole list.
function useActionView<T extends HTMLElement>(signal: string) {
  const area = useRef<T>(null);
  useLayoutEffect(() => {
    if (!signal) return;
    const frame = requestAnimationFrame(() => {
      const element = area.current;
      if (!element) return;
      const bounds = element.getBoundingClientRect();
      const bottom = window.innerHeight - (window.matchMedia('(min-width: 768px)').matches ? 16 : 84);
      if (bounds.top < 66 || bounds.bottom > bottom) {
        element.scrollIntoView({ block: 'center', behavior: 'instant' });
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [signal]);
  return area;
}

function RuleNotice({ error, message, busy, refresh }: {
  error: string; message: string; busy: string; refresh: () => void;
}) {
  const ref = useActionView<HTMLDivElement>(busy ? '' : error || message);
  return error ? <div ref={ref} role="alert" className={`flex flex-wrap gap-2 items-center ${gold}`}>
    <span className="min-w-0 [overflow-wrap:anywhere]">{error}</span>
    <button type="button" className={btn} onClick={refresh}>刷新</button>
  </div> : <div ref={ref} role="status" className="text-[var(--ink)] [overflow-wrap:anywhere]">{busy || message}</div>;
}

function OriginChange({ from, to }: { from: string; to: string }) {
  return <p className="flex flex-wrap items-center gap-x-2 gap-y-1 break-all">
    {from && from !== to && <><span className="text-[var(--text-dim)]">{compactHost(from)}</span><span>→</span></>}
    <strong className="font-medium text-[var(--text-primary)]">{compactHost(to)}</strong>
  </p>;
}

function Publisher({ author, fingerprint, known }: { author: string; fingerprint: string; known: boolean }) {
  return <details className="min-w-0">
    <summary className="cursor-pointer break-words text-[var(--text-secondary)]">
      {author} · {known ? '与上次签名一致' : '核对维护者签名'}
    </summary>
    <p className="pt-1">对照维护者另行提供的指纹。签名相符也请核对站点归属。</p>
    <code className="select-all break-all text-[var(--text-dim)]">{fingerprint}</code>
  </details>;
}

function Offer({ item, send, busy, notice }: {
  item: RuleOffer; send: Call; busy: boolean; notice?: ReactNode;
}) {
  const [review, setReview] = useState(false);
  const commands = useActionView<HTMLDivElement>(review ? item.message || 'review' : '');
  const decide = (action: RuleAction) => void send({ kind: 'decide', data: {
    site: item.id, action, base: item.base, digest: item.digest, fingerprint: item.fingerprint,
  } });
  return <article className={`${line} min-w-0 p-3 sm:p-4 space-y-1.5 sm:space-y-2`} data-testid="rule-offer">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <strong className="mr-auto text-sm text-[var(--text-primary)]">{item.name}</strong>
      <span className="font-medium text-[var(--ink)]">{item.from_version ? `v${item.from_version} → ` : '新站点 · '}v{item.version}</span>
    </div>
    <OriginChange from={item.from_origin} to={item.origin} />
    <p className="[overflow-wrap:anywhere]">{item.note}</p>
    {review && <div className="space-y-2 pt-1" data-testid="rule-review">
      <p className="text-[var(--text-dim)]">{item.changes.join('、')} · {item.uses.join('、')}</p>
      <Publisher author={item.author} fingerprint={item.fingerprint} known={item.known} />
      <div className="break-all text-[var(--text-dim)]">来自 {item.via} · 试读 {item.probe}</div>
      {Object.entries(item.routes).map(([prev, next]) => <p key={prev} className="break-all">{prev} → {next}</p>)}
      {Object.entries(item.markers || {}).map(([prev, next]) => <p key={'marker:' + prev} className="break-all">页面标记 · {prev} → {next}</p>)}
      {item.origin !== item.from_origin &&
        <p className={gold}>更新后，全服已启用的相关功能将向新域名发出查询。请核对新地址，原账号凭据不会转交。</p>}
      <p>试读只访问公开页面。更新会再核对一次，通过后生效。</p>
    </div>}
    {notice || (item.message && <p role="status" className={item.checked ? 'text-[var(--ink)]' : gold}>{item.message}</p>)}
    <div ref={commands} className="flex flex-wrap items-center gap-2">
      {!review ? <button type="button" className={accept} disabled={busy} onClick={() => setReview(true)}>查看修订<ChevronRight size={14}/></button>
        : <><button type="button" className={accept} disabled={busy} onClick={() => decide('apply')}>
          {item.from_version ? '试读并更新' : '试读并添加'}</button>
        <button type="button" className={btn} disabled={busy} onClick={() => decide('test')}>仅试读</button>
        <button type="button" className={btn} disabled={busy} onClick={() => setReview(false)}>收起</button></>}
      <button type="button" className={btn} disabled={busy} onClick={() => decide('dismiss')}>暂时略过</button>
    </div>
  </article>;
}

function SiteRow({ item, expanded, toggle, busy, send, trial, coverTrial, notice, onEdit, onCancelCoverTrial }: {
  notice?: ReactNode; onEdit: () => void; onCancelCoverTrial: () => void;
  item: SiteRule; expanded: boolean; toggle: () => void; busy: boolean; send: Call;
  trial: RuleState['trial']; coverTrial: RuleState['cover_trial'];
}) {
  const [question, setQuestion] = useState<RuleAction>();
  const [editing, setEditing] = useState(false);
  const [origin, setOrigin] = useState('');
  const [selectedCovers, setSelectedCovers] = useState<string[]>([]);
  const [removingCover, setRemovingCover] = useState('');
  const input = origin.trim().toLowerCase().replace(/\/+$/, '');
  const host = input && !input.includes('://') ? 'https://' + input : input;
  const matched = trial?.id === item.id && trial?.base === item.base && trial?.origin === host;
  const rawApprovedCovers = Array.isArray(item.approved_covers) ? item.approved_covers : null;
  const supportsCovers = rawApprovedCovers !== null;
  const approvedCovers = rawApprovedCovers
    ? Array.from(new Set(rawApprovedCovers.filter(isHttpsOrigin).map(v => v.trim())))
    : [];
  const approvedCoversKey = approvedCovers.join('\n');
  const approvedSet = new Set(approvedCovers);
  const coverTrialMatched = Boolean(
    supportsCovers &&
      expanded &&
      !item.paused &&
      item.version > 0 &&
      coverTrial &&
      coverTrial.id === item.id &&
      coverTrial.base === item.base &&
      Boolean(coverTrial.receipt) &&
      Array.isArray(coverTrial.candidates),
  );
  const coverCandidates = coverTrialMatched && coverTrial
    ? coverTrial.candidates
        .filter(
          (c): c is { origin: string; count: number } =>
            Boolean(c) &&
            isHttpsOrigin(c.origin) &&
            typeof c.count === 'number' &&
            Number.isFinite(c.count) &&
            c.count >= 0,
        )
        .map(c => ({ origin: c.origin.trim(), count: Math.floor(c.count) }))
        .filter((c, index, arr) => !approvedSet.has(c.origin) && arr.findIndex(x => x.origin === c.origin) === index)
    : [];
  const remainingCoverSlots = Math.max(0, MAX_APPROVED_COVERS - approvedCovers.length);

  useEffect(() => {
    setSelectedCovers([]);
  }, [coverTrial?.receipt, coverTrial?.id, coverTrial?.base, approvedCoversKey, expanded]);

  useEffect(() => {
    setRemovingCover('');
  }, [approvedCoversKey, expanded]);

  const actions = useActionView<HTMLDivElement>(expanded ?
    (question || (editing ? matched ? 'confirm' : 'editing' : removingCover ? 'remove-cover' : coverTrialMatched && coverTrial ? 'cover:' + coverTrial.receipt : item.base)) : '');
  const change = (action: RuleAction) => {
    setEditing(false);
    setRemovingCover('');
    setQuestion(action);
  };
  const toggleCoverCandidate = (candidateOrigin: string) => {
    setSelectedCovers(prev => {
      if (prev.includes(candidateOrigin)) return prev.filter(v => v !== candidateOrigin);
      if (prev.length >= remainingCoverSlots) return prev;
      return [...prev, candidateOrigin];
    });
  };
  const restore = !item.previous_version ? '撤回添加' :
    item.previous_version > item.version ? `重新使用 v${item.previous_version}` : `退回 v${item.previous_version}`;
  const label = (op: RuleAction) => op === 'reset' && !item.bundled ? '移除站点' :
    op === 'rollback' && item.previous_version > item.version ? restore : confirmLabel[op];
  const target = question === 'rollback' ? item.previous_origin : question === 'clear-address' ? item.declared_origin :
    question === 'reset' ? item.builtin_origin : '';
  const status = item.paused ? '已停用' : item.custom_origin ? '已换址' : !item.version ? '已移除' :
    item.installed ? `v${item.version}` : '内置';
  return <article data-site={item.id} className={`min-w-0 px-3 ${expanded ? 'bg-[var(--soft)]/30' : ''}`}>
    <button type="button" onClick={toggle} aria-expanded={expanded}
      className="flex min-h-14 w-full min-w-0 items-center gap-3 py-2 text-left">
      <span className="flex-1 min-w-0">
        <span className="block font-semibold break-words text-[var(--text-primary)]">{item.name}</span>
        <span className="block text-[var(--text-dim)] break-all">{compactHost(item.origin)}</span>
      </span>
      <span className="hidden lg:block text-[var(--text-dim)]">{item.uses.join('、')}</span>
      <span className={status === '内置' ? 'text-[var(--text-dim)]' : 'text-[var(--ink)]'}>{status}</span>
      <ChevronDown size={15} className={expanded ? 'rotate-180' : ''}/>
    </button>
    {expanded && <div ref={actions} className="space-y-2.5 pb-4">
      <p className="text-[var(--text-dim)]">{item.uses.join('、')} · {item.note}{item.changed_at && ` · ${when(item.changed_at)}`}</p>
      {item.installed && <Publisher author={item.author} fingerprint={item.fingerprint} known />}
      {item.custom_origin && <p className="break-all">规则原地址 · {compactHost(item.declared_origin)}</p>}
      <div className="flex flex-wrap gap-2">
        {item.version > 0 && !item.paused && <button type="button" disabled={busy} className={btn}
          onClick={() => { setQuestion(undefined); setRemovingCover(''); setEditing(!editing); }}>更换域名</button>}
        {supportsCovers && item.version > 0 && !item.paused && <button type="button" disabled={busy} className={btn}
          onClick={() => {
            setQuestion(undefined);
            setEditing(false);
            setRemovingCover('');
            setSelectedCovers([]);
            void send({ kind: 'covers', data: { site: item.id, base: item.base, action: 'scan' } });
          }}>检查封面来源</button>}
        {item.custom_origin && <button type="button" disabled={busy} className={btn} onClick={() => change('clear-address')}>恢复原地址</button>}
        {item.can_rollback && <button type="button" disabled={busy} className={btn} onClick={() => change('rollback')}>
          <Undo2 size={14}/> {restore}</button>}
        {item.can_unpin && <button type="button" className={btn} disabled={busy}
          onClick={() => change('unpin')}>更换维护者</button>}
        {item.installed && (!item.can_rollback || item.previous_version !== Number(item.bundled) ||
          item.previous_origin !== item.builtin_origin) &&
          <button type="button" disabled={busy} className={btn} onClick={() => change('reset')}>{label('reset')}</button>}
        {item.id.startsWith('drama.') && item.version > 0 && <button type="button" disabled={busy} className={btn}
          onClick={() => change(item.paused ? 'resume' : 'pause')}>{item.paused ? '恢复使用' : '停用'}</button>}
      </div>
      {question && <div className="space-y-2">
        {target && <OriginChange from={item.origin} to={target}/>}
        <p>{question === 'unpin' ?
          '将解除这家站点的签名绑定，并清除可切回的旧规则。追更和个人记录保留。下次安装前请另行核对新签名。'
          : question === 'pause' || (question === 'reset' && !item.bundled) || (question === 'rollback' && !item.previous_version)
          ? '全服将停用此来源。原有追更、集数和未读仍保留。' : '这次调整对全服生效，其他站点不变。'}</p>
        <div className="flex gap-2">
          <button type="button" className={accept} disabled={busy} onClick={() => void send({ kind: 'decide',
            data: { action: question, site: item.id, base: item.base } })}>确认{label(question)}</button>
          <button type="button" className={btn} disabled={busy} onClick={() => setQuestion(undefined)}>取消</button>
        </div>
      </div>}
      {editing && <form className="space-y-2" onSubmit={e => {
        e.preventDefault();
        if (busy || !host) return;
        void send({ kind: 'address', data: { site: item.id, base: item.base, origin: host } });
      }}>
        <label className="block" htmlFor={`site-${item.id}`}>新域名</label>
        <div className="flex flex-wrap gap-2">
          <input type="text" inputMode="url" id={`site-${item.id}`} value={origin} autoComplete="off" placeholder="新域名，默认使用 HTTPS" maxLength={280}
            spellCheck={false} required className={field} onChange={e => { setOrigin(e.target.value); onEdit(); }} disabled={busy}/>
          <button type="submit" disabled={!host || busy} className={btn}>试读新地址</button>
        </div>
        {!matched ? <p>仅适用于网站迁址。页面结构也变了，请检查规则更新。</p>
          : <><OriginChange from={item.origin} to={trial.origin}/>
            <p role="status">{trial.message}</p>
            <p className={gold}>仅使用你确认的原站新域名。全服相关查询会转至这里，原账号凭据不会转交。</p>
            <div className="flex flex-wrap gap-2"><button type="button" className={accept} disabled={busy}
              onClick={() => void send({ kind: 'address', data: { site: item.id, base: item.base, origin: host, receipt: trial.receipt } })}>确认换址</button>
            <button type="button" className={btn} onClick={() => setEditing(false)}>取消</button></div></>}
      </form>}
      {supportsCovers && (approvedCovers.length > 0 || coverTrialMatched) && (
        <div className="space-y-2 border-t border-[var(--stroke)] pt-2.5 min-w-0">
          {approvedCovers.length > 0 && (
            <div className="space-y-1.5 min-w-0">
              <p className="text-[var(--text-dim)]">
                已允许封面域名（{approvedCovers.length}/{MAX_APPROVED_COVERS}）
              </p>
              {approvedCovers.map(coverOrigin => (
                <div key={coverOrigin} className="space-y-1.5 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <code className="min-w-0 flex-1 break-all text-[var(--text-primary)]">{coverOrigin}</code>
                    {removingCover === coverOrigin ? (
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          disabled={busy}
                          className={accept}
                          onClick={() =>
                            void send({
                              kind: 'covers',
                              data: { site: item.id, base: item.base, action: 'remove', origins: [coverOrigin] },
                            })
                          }
                        >
                          确认撤销
                        </button>
                        <button type="button" disabled={busy} className={btn} onClick={() => setRemovingCover('')}>
                          取消
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        disabled={busy}
                        className={btn}
                        onClick={() => {
                          setQuestion(undefined);
                          setEditing(false);
                          setRemovingCover(coverOrigin);
                        }}
                      >
                        撤销
                      </button>
                    )}
                  </div>
                  {removingCover === coverOrigin && (
                    <p className="text-[var(--text-dim)]">撤销后不再向该域名拉取封面，其他站点不受影响。</p>
                  )}
                </div>
              ))}
            </div>
          )}
          {coverTrialMatched && coverTrial && (
            <div className="space-y-2 min-w-0">
              {coverCandidates.length > 0 ? (
                <>
                  <p className="text-[var(--text-dim)]">
                    试读通过后仅对该站生效；更换域名或规则更新后会清除。每站最多允许 {MAX_APPROVED_COVERS} 个域名
                    {remainingCoverSlots < MAX_APPROVED_COVERS ? `（当前还可新增 ${remainingCoverSlots} 个）` : ''}。
                  </p>
                  <div className="space-y-1.5 min-w-0">
                    {coverCandidates.map(candidate => {
                      const checked = selectedCovers.includes(candidate.origin);
                      const disabled = busy || (!checked && selectedCovers.length >= remainingCoverSlots);
                      return (
                        <label
                          key={candidate.origin}
                          className={`flex min-h-9 items-start gap-2 rounded-xl border border-[var(--stroke)] px-2.5 py-1.5 min-w-0 ${
                            disabled ? 'opacity-60' : 'cursor-pointer hover:bg-[var(--soft)]/40'
                          }`}
                        >
                          <input
                            type="checkbox"
                            className="mt-1 shrink-0"
                            checked={checked}
                            disabled={disabled}
                            onChange={() => toggleCoverCandidate(candidate.origin)}
                          />
                          <span className="min-w-0 flex-1 space-y-0.5">
                            <code className="block break-all text-[var(--text-primary)]">{candidate.origin}</code>
                            <span className="block text-[var(--text-dim)] tabular-nums">涉及 {candidate.count} 张</span>
                          </span>
                        </label>
                      );
                    })}
                  </div>
                  {remainingCoverSlots === 0 ? (
                    <p className={gold}>当前已达每站 {MAX_APPROVED_COVERS} 个封面域名上限，请先撤销已有域名后再新增。</p>
                  ) : (
                    <p className={gold}>
                      点击「试读并允许」将访问选中的图片域名并附带来源首页，不会发送片库和登录资料。
                    </p>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      className={accept}
                      disabled={busy || selectedCovers.length === 0 || remainingCoverSlots === 0}
                      onClick={() =>
                        void send({
                          kind: 'covers',
                          data: {
                            site: item.id,
                            base: item.base,
                            action: 'allow',
                            origins: selectedCovers,
                            receipt: coverTrial.receipt,
                          },
                        })
                      }
                    >
                      试读并允许
                    </button>
                    <button
                      type="button"
                      className={btn}
                      disabled={busy}
                      onClick={() => {
                        setSelectedCovers([]);
                        onCancelCoverTrial();
                      }}
                    >
                      取消
                    </button>
                  </div>
                </>
              ) : (
                <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                  {!notice && <p className="text-[var(--text-dim)]">当前目录未发现新的外部封面域名。</p>}
                  <button type="button" className={btn} disabled={busy} onClick={onCancelCoverTrial}>
                    收起
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
      {notice}
    </div>}
  </article>;
}

function Channels({ data, busy, send, setError }: {
  data: RuleState; busy: boolean; send: Call; setError: (text: string) => void;
}) {
  const [address, setAddress] = useState('');
  const [removing, setRemoving] = useState('');
  const file = useRef<HTMLInputElement>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  return <details className={`${line} p-3`}>
    <summary className="cursor-pointer font-medium text-[var(--text-primary)]">订阅与离线更新{data.feeds.length > 0 ? ` · ${data.feeds.length} 个订阅` : ''}</summary>
    <div className="space-y-3 pt-3">
      <p>订阅后每 12 小时检查一次。只提醒，不自动替换。</p>
      {data.feeds.map(f => <div key={f.id} className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <strong className="mr-auto break-all">{f.host}</strong>
          {removing === f.id
            ? <><button type="button" className={btn} disabled={busy} onClick={() => void send({ kind: 'subscription',
              data: { id: f.id, fingerprint: f.fingerprint, follow: false } })}>确认停止订阅</button>
              <button type="button" className={btn} onClick={() => setRemoving('')}>取消</button></>
            : <button type="button" className={btn} onClick={() => setRemoving(f.id)}>停止订阅</button>}
        </div>
        <Publisher author={f.author} fingerprint={f.fingerprint} known />
      </div>)}
      <form className="flex flex-wrap gap-2" onSubmit={e => {
        e.preventDefault();
        if (!busy && address.trim()) void send({ kind: 'check', data: { address: address.trim() } });
      }}>
        <input type="url" className={field} disabled={busy} aria-label="规则订阅地址" autoComplete="off" maxLength={360}
          placeholder="维护者提供的 HTTPS 规则地址" value={address} onChange={e => setAddress(e.target.value)} required />
        <button type="submit" disabled={!address.trim() || busy} className={btn}>检查地址</button>
      </form>
      {data.offers.map(f => <div key={f.id} className="space-y-2">
        <strong className="block break-all">{f.host}</strong>
        <Publisher author={f.author} fingerprint={f.fingerprint} known={false}/>
        <button type="button" className={btn} disabled={busy} onClick={() => void send({ kind: 'subscription',
          data: { id: f.id, fingerprint: f.fingerprint, follow: true } })}>订阅这位维护者</button>
      </div>)}
      <div className="flex flex-wrap gap-2 items-center">
        <input type="file" className="hidden" ref={file} accept=".json,application/json" aria-label="选择签名规则包" onChange={async e => {
          const chosen = e.target.files?.[0];
          e.target.value = '';
          if (!chosen || busy) return;
          if (chosen.size > 256 * 1024 || !chosen.size) { setError('请选择不超过 256 KB 的站点规则包。'); return; }
          try {
            const content = await chosen.text();
            if (alive.current) await send({ kind: 'check', data: { content } });
          } catch { if (alive.current) setError('未读到文件，请重新选择。'); }
        }}/>
        <button type="button" className={btn} disabled={busy} onClick={() => file.current?.click()}><FileUp size={15}/>打开规则包</button>
        <span className="text-[var(--text-dim)]">只接受带签名的 JSON 文件</span>
      </div>
    </div>
  </details>;
}

const groups = ['全部', '短剧', '追更查缺', '资源嗅探', '刮削', '演员', '站外网红', '字幕', '预告', '已调整'];
const GROUP_LABELS: Record<string, string> = {
  资源嗅探: '找片源',
  站外网红: '国产/网黄',
};

function Manager({ compact, focus, onChanged }: Props) {
  const [params] = useSearchParams();
  const group = compact ? '短剧' : params.get('group') || '';
  const [opened, setOpened] = useState(!!focus || (!compact && !!group) || params.get('sub') === 'sites');
  const [expanded, setExpanded] = useState(focus || (!compact && params.get('site')) || '');
  const [kind, setKind] = useState(groups.includes(group) ? group : '全部');
  const [filter, setFilter] = useState('');
  const [state, setState] = useState<RuleState>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [at, setAt] = useState('');
  const [unsupported, setUnsupported] = useState(false);
  const inflight = useRef<AbortController | null>(null);
  const after = useRef(onChanged);
  after.current = onChanged;

  const send = useCallback<Call>(async input => {
    if (inflight.current) return;
    const ac = new AbortController();
    inflight.current = ac;
    const candidate = input.kind === 'decide' && !!input.data.digest;
    setAt(input.kind === 'address' || input.kind === 'decide' || input.kind === 'covers'
      ? (candidate ? 'offer:' : 'row:') + input.data.site : '');
    if (input.kind === 'address') {
      setState(prev => prev && ({ ...prev, trial: undefined, cover_trial: undefined, message: '' }));
    } else if (input.kind === 'decide') {
      setState(prev => prev && ({ ...prev, cover_trial: undefined }));
    } else if (input.kind === 'covers') {
      setState(prev => prev && ({
        ...prev,
        cover_trial: input.data.action === 'allow' ? prev.cover_trial : undefined,
        message: '',
      }));
    }
    const testing = input.kind === 'address' || (input.kind === 'decide' && ['apply', 'test'].includes(input.data.action));
    const coverBusy = input.kind === 'covers'
      ? input.data.action === 'scan'
        ? '正在检查目录封面来源…'
        : input.data.action === 'allow'
          ? '正在试读选中的封面域名…'
          : '正在撤销封面来源…'
      : '';
    setBusy(input.kind === 'check' ? '正在检查更新…' : coverBusy || (testing ? '正在核对公开页面…' : '正在读取站点…'));
    setError('');
    try {
      const data = await siteRequest(input, ac.signal);
      if (ac.signal.aborted) return;
      setState(data);
      if (input.kind === 'check') {
        setOpened(true);
        if (!compact && (input.data.content || input.data.address)) { setFilter(''); setKind('全部'); }
      }
      if ((input.kind === 'decide' && input.data.action !== 'test' && input.data.action !== 'dismiss')
          || (input.kind === 'address' && input.data.receipt)) {
        setAt('row:' + input.data.site);
        setExpanded(input.data.site);
        after.current?.();
      } else if (input.kind === 'covers') {
        setAt('row:' + input.data.site);
        setExpanded(input.data.site);
        if (input.data.action !== 'scan') {
          after.current?.();
        }
      }
    } catch (err) {
      if (ac.signal.aborted) return;
      const status = (err as { status?: number })?.status;
      if (status === 404 && input.kind === 'read') setUnsupported(true);
      if (status === 401 || status === 403) setState(undefined);
      const text = err instanceof Error && status === 409 && /^[\u4e00-\u9fff][^<>\n]{1,140}$/.test(err.message) ? err.message :
        status === 401 || status === 403 ? '请使用管理员账号重新登录。' :
        input.kind === 'read' ? '暂时读不到站点信息，其他插件仍可使用。' :
        '没有收到确认。请先刷新查看当前版本。';
      setError(text);
    } finally {
      if (inflight.current === ac) { inflight.current = null; setBusy(''); }
    }
  }, [compact]);

  useEffect(() => {
    void send({ kind: 'read' });
    return () => { inflight.current?.abort(); inflight.current = null; };
  }, [send]);

  if (unsupported || (!state && !error)) return null;
  const working = !!busy;
  const scope = (i: { id: string }) => !compact || (focus ? focus === i.id : i.id.startsWith('drama.'));
  const candidates = state?.pending.filter(scope) || [];
  const rows = state?.items.filter(scope) || [];
  const query = filter.trim().toLowerCase();
  const adjusted = (r: SiteRule) => r.paused || r.custom_origin || r.installed || r.can_rollback || r.can_unpin ||
    (Array.isArray(r.approved_covers) && r.approved_covers.length > 0);
  const updated = new Set(rows.filter(adjusted).map(row => row.id));
  const matches = (r: SiteRule | RuleOffer) => (kind === '全部' ||
    (kind === '已调整' ? updated.has(r.id) : r.uses.some(u => u.includes(kind)))) &&
    [r.name, r.origin, ...r.uses].join(' ').toLowerCase().includes(query);
  const visibleOffers = candidates.filter(matches);
  const filtered = rows.filter(matches);
  const message = state?.pending.some(it => it.message && state.message.startsWith(it.message)) ||
    state?.trial?.message === state?.message ? '' : state?.message;
  const nearRow = at === 'row:' + expanded && filtered.some(row => row.id === expanded);
  const nearOffer = visibleOffers.some(offer => at === 'offer:' + offer.id);
  const inline = state && opened && (nearRow || nearOffer);
  const notice = (error || busy || message) ?
    <RuleNotice error={error} busy={busy} message={message || ''} refresh={() => void send({ kind: 'read' })}/> : null;
  const summary = candidates.length ? `${candidates.length} 份修订待核对` :
    state?.issues.length ? '部分来源未查完' : state?.checked_at ? `上次检查 ${when(state.checked_at)}` :
    '网站迁址或改版时，单独修复';
  return <section className={`${compact ? 'min-w-0' : 'glass-card p-4 sm:p-5'} space-y-3 text-xs text-[var(--text-secondary)] leading-relaxed`}
    data-testid="site-rules" aria-label="站点规则">
    <header className="flex flex-wrap gap-2 items-center">
      <button type="button" className="flex items-center gap-2.5 mr-auto text-left focus-visible:outline" aria-expanded={opened}
        onClick={() => setOpened(v => !v)}>
        <span className="rounded-full p-2 bg-[var(--soft)] text-[var(--ink)]"><Globe2 size={18}/></span>
        <span>
          <span className="flex gap-1 items-center font-semibold text-sm text-[var(--text-primary)]">站点规则
            <ChevronDown size={14} className={opened ? 'rotate-180' : ''}/></span>
          <span className={candidates.length ? 'text-[var(--ink)]' : 'text-[var(--text-dim)]'}>{summary}</span>
        </span>
      </button>
      <button type="button" disabled={working} className={btn} onClick={() => void send({ kind: 'check', data: {} })}>
        <RefreshCw size={14} className={working ? 'animate-spin' : ''}/>检查更新</button>
    </header>
    {!inline && notice}
    {state && opened && <>
      {state.issues.filter(x => x !== state.message).map((msg, i) => <p className={gold} key={i}>{msg}</p>)}
      <Channels data={state} busy={working} send={send} setError={reason => { setAt(''); setError(reason); }}/>
      {visibleOffers.length > 0 && <div className={`grid min-w-0 gap-3 items-start ${!compact && visibleOffers.length > 1 ? 'lg:grid-cols-2' : ''}`}>
        {visibleOffers.map(offer => <Offer key={offer.digest + offer.base} item={offer} send={send}
          notice={at === 'offer:' + offer.id ? notice : null} busy={working}/>)}
      </div>}
      {compact && (focus || state.pending.length > candidates.length) &&
        <Link className="inline-block text-[var(--ink)]" to="/admin?tab=plugins&sub=sites">查看所有站点与修订 →</Link>}
      {!compact && <>
        <div className="flex min-w-0 items-center gap-2">
          <Search size={16}/>
          <input className={field} type="search" value={filter} onChange={e => setFilter(e.target.value)}
            autoComplete="off" maxLength={80} placeholder="搜索站点、地址或功能" aria-label="搜索站点"/>
          {filter && <button type="button" onClick={() => setFilter('')} className={btn} aria-label="清空站点搜索"><X size={15}/></button>}
        </div>
        <nav className="flex flex-wrap gap-1.5" aria-label="筛选站点">
          {groups.map(groupName => <button type="button" key={groupName} className={groupName === kind ? accept : btn}
            aria-pressed={groupName === kind} onClick={() => setKind(groupName)}>{GROUP_LABELS[groupName] || groupName}</button>)}
        </nav>
      </>}
      <div className={`${line} divide-y divide-[var(--stroke)]`}>
        {filtered.map(row => <SiteRow key={row.id + row.base} item={row} busy={working} send={send}
          expanded={expanded === row.id} trial={state.trial} coverTrial={state.cover_trial}
          notice={at === 'row:' + row.id ? notice : null}
          onEdit={() => { if (error && at === 'row:' + row.id) setError(''); }}
          onCancelCoverTrial={() => setState(prev => prev && ({ ...prev, cover_trial: undefined }))}
          toggle={() => setExpanded(expanded === row.id ? '' : row.id)}/>)}
        {!filtered.length && <div className="p-3 text-[var(--text-dim)]">{kind === '已调整' && !query ? '当前都在使用内置规则。' : '没有符合条件的站点。'}</div>}
      </div>
      {!compact && <details className="px-2">
        <summary className="cursor-pointer">需要重新登录的连接</summary>
        <p className="pt-2">私人连接请到原处核对。站点规则不会迁移账号、密钥或网盘直链。</p>
        <div className="flex flex-wrap gap-2 pt-2">
          <Link className={btn} to="/admin?tab=sources"><Cable size={14}/>媒体库与挂载</Link>
          <Link className={btn} to="/admin?tab=scraper">刮削账号与镜像</Link>
          <Link className={btn} to="/admin?tab=ai">翻译与模型</Link>
          <Link className={btn} to="/admin?tab=subtitles">字幕服务</Link>
        </div>
      </details>}
    </>}
  </section>;
}

export function SiteRulesPanel(props: Props) {
  const { enabled, scope } = useMemoryAccess();
  const { authUser } = useApp();
  if (!enabled || authUser?.role !== 'admin') return null;
  return <Manager key={scope + (props.focus || '')} {...props}/>;
}
