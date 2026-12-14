import { useCallback, useEffect, useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Loader2, Plus, Tag, X } from 'lucide-react';
import { transport, TransportError } from '@/adapters/transport';
import { useMemoryAccess } from './PersonalMemory';

export interface PersonalTagItem {
  id: number;
  name: string;
}

interface PersonalTagsData {
  items: PersonalTagItem[];
  common: string[];
}

type TagActionSource = 'input' | 'recent' | 'remove';

interface TagSubmitError {
  name: string;
  present: boolean;
  source: TagActionSource;
  message: string;
}

export interface PersonalTagsProps {
  itemId: number;
  returnLabel?: string;
}

const FOCUS = 'focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--text-primary)]';
const PILL_BTN = `inline-flex items-center gap-1 rounded-full border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--text-primary)_6%,transparent)] hover:bg-[color-mix(in_srgb,var(--text-primary)_12%,transparent)] px-2.5 py-1 text-xs text-[var(--text-dim)] hover:text-[var(--text-primary)] transition-colors cursor-pointer disabled:opacity-50 ${FOCUS}`;
const TAG_PILL = `inline-flex items-center gap-1 rounded-full border border-[var(--stroke-hi)] bg-[var(--soft)] hover:border-[var(--ink)] px-2.5 py-1 text-xs text-[var(--ink)] hover:text-[var(--text-primary)] transition-colors cursor-pointer ${FOCUS}`;

// Non-persistent per-account memory cache mapping personal tag ID -> display name.
// Never written to URL or localStorage; cleared on account switch or logout.
let cachedTagScope = '';
const personalTagNames = new Map<number, string>();

function syncTagNameScope(scope: string) {
  if (!scope) {
    cachedTagScope = '';
    personalTagNames.clear();
    return;
  }
  if (cachedTagScope !== scope) {
    cachedTagScope = scope;
    personalTagNames.clear();
  }
}

export function rememberPersonalTagName(scope: string, id: number, name: string) {
  syncTagNameScope(scope);
  if (!scope) return;
  const tagId = Number(id);
  const label = name.trim();
  if (Number.isSafeInteger(tagId) && tagId > 0 && label) {
    personalTagNames.set(tagId, label);
  }
}

export function getPersonalTagName(scope: string, id: number | string): string | undefined {
  if (!scope || cachedTagScope !== scope) return undefined;
  const raw = typeof id === 'string' ? id.trim() : String(id);
  if (!/^[1-9]\d*$/.test(raw)) return undefined;
  return personalTagNames.get(Number(raw));
}

export function clearPersonalTagNames() {
  cachedTagScope = '';
  personalTagNames.clear();
}

function personalTagsKey(scope: string, itemId: number) {
  return ['personal-tags', scope, itemId] as const;
}

function normalizePersonalTags(raw: unknown): PersonalTagsData {
  const obj = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  const rawItems = Array.isArray(obj.items) ? obj.items : [];
  const seenIds = new Set<number>();
  const items: PersonalTagItem[] = [];
  for (const entry of rawItems) {
    if (!entry || typeof entry !== 'object') continue;
    const rec = entry as Record<string, unknown>;
    const id = Number(rec.id);
    const name = typeof rec.name === 'string' ? rec.name.trim() : '';
    if (!Number.isSafeInteger(id) || id <= 0 || !name || seenIds.has(id)) continue;
    seenIds.add(id);
    items.push({ id, name });
  }
  const rawCommon = Array.isArray(obj.common) ? obj.common : [];
  const seenCommon = new Set<string>();
  const common: string[] = [];
  for (const entry of rawCommon) {
    if (typeof entry !== 'string') continue;
    const name = entry.trim();
    if (!name || seenCommon.has(name)) continue;
    seenCommon.add(name);
    common.push(name);
  }
  return { items, common };
}

async function fetchPersonalTags(itemId: number, signal?: AbortSignal): Promise<PersonalTagsData> {
  const raw = await transport.request<unknown>(`/api/v1/memories/${itemId}/tags`, { signal });
  return normalizePersonalTags(raw);
}

async function updatePersonalTag(
  itemId: number,
  name: string,
  present: boolean,
  signal?: AbortSignal,
): Promise<PersonalTagsData> {
  const raw = await transport.request<unknown>(`/api/v1/memories/${itemId}/tags`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, present }),
    signal,
  });
  return normalizePersonalTags(raw);
}

function isHiddenTagsError(err: unknown): boolean {
  return err instanceof TransportError && (err.status === 404 || err.status === 401 || err.status === 403);
}

function formatTagError(err: unknown, present: boolean): string {
  if (err instanceof TransportError) {
    if (err.status === 401) return '登录状态已失效，请重新登录';
    if (err.status === 403) return '当前账号无权修改个人标签';
    if (err.status === 400 || err.status === 422) return '标签名称无效或超出长度限制';
    if (err.status === 0 || err.status === 408) return '连接中断，更改未保存，请重试';
  }
  return present ? '添加标签失败，请重试' : '移除标签失败，请重试';
}

export function PersonalTags({ itemId, returnLabel }: PersonalTagsProps) {
  const { enabled, scope } = useMemoryAccess();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const panelId = useId();
  const validItemId = Number.isSafeInteger(itemId) && itemId > 0;

  const [open, setOpen] = useState(false);
  const [input, setInput] = useState('');
  const [confirmRemoveId, setConfirmRemoveId] = useState<number | null>(null);
  const [pending, setPending] = useState(false);
  const [submitError, setSubmitError] = useState<TagSubmitError | null>(null);

  const inputRef = useRef(input);
  inputRef.current = input;
  const inputElRef = useRef<HTMLInputElement | null>(null);
  const pendingRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const mountedRef = useRef(true);
  const liveRef = useRef({ enabled, scope, itemId });
  liveRef.current = { enabled, scope, itemId };
  const lastScopeRef = useRef(scope);

  const resetLocalState = useCallback(() => {
    seqRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    pendingRef.current = false;
    setOpen(false);
    setInput('');
    setConfirmRemoveId(null);
    setPending(false);
    setSubmitError(null);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      seqRef.current += 1;
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, []);

  useEffect(() => {
    const prevScope = lastScopeRef.current;
    syncTagNameScope(enabled ? scope : '');
    if (!enabled || prevScope !== scope) {
      resetLocalState();
      if (!enabled) {
        qc.removeQueries({ queryKey: ['personal-tags'] });
      } else if (prevScope && prevScope !== scope) {
        qc.removeQueries({ queryKey: ['personal-tags', prevScope] });
      }
    }
    lastScopeRef.current = scope;
  }, [enabled, scope, qc, resetLocalState]);

  useEffect(() => {
    resetLocalState();
  }, [itemId, resetLocalState]);

  const query = useQuery({
    queryKey: personalTagsKey(scope, itemId),
    queryFn: ({ signal }) => fetchPersonalTags(itemId, signal),
    enabled: enabled && validItemId,
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });

  const items = query.data?.items ?? [];
  const common = query.data?.common ?? [];

  useEffect(() => {
    if (!enabled || !scope || items.length === 0) return;
    for (const t of items) rememberPersonalTagName(scope, t.id, t.name);
  }, [enabled, scope, items]);

  useEffect(() => {
    if (confirmRemoveId !== null && !items.some((t) => t.id === confirmRemoveId)) {
      setConfirmRemoveId(null);
    }
  }, [confirmRemoveId, items]);

  const boundNames = useMemo(() => new Set(items.map((t) => t.name)), [items]);
  const suggestions = useMemo(() => common.filter((name) => !boundNames.has(name)), [common, boundNames]);
  const trimmedInput = input.trim();
  const isAlreadyBound = Boolean(trimmedInput) && boundNames.has(trimmedInput);

  const mutateTag = useCallback(async (rawName: string, present: boolean, source: TagActionSource) => {
    const name = rawName.trim();
    if (!name || pendingRef.current || !liveRef.current.enabled || !Number.isSafeInteger(liveRef.current.itemId) || liveRef.current.itemId <= 0) {
      return;
    }
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const seq = ++seqRef.current;
    const snapScope = liveRef.current.scope;
    const snapItemId = liveRef.current.itemId;
    pendingRef.current = true;
    setPending(true);
    setSubmitError(null);

    const isStillCurrent = () =>
      mountedRef.current &&
      seq === seqRef.current &&
      liveRef.current.enabled &&
      liveRef.current.scope === snapScope &&
      liveRef.current.itemId === snapItemId;

    try {
      const next = await updatePersonalTag(snapItemId, name, present, ctrl.signal);
      if (!isStillCurrent()) return;
      for (const t of next.items) rememberPersonalTagName(snapScope, t.id, t.name);
      qc.setQueryData(personalTagsKey(snapScope, snapItemId), next);
      if (present && source === 'input' && inputRef.current.trim() === name) {
        setInput('');
      }
      setConfirmRemoveId(null);
      setSubmitError(null);
      void qc.invalidateQueries({ queryKey: ['facets-page', 'user_tag'] });
      void qc.invalidateQueries({ queryKey: ['browse'] });
      void qc.invalidateQueries({
        queryKey: ['personal-tags', snapScope],
        predicate: (q) => q.queryKey[2] !== snapItemId,
      });
    } catch (err) {
      if (ctrl.signal.aborted || !isStillCurrent()) return;
      setSubmitError({ name, present, source, message: formatTagError(err, present) });
    } finally {
      if (seq === seqRef.current) {
        pendingRef.current = false;
        if (mountedRef.current) setPending(false);
      }
    }
  }, [qc]);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!trimmedInput || isAlreadyBound || pending) return;
    void mutateTag(trimmedInput, true, 'input');
  };

  const handleTrayKeyDown = (e: KeyboardEvent) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    if (confirmRemoveId !== null) {
      setConfirmRemoveId(null);
    } else {
      setOpen(false);
      setSubmitError(null);
    }
  };

  const toggleOpen = () => {
    setConfirmRemoveId(null);
    setSubmitError(null);
    setOpen((prev) => {
      const next = !prev;
      if (next) {
        requestAnimationFrame(() => inputElRef.current?.focus({ preventScroll: true }));
      }
      return next;
    });
  };

  if (!enabled || !validItemId || query.isPending) return null;
  if (query.isError) {
    if (isHiddenTagsError(query.error)) return null;
    return (
      <div className="pt-2 border-t border-[var(--stroke)] flex flex-wrap items-center gap-2 text-xs text-[var(--text-dim)]">
        <span>我的标签加载失败</span>
        <button
          type="button"
          onClick={() => void query.refetch()}
          className={PILL_BTN}
        >
          重试
        </button>
      </div>
    );
  }

  return (
    <div className="pt-2.5 border-t border-[var(--stroke)] space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={toggleOpen}
          className={open ? `${TAG_PILL} font-medium` : PILL_BTN}
        >
          <Plus className={`w-3 h-3 shrink-0 transition-transform ${open ? 'rotate-45' : ''}`} aria-hidden="true" />
          <span>{open ? '收起我的标签' : '我的标签'}</span>
        </button>

        {!open && items.map((tag) => (
          <button
            key={tag.id}
            type="button"
            onClick={() => {
              rememberPersonalTagName(scope, tag.id, tag.name);
              navigate(`/library?facetKind=user_tag_id&facetName=${tag.id}`, {
                state: { returnTo: `/item/${itemId}`, returnLabel: returnLabel || '返回作品' },
              });
            }}
            className={TAG_PILL}
          >
            <Tag className="w-3 h-3 shrink-0 opacity-75" aria-hidden="true" />
            <span className="max-w-[12rem] truncate">{tag.name}</span>
          </button>
        ))}
      </div>

      {open && (
        <div
          id={panelId}
          role="region"
          aria-label="管理我的标签"
          onKeyDown={handleTrayKeyDown}
          className="rounded-xl border border-[var(--stroke)] bg-[color-mix(in_srgb,var(--card)_55%,transparent)] p-2.5 space-y-2"
        >
          {items.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              {items.map((tag) => {
                const confirming = confirmRemoveId === tag.id;
                return confirming ? (
                  <span
                    key={tag.id}
                    className="inline-flex items-center gap-1 rounded-full border border-[var(--danger)] bg-[color-mix(in_srgb,var(--danger)_12%,transparent)] px-2.5 py-0.5 text-xs text-[var(--text-primary)]"
                  >
                    <span className="max-w-[10rem] truncate">{tag.name}</span>
                    <button
                      type="button"
                      disabled={pending}
                      onClick={() => void mutateTag(tag.name, false, 'remove')}
                      className={`rounded-full px-1.5 py-0.5 text-[11px] font-medium text-[var(--danger)] hover:underline cursor-pointer disabled:opacity-50 ${FOCUS}`}
                    >
                      确认移除
                    </button>
                    <button
                      type="button"
                      disabled={pending}
                      onClick={() => setConfirmRemoveId(null)}
                      className={`rounded-full px-1 py-0.5 text-[11px] text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-50 ${FOCUS}`}
                    >
                      取消
                    </button>
                  </span>
                ) : (
                  <span
                    key={tag.id}
                    className="inline-flex items-center gap-1 rounded-full border border-[var(--stroke-hi)] bg-[var(--soft)] pl-2.5 pr-1.5 py-0.5 text-xs text-[var(--ink)]"
                  >
                    <span className="max-w-[12rem] truncate">{tag.name}</span>
                    <button
                      type="button"
                      disabled={pending}
                      aria-label={`移除我的标签 ${tag.name}`}
                      title="移除标签"
                      onClick={() => {
                        setSubmitError(null);
                        setConfirmRemoveId(tag.id);
                      }}
                      className={`p-0.5 rounded-full text-[var(--text-dim)] hover:text-[var(--danger)] cursor-pointer disabled:opacity-50 ${FOCUS}`}
                    >
                      <X className="w-3 h-3" aria-hidden="true" />
                    </button>
                  </span>
                );
              })}
            </div>
          )}

          <form onSubmit={handleSubmit} className="flex items-center gap-1.5">
            <input
              ref={inputElRef}
              type="text"
              maxLength={40}
              autoComplete="off"
              spellCheck={false}
              disabled={pending}
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                if (submitError?.source === 'input') setSubmitError(null);
              }}
              placeholder="输入我的标签，回车添加"
              aria-label="输入我的标签"
              className={`min-w-0 flex-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] disabled:opacity-60 ${FOCUS}`}
            />
            <button
              type="submit"
              disabled={pending || !trimmedInput || isAlreadyBound}
              className={PILL_BTN}
            >
              {pending ? <Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" /> : <Plus className="w-3 h-3" aria-hidden="true" />}
              <span>添加</span>
            </button>
          </form>

          {isAlreadyBound && (
            <p className="text-[11px] text-[var(--text-dim)]">这部作品已有「{trimmedInput}」</p>
          )}

          {suggestions.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-[var(--text-faint)]">最近</span>
              {suggestions.map((name) => (
                <button
                  key={name}
                  type="button"
                  disabled={pending}
                  onClick={() => void mutateTag(name, true, 'recent')}
                  className={PILL_BTN}
                >
                  <Plus className="w-2.5 h-2.5 shrink-0 opacity-75" aria-hidden="true" />
                  <span className="max-w-[10rem] truncate">{name}</span>
                </button>
              ))}
            </div>
          )}

          {submitError && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--danger)] bg-[color-mix(in_srgb,var(--danger)_10%,transparent)] px-2.5 py-1.5 text-xs"
            >
              <span className="text-[var(--danger)] min-w-0 flex-1 break-words">{submitError.message}</span>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  disabled={pending}
                  onClick={() => void mutateTag(submitError.name, submitError.present, submitError.source)}
                  className={`rounded-full border border-[var(--stroke-hi)] bg-[var(--soft)] px-2 py-0.5 text-[11px] text-[var(--ink)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-50 ${FOCUS}`}
                >
                  重试
                </button>
                <button
                  type="button"
                  aria-label="关闭错误提示"
                  onClick={() => setSubmitError(null)}
                  className={`p-0.5 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer ${FOCUS}`}
                >
                  <X className="w-3 h-3" aria-hidden="true" />
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
