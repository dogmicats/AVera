import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  BookmarkPlus,
  Check,
  Image,
  Lock,
  MoreHorizontal,
  Plus,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Tag,
  Undo2,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  MAX_REFS,
  findConflicts,
  formatSelectionParts,
  hasSelection,
  isTermExcluded,
  isTermIncluded,
  matchesTermSearch,
  resolveTermName,
  type BrowseSuggestionGroup,
  type GalleryPreferences,
  type Selection,
  type Term,
} from './gallery';

export type OrPickerState =
  | { mode: 'add-to-group'; groupIndex: number }
  | { mode: 'choose-target-group'; termId: string }
  | null;

interface ConditionBarProps {
  query: Selection;
  termMap: ReadonlyMap<string, Term>;
  refThumbs: ReadonlyMap<string, string>;
  invalidRefIds: ReadonlySet<string>;
  editedIds: ReadonlySet<string>;
  editingChannelName: string | null;
  busy: boolean;
  onRemoveTermFromGroup: (groupIndex: number, termId: string) => void;
  onRemoveGroup: (groupIndex: number) => void;
  onRemoveExclude: (termId: string) => void;
  onMoveToExclude: (termId: string) => void;
  onRemoveRef: (photoId: string) => void;
  onReplaceRef: (photoId: string) => void;
  onRemoveInvalidRefs: () => void;
  onClearText: () => void;
  onClearActor: () => void;
  onClearExcludeActor: () => void;
  onClearAll: () => void;
  onResolveKeepInclude: (termId: string) => void;
  onResolveKeepExclude: (termId: string) => void;
  onOpenAddOrForGroup: (groupIndex: number) => void;
  onOpenSave: (kind: 'channel' | 'label') => void;
  onUndoTerm: (termId: string) => void;
  onResetTerm: (termId: string) => void;
  onReduceTerm: (termId: string) => void;
}

export const ConditionBar: React.FC<ConditionBarProps> = ({
  query,
  termMap,
  refThumbs,
  invalidRefIds,
  editedIds,
  editingChannelName,
  busy,
  onRemoveTermFromGroup,
  onRemoveGroup,
  onRemoveExclude,
  onMoveToExclude,
  onRemoveRef,
  onReplaceRef,
  onRemoveInvalidRefs,
  onClearText,
  onClearActor,
  onClearExcludeActor,
  onClearAll,
  onResolveKeepInclude,
  onResolveKeepExclude,
  onOpenAddOrForGroup,
  onOpenSave,
  onUndoTerm,
  onResetTerm,
  onReduceTerm,
}) => {
  const [openMenuGroup, setOpenMenuGroup] = useState<number | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const conflicts = useMemo(() => findConflicts(query), [query]);

  useEffect(() => {
    if (openMenuGroup === null) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenMenuGroup(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenMenuGroup(null);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [openMenuGroup]);

  if (!hasSelection(query)) return null;

  return (
    <div className="glass-card edge-light-subtle p-3 space-y-2.5">
      <div className="flex flex-wrap items-center gap-1.5">
        {query.groups.map((group, groupIndex) => {
          const isOrGroup = group.length > 1;
          const singleTermId = !isOrGroup ? group[0] : null;
          const isSingleEdited = singleTermId ? editedIds.has(singleTermId) : false;
          const menuOpen = openMenuGroup === groupIndex;

          return (
            <div
              key={`${groupIndex}-${group.join('|')}`}
              ref={menuOpen ? menuRef : undefined}
              className="relative inline-flex items-center flex-wrap gap-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] px-2.5 py-1 text-xs text-[var(--ink)]"
            >
              {group.map((termId, idx) => (
                <React.Fragment key={termId}>
                  {idx > 0 ? (
                    <span className="text-[11px] font-semibold text-[var(--text-dim)] px-0.5">或</span>
                  ) : null}
                  <span className="inline-flex items-center gap-1 font-medium">
                    <span>{resolveTermName(termMap, termId)}</span>
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={`移除${resolveTermName(termMap, termId)}`}
                      onClick={() => onRemoveTermFromGroup(groupIndex, termId)}
                      className="rounded-full p-0.5 text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-raised)] transition-colors cursor-pointer"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </span>
                </React.Fragment>
              ))}

              <button
                type="button"
                disabled={busy}
                aria-label="也可以是"
                title="添加备选条件（也可以是）"
                onClick={() => {
                  setOpenMenuGroup(null);
                  onOpenAddOrForGroup(groupIndex);
                }}
                className="rounded-full px-1.5 py-0.5 text-[11px] text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-raised)] transition-colors cursor-pointer"
              >
                +或
              </button>

              {singleTermId ? (
                <button
                  type="button"
                  disabled={busy}
                  aria-label="更多操作"
                  aria-expanded={menuOpen}
                  onClick={() => setOpenMenuGroup(menuOpen ? null : groupIndex)}
                  className="rounded-full p-0.5 text-[var(--text-dim)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-raised)] transition-colors cursor-pointer"
                >
                  <MoreHorizontal className="w-3.5 h-3.5" />
                </button>
              ) : (
                <button
                  type="button"
                  disabled={busy}
                  aria-label="移除整组"
                  title="移除整组条件"
                  onClick={() => onRemoveGroup(groupIndex)}
                  className="rounded-full px-1 py-0.5 text-[10px] text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  删组
                </button>
              )}

              {menuOpen && singleTermId ? (
                <div className="absolute left-0 top-full mt-1.5 z-40 w-44 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-1.5 shadow-xl space-y-0.5 text-xs text-[var(--text-primary)]">
                  <button
                    type="button"
                    onClick={() => {
                      setOpenMenuGroup(null);
                      onOpenAddOrForGroup(groupIndex);
                    }}
                    className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] transition-colors cursor-pointer"
                  >
                    也可以是…
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setOpenMenuGroup(null);
                      onMoveToExclude(singleTermId);
                    }}
                    className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] transition-colors cursor-pointer"
                  >
                    改为这次不要
                  </button>
                  {isSingleEdited ? (
                    <>
                      <button
                        type="button"
                        onClick={() => {
                          setOpenMenuGroup(null);
                          onUndoTerm(singleTermId);
                        }}
                        className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] transition-colors cursor-pointer"
                      >
                        撤销上次修正
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setOpenMenuGroup(null);
                          onResetTerm(singleTermId);
                        }}
                        className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] transition-colors cursor-pointer"
                      >
                        恢复公共默认
                      </button>
                    </>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => {
                      setOpenMenuGroup(null);
                      onReduceTerm(singleTermId);
                    }}
                    className="w-full text-left px-2.5 py-1.5 rounded-lg text-[var(--text-dim)] hover:bg-[var(--soft)] hover:text-[var(--text-primary)] transition-colors cursor-pointer"
                  >
                    减少这类推荐
                  </button>
                </div>
              ) : null}
            </div>
          );
        })}

        {query.exclude.map((termId) => (
          <span
            key={`ex-${termId}`}
            className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-raised)] border border-dashed border-[var(--gold)]/60 px-2.5 py-1 text-xs text-[var(--gold)]"
          >
            <span>排除：{resolveTermName(termMap, termId)}</span>
            <button
              type="button"
              disabled={busy}
              aria-label={`取消排除${resolveTermName(termMap, termId)}`}
              onClick={() => onRemoveExclude(termId)}
              className="rounded-full p-0.5 hover:bg-[var(--soft)] transition-colors cursor-pointer"
            >
              <X className="w-3 h-3" />
            </button>
          </span>
        ))}

        {query.refs.map((refId, idx) => {
          const invalid = invalidRefIds.has(refId);
          const thumbUrl = invalid ? undefined : refThumbs.get(refId);
          return (
            <span
              key={`ref-${refId}`}
              className={`inline-flex items-center gap-1.5 rounded-full border pl-1.5 pr-2 py-0.5 text-xs ${
                invalid
                  ? 'bg-[var(--bg-raised)] border-dashed border-[var(--gold)]/60 text-[var(--gold)]'
                  : 'bg-[var(--card)] border-[var(--stroke-hi)] text-[var(--text-primary)]'
              }`}
            >
              {thumbUrl ? (
                <img
                  src={transport.resolveMediaUrl(thumbUrl)}
                  alt={`参考图 ${idx + 1}`}
                  className="w-5 h-5 rounded-full object-cover bg-[var(--bg-root)]"
                />
              ) : (
                <span className="w-5 h-5 rounded-full bg-[var(--bg-raised)] inline-flex items-center justify-center text-[var(--text-dim)]">
                  <Image className="w-3 h-3" />
                </span>
              )}
              <span>{invalid ? `失效参考图 ${idx + 1}` : `参考图 ${idx + 1}`}</span>
              {invalid ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onReplaceRef(refId)}
                  className="underline text-[11px] cursor-pointer"
                >
                  替换
                </button>
              ) : null}
              <button
                type="button"
                disabled={busy}
                aria-label={`移除参考图 ${idx + 1}`}
                onClick={() => onRemoveRef(refId)}
                className="rounded-full p-0.5 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <X className="w-3 h-3" />
              </button>
            </span>
          );
        })}

        {query.text.trim() ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-[var(--card)] border border-[var(--stroke-hi)] px-2.5 py-1 text-xs text-[var(--text-primary)]">
            <Search className="w-3 h-3 text-[var(--ink)] shrink-0" />
            <span className="max-w-44 truncate">{query.text.trim()}</span>
            <button
              type="button"
              disabled={busy}
              aria-label="清空描述"
              onClick={onClearText}
              className="rounded-full p-0.5 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-3 h-3" />
            </button>
          </span>
        ) : null}

        {query.actor?.trim() ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-[var(--soft)] border border-[var(--stroke-hi)] px-2.5 py-1 text-xs text-[var(--ink)]">
            <span className="max-w-44 truncate">演员：{query.actor.trim()}</span>
            <button
              type="button"
              disabled={busy}
              aria-label="取消保留演员"
              onClick={onClearActor}
              className="rounded-full p-0.5 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-3 h-3" />
            </button>
          </span>
        ) : null}

        {query.exclude_actor?.trim() ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-raised)] border border-dashed border-[var(--gold)]/60 px-2.5 py-1 text-xs text-[var(--gold)]">
            <span className="max-w-44 truncate">换人（不含 {query.exclude_actor.trim()}）</span>
            <button
              type="button"
              disabled={busy}
              aria-label="取消换人条件"
              onClick={onClearExcludeActor}
              className="rounded-full p-0.5 hover:bg-[var(--soft)] transition-colors cursor-pointer"
            >
              <X className="w-3 h-3" />
            </button>
          </span>
        ) : null}

        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={busy || conflicts.length > 0 || invalidRefIds.size > 0}
            onClick={() => onOpenSave('channel')}
            className="inline-flex items-center gap-1 rounded-full bg-[var(--accent)] text-[var(--on-accent)] px-3 py-1 text-xs font-semibold disabled:opacity-50 cursor-pointer"
          >
            <BookmarkPlus className="w-3.5 h-3.5" />
            <span>{editingChannelName ? '保存修改' : '保存为频道'}</span>
          </button>
          {!editingChannelName ? (
            <button
              type="button"
              disabled={busy || conflicts.length > 0 || invalidRefIds.size > 0}
              onClick={() => onOpenSave('label')}
              className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-raised)] border border-[var(--stroke-hi)] text-[var(--text-primary)] px-2.5 py-1 text-xs hover:bg-[var(--soft)] disabled:opacity-50 cursor-pointer"
            >
              <Tag className="w-3.5 h-3.5 text-[var(--ink)]" />
              <span>存为标签</span>
            </button>
          ) : null}
          <button
            type="button"
            disabled={busy}
            onClick={onClearAll}
            className="px-2 py-1 text-xs text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            清空
          </button>
        </div>
      </div>

      {invalidRefIds.size > 0 ? (
        <div
          role="alert"
          className="rounded-xl bg-[var(--bg-raised)] border border-[var(--gold)]/60 px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
        >
          <span className="text-[var(--gold)]">
            {invalidRefIds.size} 张参考图已失效或无访问权限，请移除或重选。
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={busy}
              onClick={onRemoveInvalidRefs}
              className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-2.5 py-1 text-[11px] font-medium cursor-pointer"
            >
              移除失效引用
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                const firstInvalid = query.refs.find((id) => invalidRefIds.has(id));
                if (firstInvalid) onReplaceRef(firstInvalid);
              }}
              className="rounded-full bg-[var(--card)] border border-[var(--stroke-hi)] text-[var(--text-primary)] px-2.5 py-1 text-[11px] cursor-pointer"
            >
              替换参考图
            </button>
          </div>
        </div>
      ) : null}

      {conflicts.length > 0 ? (
        <div
          role="alert"
          className="rounded-xl bg-[var(--bg-raised)] border border-[var(--gold)]/60 px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
        >
          <span className="text-[var(--gold)]">
            {conflicts.map((id) => resolveTermName(termMap, id)).join('、')} 同时被要求和排除，请先决定保留哪一边。
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            {conflicts.map((id) => (
              <React.Fragment key={id}>
                <button
                  type="button"
                  onClick={() => onResolveKeepInclude(id)}
                  className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-2.5 py-1 text-[11px] font-medium cursor-pointer"
                >
                  保留包含「{resolveTermName(termMap, id)}」
                </button>
                <button
                  type="button"
                  onClick={() => onResolveKeepExclude(id)}
                  className="rounded-full bg-[var(--card)] border border-[var(--gold)]/60 text-[var(--gold)] px-2.5 py-1 text-[11px] font-medium cursor-pointer"
                >
                  改为排除「{resolveTermName(termMap, id)}」
                </button>
              </React.Fragment>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
};

interface SuggestionRowsProps {
  suggestions: BrowseSuggestionGroup[];
  query: Selection;
  busy: boolean;
  onToggleTerm: (termId: string) => void;
  onAddAnd: (termId: string) => void;
  onStartOrForUnselected: (termId: string) => void;
  onExcludeTerm: (termId: string) => void;
  onReduceTerm: (termId: string) => void;
}

export const SuggestionRows: React.FC<SuggestionRowsProps> = ({
  suggestions,
  query,
  busy,
  onToggleTerm,
  onAddAnd,
  onStartOrForUnselected,
  onExcludeTerm,
  onReduceTerm,
}) => {
  const [openTermKey, setOpenTermKey] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!openTermKey) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenTermKey(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenTermKey(null);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [openTermKey]);

  const visibleGroups = useMemo(
    () =>
      suggestions
        .map((group) => ({
          title: group.title,
          terms: group.terms.filter((t) => !isTermExcluded(query, t.id)),
        }))
        .filter((g) => g.terms.length > 0),
    [suggestions, query],
  );

  if (visibleGroups.length === 0) return null;

  return (
    <div className="glass-card edge-light-subtle px-3 py-2.5 space-y-2">
      {visibleGroups.map((group) => (
        <div key={group.title} className="flex items-start gap-2 text-xs">
          <span className="shrink-0 pt-1 text-[var(--text-dim)] min-w-14">{group.title}</span>
          <div className="flex flex-wrap items-center gap-1.5 min-w-0 flex-1">
            {group.terms.map((term) => {
              const active = isTermIncluded(query, term.id);
              const key = `${group.title}:${term.id}`;
              const menuOpen = openTermKey === key;
              return (
                <div
                  key={key}
                  ref={menuOpen ? menuRef : undefined}
                  className={`relative inline-flex items-center rounded-full border transition-colors ${
                    active
                      ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium'
                      : 'bg-[var(--bg-raised)] border-[var(--stroke)] text-[var(--text-primary)]'
                  }`}
                >
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onToggleTerm(term.id)}
                    className="pl-2.5 pr-1 py-1 inline-flex items-center gap-1 cursor-pointer"
                  >
                    <span>{term.name}</span>
                    {term.count > 0 ? (
                      <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{term.count}</span>
                    ) : null}
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={`${term.name}更多操作`}
                    aria-expanded={menuOpen}
                    onClick={() => setOpenTermKey(menuOpen ? null : key)}
                    className="pr-1.5 pl-0.5 py-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                  >
                    <MoreHorizontal className="w-3.5 h-3.5" />
                  </button>

                  {menuOpen ? (
                    <div className="absolute left-0 top-full mt-1 z-40 w-40 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] p-1.5 shadow-xl space-y-0.5 text-xs text-[var(--text-primary)]">
                      <button
                        type="button"
                        onClick={() => {
                          setOpenTermKey(null);
                          onAddAnd(term.id);
                        }}
                        className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] cursor-pointer"
                      >
                        加入条件
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setOpenTermKey(null);
                          onStartOrForUnselected(term.id);
                        }}
                        className="w-full text-left px-2.5 py-1.5 rounded-lg hover:bg-[var(--soft)] cursor-pointer"
                      >
                        也可以是…
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setOpenTermKey(null);
                          onExcludeTerm(term.id);
                        }}
                        className="w-full text-left px-2.5 py-1.5 rounded-lg text-[var(--gold)] hover:bg-[var(--soft)] cursor-pointer"
                      >
                        这次不要
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setOpenTermKey(null);
                          onReduceTerm(term.id);
                        }}
                        className="w-full text-left px-2.5 py-1.5 rounded-lg text-[var(--text-dim)] hover:bg-[var(--soft)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        减少推荐
                      </button>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
};

interface SearchAndCreateBarProps {
  mode: 'search' | 'create';
  initialText: string;
  terms: Term[];
  query: Selection;
  refThumbs: ReadonlyMap<string, string>;
  invalidRefIds: ReadonlySet<string>;
  busy: boolean;
  onClose: () => void;
  onSubmitText: (text: string) => void;
  onAddAnd: (termId: string) => void;
  onStartOrForUnselected: (termId: string) => void;
  onExcludeTerm: (termId: string) => void;
  onRemoveRef: (photoId: string) => void;
  onReplaceRef: (photoId: string) => void;
  onOpenSave: (kind: 'channel' | 'label') => void;
}

const TERM_BATCH = 48;

export const SearchAndCreateBar: React.FC<SearchAndCreateBarProps> = ({
  mode,
  initialText,
  terms,
  query,
  refThumbs,
  invalidRefIds,
  busy,
  onClose,
  onSubmitText,
  onAddAnd,
  onStartOrForUnselected,
  onExcludeTerm,
  onRemoveRef,
  onReplaceRef,
  onOpenSave,
}) => {
  const [draft, setDraft] = useState(initialText);
  const [activeGroup, setActiveGroup] = useState<string>('');
  const [evidenceFilter, setEvidenceFilter] = useState<'all' | 'matched' | 'zero'>('all');
  const [showAllTerms, setShowAllTerms] = useState(false);

  useEffect(() => {
    setDraft(initialText);
  }, [initialText]);

  useEffect(() => {
    setShowAllTerms(false);
  }, [draft, activeGroup, evidenceFilter]);

  const termGroups = useMemo(() => {
    const out: string[] = [];
    const seen = new Set<string>();
    for (const t of terms) {
      if (t.group && !seen.has(t.group)) {
        seen.add(t.group);
        out.push(t.group);
      }
    }
    return out;
  }, [terms]);

  const matchedTerms = useMemo(() => {
    return terms.filter((t) => {
      if (activeGroup && t.group !== activeGroup) return false;
      if (evidenceFilter === 'matched' && t.count <= 0) return false;
      if (evidenceFilter === 'zero' && t.count > 0) return false;
      return matchesTermSearch(t, draft);
    });
  }, [terms, draft, activeGroup, evidenceFilter]);

  const displayedTerms = useMemo(
    () => (showAllTerms || draft.trim() ? matchedTerms : matchedTerms.slice(0, TERM_BATCH)),
    [matchedTerms, showAllTerms, draft],
  );

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onSubmitText(draft.trim());
  };

  return (
    <div className="glass-card edge-light p-3 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-[var(--text-primary)] inline-flex items-center gap-1.5">
          {mode === 'create' ? (
            <>
              <Plus className="w-3.5 h-3.5 text-[var(--ink)]" /> 探索并创建
            </>
          ) : (
            <>
              <Search className="w-3.5 h-3.5 text-[var(--ink)]" /> 搜索与完整词表
            </>
          )}
        </span>
        <button
          type="button"
          aria-label="关闭"
          onClick={onClose}
          className="p-1 rounded-lg text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      <form onSubmit={handleSubmit} className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-44">
          <Search className="w-4 h-4 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            autoFocus
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={
              mode === 'create'
                ? '如：白衬衫，坐在办公室窗边'
                : '搜词、别名或描述…'
            }
            aria-label="搜索或描述想要的画面"
            className="w-full pl-9 pr-8 py-2 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke-hi)] text-sm text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
          />
          {draft ? (
            <button
              type="button"
              aria-label="清空输入"
              onClick={() => setDraft('')}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          ) : null}
        </div>
        <button
          type="submit"
          disabled={busy}
          className="rounded-xl bg-[var(--accent)] text-[var(--on-accent)] px-3.5 py-2 text-xs font-semibold disabled:opacity-50 cursor-pointer shrink-0"
        >
          {mode === 'create' ? '看匹配图' : '查找'}
        </button>
      </form>

      {mode === 'create' ? (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
          <div className="flex flex-wrap items-center gap-1.5">
            <span>参考图 {query.refs.length}/{MAX_REFS}</span>
            {query.refs.map((refId, idx) => {
              const invalid = invalidRefIds.has(refId);
              const url = invalid ? undefined : refThumbs.get(refId);
              return (
                <span
                  key={refId}
                  className={`inline-flex items-center gap-1 rounded-full border pl-1 pr-2 py-0.5 ${
                    invalid
                      ? 'bg-[var(--bg-raised)] border-dashed border-[var(--gold)]/60 text-[var(--gold)]'
                      : 'bg-[var(--bg-raised)] border-[var(--stroke)] text-[var(--text-primary)]'
                  }`}
                >
                  {url ? (
                    <img
                      src={transport.resolveMediaUrl(url)}
                      alt={`参考图 ${idx + 1}`}
                      className="w-4 h-4 rounded-full object-cover"
                    />
                  ) : (
                    <Image className="w-3.5 h-3.5 text-[var(--text-dim)]" />
                  )}
                  <span>{invalid ? `失效 #${idx + 1}` : `#${idx + 1}`}</span>
                  {invalid ? (
                    <button
                      type="button"
                      onClick={() => onReplaceRef(refId)}
                      className="underline text-[10px] cursor-pointer"
                    >
                      替换
                    </button>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => onRemoveRef(refId)}
                    aria-label={`移除参考图 ${idx + 1}`}
                    className="cursor-pointer"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </span>
              );
            })}
          </div>
          {hasSelection(query) && invalidRefIds.size === 0 ? (
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={busy}
                onClick={() => onOpenSave('channel')}
                className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-2.5 py-1 text-xs font-medium cursor-pointer"
              >
                存为频道
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => onOpenSave('label')}
                className="rounded-full bg-[var(--bg-raised)] border border-[var(--stroke-hi)] text-[var(--text-primary)] px-2.5 py-1 text-xs cursor-pointer"
              >
                存为标签
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      {terms.length > 0 ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px]">
            <div className="flex items-center gap-1 overflow-x-auto pb-0.5 max-w-full">
              <button
                type="button"
                onClick={() => setActiveGroup('')}
                className={`shrink-0 rounded-full px-2 py-0.5 border cursor-pointer ${
                  activeGroup === ''
                    ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium'
                    : 'bg-[var(--card)] border-[var(--stroke)] text-[var(--text-dim)]'
                }`}
              >
                全部分类
              </button>
              {termGroups.map((grp) => (
                <button
                  key={grp}
                  type="button"
                  onClick={() => setActiveGroup(activeGroup === grp ? '' : grp)}
                  className={`shrink-0 rounded-full px-2 py-0.5 border cursor-pointer ${
                    activeGroup === grp
                      ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)] font-medium'
                      : 'bg-[var(--card)] border-[var(--stroke)] text-[var(--text-dim)]'
                  }`}
                >
                  {grp}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-1 shrink-0">
              {([
                { id: 'all', label: '全部' },
                { id: 'matched', label: '有命中' },
                { id: 'zero', label: '无证据' },
              ] as const).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setEvidenceFilter(opt.id)}
                  className={`rounded-full px-2 py-0.5 cursor-pointer ${
                    evidenceFilter === opt.id
                      ? 'bg-[var(--soft)] text-[var(--ink)] font-medium'
                      : 'text-[var(--text-faint)] hover:text-[var(--text-primary)]'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
              <span className="text-[var(--text-faint)] tabular-nums ml-1">{matchedTerms.length} 词</span>
            </div>
          </div>

          {displayedTerms.length > 0 ? (
            <div className="flex flex-wrap gap-1.5 max-h-56 overflow-y-auto pr-1">
              {displayedTerms.map((term) => {
                const included = isTermIncluded(query, term.id);
                const excluded = isTermExcluded(query, term.id);
                return (
                  <div
                    key={term.id}
                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-1 text-xs ${
                      included
                        ? 'bg-[var(--soft)] border-[var(--stroke-hi)] text-[var(--ink)]'
                        : excluded
                          ? 'bg-[var(--bg-raised)] border-dashed border-[var(--gold)]/60 text-[var(--gold)]'
                          : 'bg-[var(--bg-raised)] border-[var(--stroke)] text-[var(--text-primary)]'
                    }`}
                  >
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onAddAnd(term.id)}
                      className="inline-flex items-center gap-1 cursor-pointer"
                    >
                      <span>{term.name}</span>
                      {term.count > 0 ? (
                        <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{term.count}</span>
                      ) : (
                        <span className="text-[10px] text-[var(--text-faint)]">0</span>
                      )}
                    </button>
                    {query.groups.length > 0 ? (
                      <button
                        type="button"
                        disabled={busy}
                        title="也可以是"
                        onClick={() => onStartOrForUnselected(term.id)}
                        className="text-[10px] px-1 rounded bg-[var(--card)] text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        或
                      </button>
                    ) : null}
                    <button
                      type="button"
                      disabled={busy}
                      title="这次不要"
                      onClick={() => onExcludeTerm(term.id)}
                      className="text-[10px] px-1 rounded bg-[var(--card)] text-[var(--gold)] hover:bg-[var(--soft)] cursor-pointer"
                    >
                      不要
                    </button>
                  </div>
                );
              })}
              {!showAllTerms && !draft.trim() && matchedTerms.length > displayedTerms.length ? (
                <button
                  type="button"
                  onClick={() => setShowAllTerms(true)}
                  className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-3 py-1 text-xs font-medium cursor-pointer"
                >
                  展开全部 {matchedTerms.length} 词
                </button>
              ) : null}
            </div>
          ) : (
            <div className="text-xs text-[var(--text-dim)]">
              {draft.trim() ? '词表无直接匹配，可直接查找句子。' : '当前筛选下没有词项。'}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
};

interface OrPickerDialogProps {
  picker: OrPickerState;
  query: Selection;
  terms: Term[];
  termMap: ReadonlyMap<string, Term>;
  onClose: () => void;
  onAddTermOr: (groupIndex: number, termId: string) => void;
  onAddTermAnd: (termId: string) => void;
}

export const OrPickerDialog: React.FC<OrPickerDialogProps> = ({
  picker,
  query,
  terms,
  termMap,
  onClose,
  onAddTermOr,
  onAddTermAnd,
}) => {
  const [filterText, setFilterText] = useState('');
  const [showAllOr, setShowAllOr] = useState(false);

  useEffect(() => {
    setFilterText('');
    setShowAllOr(false);
  }, [picker]);

  useEffect(() => {
    if (!picker) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [picker, onClose]);

  if (!picker) return null;

  if (picker.mode === 'choose-target-group') {
    const termLabel = resolveTermName(termMap, picker.termId);
    return (
      <div
        role="dialog"
        aria-modal="true"
        aria-label="选择也可以是的目标条件"
        onClick={(e) => {
          if (e.target === e.currentTarget) onClose();
        }}
        className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[var(--bg-root)]/75 backdrop-blur-sm"
      >
        <div className="w-full max-w-sm rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] edge-light p-4 space-y-3 shadow-2xl">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-[var(--text-primary)]">
              将「{termLabel}」作为哪一项的备选？
            </h3>
            <button
              type="button"
              aria-label="关闭"
              onClick={onClose}
              className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          {query.groups.length === 0 ? (
            <div className="space-y-2.5 text-xs text-[var(--text-dim)]">
              <p>当前还没有已选条件，可先将其作为第一个条件加入。</p>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  className="px-3 py-1.5 rounded-xl bg-[var(--card)] text-[var(--text-dim)] cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={() => {
                    onAddTermAnd(picker.termId);
                    onClose();
                  }}
                  className="px-3 py-1.5 rounded-xl bg-[var(--accent)] text-[var(--on-accent)] font-semibold cursor-pointer"
                >
                  加入条件
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-1.5">
              {query.groups.map((group, idx) => (
                <button
                  key={`${idx}-${group.join('|')}`}
                  type="button"
                  onClick={() => {
                    onAddTermOr(idx, picker.termId);
                    onClose();
                  }}
                  className="w-full text-left px-3 py-2 rounded-xl bg-[var(--card)] border border-[var(--stroke)] hover:border-[var(--stroke-hi)] hover:bg-[var(--soft)] text-xs text-[var(--text-primary)] transition-colors cursor-pointer"
                >
                  {group.map((id) => resolveTermName(termMap, id)).join(' 或 ')} → 改为包含「{termLabel}」任选其一
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  const targetGroup = query.groups[picker.groupIndex] ?? [];
  const targetLabel = targetGroup.map((id) => resolveTermName(termMap, id)).join(' 或 ');
  const allCandidates = terms
    .filter((t) => !targetGroup.includes(t.id) && !isTermExcluded(query, t.id))
    .filter((t) => matchesTermSearch(t, filterText));
  const candidates = showAllOr || filterText.trim() ? allCandidates : allCandidates.slice(0, TERM_BATCH);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="添加备选条件"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[var(--bg-root)]/75 backdrop-blur-sm"
    >
      <div className="w-full max-w-md rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] edge-light p-4 space-y-3 shadow-2xl">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">
            「{targetLabel}」也可以是
          </h3>
          <button
            type="button"
            aria-label="关闭"
            onClick={onClose}
            className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
        <input
          autoFocus
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
          placeholder="搜索备选标签…"
          className="w-full px-3 py-2 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke-hi)] text-xs text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
        />
        <div className="flex flex-wrap gap-1.5 max-h-56 overflow-y-auto">
          {candidates.length > 0 ? (
            <>
              {candidates.map((term) => (
                <button
                  key={term.id}
                  type="button"
                  onClick={() => {
                    onAddTermOr(picker.groupIndex, term.id);
                    onClose();
                  }}
                  className="inline-flex items-center gap-1 rounded-full bg-[var(--card)] border border-[var(--stroke)] hover:bg-[var(--soft)] hover:text-[var(--ink)] px-2.5 py-1 text-xs text-[var(--text-primary)] cursor-pointer"
                >
                  <span>{term.name}</span>
                  {term.count > 0 ? (
                    <span className="text-[10px] text-[var(--text-faint)] tabular-nums">{term.count}</span>
                  ) : null}
                </button>
              ))}
              {!showAllOr && !filterText.trim() && allCandidates.length > candidates.length ? (
                <button
                  type="button"
                  onClick={() => setShowAllOr(true)}
                  className="rounded-full bg-[var(--soft)] text-[var(--ink)] px-2.5 py-1 text-xs font-medium cursor-pointer"
                >
                  展开全部 {allCandidates.length} 词
                </button>
              ) : null}
            </>
          ) : (
            <span className="text-xs text-[var(--text-dim)]">没有匹配的可选标签。</span>
          )}
        </div>
      </div>
    </div>
  );
};

interface SaveRuleDialogProps {
  open: boolean;
  kind: 'channel' | 'label';
  editingChannelId: string | null;
  defaultName: string;
  query: Selection;
  termMap: ReadonlyMap<string, Term>;
  busy: boolean;
  onClose: () => void;
  onConfirm: (kind: 'channel' | 'label', name: string) => void;
}

export const SaveRuleDialog: React.FC<SaveRuleDialogProps> = ({
  open,
  kind: initialKind,
  editingChannelId,
  defaultName,
  query,
  termMap,
  busy,
  onClose,
  onConfirm,
}) => {
  const [kind, setKind] = useState<'channel' | 'label'>(initialKind);
  const [name, setName] = useState(defaultName);

  useEffect(() => {
    if (open) {
      setKind(editingChannelId ? 'channel' : initialKind);
      setName(defaultName);
    }
  }, [open, initialKind, defaultName, editingChannelId]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const summaryParts = formatSelectionParts(query, termMap);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="保存视觉规则"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[var(--bg-root)]/75 backdrop-blur-sm"
    >
      <div className="w-full max-w-md rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] edge-light p-4 space-y-3.5 shadow-2xl">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">
            {editingChannelId
              ? '更新私人频道条件'
              : kind === 'channel'
                ? '保存为私人频道'
                : '保存为私人视觉标签'}
          </h3>
          <button
            type="button"
            aria-label="关闭"
            onClick={onClose}
            className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {!editingChannelId ? (
          <div className="grid grid-cols-2 gap-1.5 p-1 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke)] text-xs">
            <button
              type="button"
              onClick={() => setKind('channel')}
              className={`py-1.5 rounded-lg font-medium transition-colors cursor-pointer ${
                kind === 'channel'
                  ? 'bg-[var(--soft)] text-[var(--ink)]'
                  : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
              }`}
            >
              私人频道（持续更新）
            </button>
            <button
              type="button"
              onClick={() => setKind('label')}
              className={`py-1.5 rounded-lg font-medium transition-colors cursor-pointer ${
                kind === 'label'
                  ? 'bg-[var(--soft)] text-[var(--ink)]'
                  : 'text-[var(--text-dim)] hover:text-[var(--text-primary)]'
              }`}
            >
              私人标签（可复用）
            </button>
          </div>
        ) : null}

        <div className="space-y-1.5">
          <label className="block text-xs text-[var(--text-dim)]">名称</label>
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && name.trim() && !busy) {
                onConfirm(kind, name.trim());
              }
            }}
            placeholder={kind === 'channel' ? '输入私人频道名称' : '输入私人标签名称'}
            className="w-full px-3 py-2 rounded-xl bg-[var(--bg-root)] border border-[var(--stroke-hi)] text-sm text-[var(--text-primary)] placeholder:text-[var(--text-faint)] focus:outline-none focus:border-[var(--ink)]"
          />
        </div>

        <div className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] p-2.5 space-y-1.5 text-xs">
          <div className="text-[var(--text-dim)]">将保存的完整条件</div>
          <div className="flex flex-wrap gap-1.5">
            {summaryParts.map((part) => (
              <span
                key={part}
                className="rounded-full bg-[var(--bg-raised)] border border-[var(--stroke)] px-2 py-0.5 text-[11px] text-[var(--text-primary)]"
              >
                {part}
              </span>
            ))}
          </div>
          {query.exclude.length > 0 ? (
            <div className="text-[11px] text-[var(--text-faint)]">
              排除项仅在当前私人频道内生效，不影响其他频道与长期推荐。
            </div>
          ) : null}
        </div>

        <div className="flex items-center justify-end gap-2 pt-1">
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            className="px-3 py-1.5 rounded-xl bg-[var(--card)] text-xs text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            取消
          </button>
          <button
            type="button"
            disabled={busy || !name.trim()}
            onClick={() => onConfirm(kind, name.trim())}
            className="inline-flex items-center gap-1 px-4 py-1.5 rounded-xl bg-[var(--accent)] text-[var(--on-accent)] text-xs font-semibold disabled:opacity-50 cursor-pointer"
          >
            <Check className="w-3.5 h-3.5" />
            <span>{busy ? '保存中…' : editingChannelId ? '保存修改' : '确认保存'}</span>
          </button>
        </div>
      </div>
    </div>
  );
};

interface PreferencesPanelProps {
  open: boolean;
  incognito: boolean;
  preferences: GalleryPreferences;
  reduced: Term[];
  edited: string[];
  termMap: ReadonlyMap<string, Term>;
  busy: boolean;
  onClose: () => void;
  onTogglePref: (op: 'personalized' | 'paused' | 'recent', value: boolean) => void;
  onClearRecent: () => void;
  onClearPreferences: () => void;
  onRestoreReduced: (termId: string) => void;
  onUndoTerm: (termId: string) => void;
  onResetTerm: (termId: string) => void;
}

export const PreferencesPanel: React.FC<PreferencesPanelProps> = ({
  open,
  incognito,
  preferences,
  reduced,
  edited,
  termMap,
  busy,
  onClose,
  onTogglePref,
  onClearRecent,
  onClearPreferences,
  onRestoreReduced,
  onUndoTerm,
  onResetTerm,
}) => {
  const [confirmClearPrefs, setConfirmClearPrefs] = useState(false);

  useEffect(() => {
    if (!open) setConfirmClearPrefs(false);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="偏好与记录控制"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[var(--bg-root)]/75 backdrop-blur-sm"
    >
      <div className="w-full max-w-md max-h-[85vh] overflow-y-auto rounded-2xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] edge-light p-4 space-y-4 shadow-2xl text-xs">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-[var(--text-primary)] inline-flex items-center gap-1.5">
            <SlidersHorizontal className="w-4 h-4 text-[var(--ink)]" /> 偏好与记录控制
          </h3>
          <button
            type="button"
            aria-label="关闭"
            onClick={onClose}
            className="p-1 text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {incognito ? (
          <div className="rounded-xl bg-[var(--card)] border border-[var(--gold)]/50 px-3 py-2 text-[var(--gold)] inline-flex items-center gap-2 w-full">
            <Lock className="w-3.5 h-3.5 shrink-0" />
            <span>当前为无痕浏览，不会写入长期偏好与最近浏览记录。</span>
          </div>
        ) : null}

        <div className="space-y-2">
          <label className="flex items-center justify-between gap-3 rounded-xl bg-[var(--card)] border border-[var(--stroke)] px-3 py-2.5 cursor-pointer">
            <div>
              <div className="text-[var(--text-primary)] font-medium">个性化排序</div>
              <div className="text-[11px] text-[var(--text-dim)]">关闭后不再使用推断画像排序</div>
            </div>
            <input
              type="checkbox"
              disabled={busy}
              checked={preferences.personalized}
              onChange={(e) => onTogglePref('personalized', e.target.checked)}
              className="w-4 h-4 accent-[var(--accent)]"
            />
          </label>

          <label className="flex items-center justify-between gap-3 rounded-xl bg-[var(--card)] border border-[var(--stroke)] px-3 py-2.5 cursor-pointer">
            <div>
              <div className="text-[var(--text-primary)] font-medium">暂停记录偏好</div>
              <div className="text-[11px] text-[var(--text-dim)]">暂停后本次与后续探索不新增偏好记录</div>
            </div>
            <input
              type="checkbox"
              disabled={busy}
              checked={preferences.paused}
              onChange={(e) => onTogglePref('paused', e.target.checked)}
              className="w-4 h-4 accent-[var(--accent)]"
            />
          </label>

          <label className="flex items-center justify-between gap-3 rounded-xl bg-[var(--card)] border border-[var(--stroke)] px-3 py-2.5 cursor-pointer">
            <div>
              <div className="text-[var(--text-primary)] font-medium">记录最近浏览</div>
              <div className="text-[11px] text-[var(--text-dim)]">控制「我的」中的最近浏览主题列表</div>
            </div>
            <input
              type="checkbox"
              disabled={busy}
              checked={preferences.recent}
              onChange={(e) => onTogglePref('recent', e.target.checked)}
              className="w-4 h-4 accent-[var(--accent)]"
            />
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-[var(--stroke)]">
          <button
            type="button"
            disabled={busy}
            onClick={onClearRecent}
            className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] hover:bg-[var(--soft)] px-3 py-1.5 text-[var(--text-primary)] cursor-pointer"
          >
            清除最近浏览
          </button>

          {!confirmClearPrefs ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmClearPrefs(true)}
              className="rounded-xl bg-[var(--card)] border border-[var(--stroke)] hover:bg-[var(--soft)] px-3 py-1.5 text-[var(--text-primary)] cursor-pointer"
            >
              清除推断偏好
            </button>
          ) : (
            <div className="w-full rounded-xl bg-[var(--card)] border border-[var(--gold)]/60 p-2.5 space-y-2">
              <div className="text-[var(--text-primary)]">
                确认清除所有推断偏好？不会删除你的剧照收藏、自建标签与私人频道。
              </div>
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setConfirmClearPrefs(false)}
                  className="px-2.5 py-1 rounded-lg bg-[var(--bg-raised)] text-[var(--text-dim)] cursor-pointer"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setConfirmClearPrefs(false);
                    onClearPreferences();
                  }}
                  className="px-2.5 py-1 rounded-lg bg-[var(--accent)] text-[var(--on-accent)] font-semibold cursor-pointer"
                >
                  确认清除
                </button>
              </div>
            </div>
          )}
        </div>

        {reduced.length > 0 ? (
          <div className="space-y-1.5 pt-1 border-t border-[var(--stroke)]">
            <div className="text-[var(--text-dim)]">已减少推荐（主动搜索与固定入口仍可访问）</div>
            <div className="flex flex-wrap gap-1.5">
              {reduced.map((term) => (
                <span
                  key={term.id}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[var(--card)] border border-[var(--stroke)] px-2.5 py-1 text-[var(--text-primary)]"
                >
                  <span>{term.name}</span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onRestoreReduced(term.id)}
                    className="text-[var(--ink)] hover:underline cursor-pointer"
                  >
                    恢复
                  </button>
                </span>
              ))}
            </div>
          </div>
        ) : null}

        {edited.length > 0 ? (
          <div className="space-y-1.5 pt-1 border-t border-[var(--stroke)]">
            <div className="text-[var(--text-dim)]">已按个人正反例修正的标签</div>
            <div className="space-y-1.5">
              {edited.map((termId) => (
                <div
                  key={termId}
                  className="flex items-center justify-between gap-2 rounded-xl bg-[var(--card)] border border-[var(--stroke)] px-2.5 py-1.5"
                >
                  <span className="text-[var(--text-primary)] font-medium">
                    {resolveTermName(termMap, termId)}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onUndoTerm(termId)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[var(--bg-raised)] text-[var(--text-dim)] hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      <Undo2 className="w-3 h-3" /> 撤销上次
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onResetTerm(termId)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[var(--bg-raised)] text-[var(--ink)] hover:bg-[var(--soft)] cursor-pointer"
                    >
                      <RotateCcw className="w-3 h-3" /> 恢复默认
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
};
