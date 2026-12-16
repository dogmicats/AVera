import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, ClipboardCopy, RefreshCw, Search, X } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { useApp } from '@/state/appStore';
import { copyToClipboard } from '@/utils/clipboard';
import { GlassCapsule } from '@/components/ui/GlassKit';

export type AccessLevel = 'read' | 'curate' | 'admin' | 'owner' | 'blocked';

export interface AccessGroup {
  id: string;
  title: string;
  examples: string[];
  level: AccessLevel;
  tools: string[];
  hint: string;
}

export interface AccessCatalog {
  version: string;
  groups: AccessGroup[];
}

type FilterKey = 'all' | AccessLevel;
type BucketKey = 'available' | 'owner' | 'blocked';

const LEVEL_LABELS: Record<AccessLevel, string> = {
  read: '只读',
  curate: '个人整理',
  admin: '管理服务',
  owner: '本人确认',
  blocked: '不提供',
};

const FILTER_OPTIONS: ReadonlyArray<{ key: FilterKey; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'read', label: '只读' },
  { key: 'curate', label: '个人整理' },
  { key: 'admin', label: '管理服务' },
  { key: 'owner', label: '本人确认' },
  { key: 'blocked', label: '不提供' },
];

const BUCKETS: ReadonlyArray<{
  key: BucketKey;
  title: string;
  subtitle: string;
}> = [
  {
    key: 'available',
    title: '可用',
    subtitle: '按你授予的令牌范围开放（只读 / 个人整理 / 管理服务）',
  },
  {
    key: 'owner',
    title: '需本人确认',
    subtitle: '这类操作由本人回到主站处理，或需要单独接入。',
  },
  {
    key: 'blocked',
    title: '绝不授权',
    subtitle: '授权不包含这些操作。可信插件的运行风险见高级设置。',
  },
];

const DEFAULT_BOUNDARIES: ReadonlyArray<{
  key: BucketKey;
  title: string;
  badge: string;
  summary: string;
}> = [
  {
    key: 'available',
    title: '可用',
    badge: '只读 / 个人整理 / 管理服务',
    summary: '查影片与演员、整理片单与订阅，或按管理授权维护服务状态。',
  },
  {
    key: 'owner',
    title: '需本人确认',
    badge: '本人确认',
    summary: '扫码、选目录和确认下载须本人回到主站操作。',
  },
  {
    key: 'blocked',
    title: '绝不授权',
    badge: '不提供',
    summary: '账号密码、登录凭据与绕开隐私及媒体访问权限的操作始终拒绝。',
  },
];

const MAX_DEFAULT_EXAMPLES = 3;

function bucketOf(level: AccessLevel): BucketKey {
  if (level === 'owner') return 'owner';
  if (level === 'blocked') return 'blocked';
  return 'available';
}

function badgeClass(level: AccessLevel): string {
  if (level === 'owner') {
    return 'border-[var(--accent)] bg-[var(--soft)] text-[var(--ink)] font-medium';
  }
  if (level === 'blocked') {
    return 'border-dashed border-[var(--stroke-hi)] bg-[var(--bg-raised)] text-[var(--text-dim)]';
  }
  return 'border-[var(--stroke-hi)] bg-[var(--soft)] text-[var(--ink)]';
}

function buildIssueOutline(version?: string): string {
  const catalogVersion = typeof version === 'string' && version.trim() ? version.trim() : '未获取';
  return [
    '【AVera 外部 AI 能力反馈】',
    `能力目录版本：${catalogVersion}`,
    '涉及范围：（只读 / 个人整理 / 管理服务 / 本人确认 / 不提供）',
    '使用场景：（请用通用描述，勿包含片名、来源名、地址或令牌）',
    '当前现象：',
    '复现步骤：1. ... 2. ...',
    '只需要读取哪些内容',
    '若涉及修改，如何撤销',
    '如何判断问题已解决',
    '分享前请删除服务器地址、令牌、账号、作品名和私人记录。',
  ].join('\n');
}

export function AccessGuide() {
  const { pushToast } = useApp();
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<FilterKey>('all');
  const [query, setQuery] = useState('');
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [copied, setCopied] = useState(false);
  const [manualOutline, setManualOutline] = useState(false);

  const catalog = useQuery({
    queryKey: ['v1-mcp-capabilities'],
    queryFn: () => transport.request<AccessCatalog>('/api/v1/mcp/capabilities'),
    enabled: open,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 5 * 60 * 1000,
  });

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 2500);
    return () => window.clearTimeout(timer);
  }, [copied]);

  const tokens = useMemo(
    () =>
      query
        .trim()
        .toLowerCase()
        .split(/\s+/)
        .filter(Boolean),
    [query],
  );

  const safeGroups = useMemo<AccessGroup[]>(() => {
    if (!Array.isArray(catalog.data?.groups)) return [];
    return catalog.data.groups.map((group) => ({
      id: typeof group.id === 'string' ? group.id : '',
      title: typeof group.title === 'string' ? group.title : '',
      examples: Array.isArray(group.examples) ? group.examples.filter((item): item is string => typeof item === 'string') : [],
      level: Object.prototype.hasOwnProperty.call(LEVEL_LABELS, group.level) ? group.level : 'blocked',
      tools: Array.isArray(group.tools) ? group.tools.filter((item): item is string => typeof item === 'string') : [],
      hint: typeof group.hint === 'string' ? group.hint : '',
    }));
  }, [catalog.data]);

  const matchedByBucket = useMemo(() => {
    const result: Record<BucketKey, Array<{ group: AccessGroup; matchedTools: string[] }>> = {
      available: [],
      owner: [],
      blocked: [],
    };
    for (const group of safeGroups) {
      if (filter !== 'all' && group.level !== filter) continue;
      const bucketKey = bucketOf(group.level);
      const bucketMeta = BUCKETS.find((item) => item.key === bucketKey);
      const levelLabel = LEVEL_LABELS[group.level];
      const searchable = [
        group.title,
        group.hint,
        levelLabel,
        bucketMeta?.title ?? '',
        ...group.examples,
        ...group.tools,
      ]
        .join(' ')
        .toLowerCase();

      if (tokens.length > 0 && !tokens.every((token) => searchable.includes(token))) {
        continue;
      }

      const matchedTools =
        tokens.length > 0
          ? group.tools.filter((tool) => {
              const lowered = tool.toLowerCase();
              return tokens.some((token) => lowered.includes(token));
            })
          : [];

      result[bucketKey].push({ group, matchedTools });
    }
    return result;
  }, [safeGroups, filter, tokens]);

  const totalMatches =
    matchedByBucket.available.length + matchedByBucket.owner.length + matchedByBucket.blocked.length;

  const outline = useMemo(() => buildIssueOutline(catalog.data?.version), [catalog.data?.version]);

  const handleCopyOutline = async () => {
    if (await copyToClipboard(outline)) {
      setCopied(true);
      setManualOutline(false);
      pushToast('已复制脱敏 Issue 提纲', 'accent');
    } else {
      setManualOutline(true);
      pushToast('浏览器未允许复制，请在下方手动复制提纲。', 'info');
    }
  };

  return (
    <div className="glass-card p-4 sm:p-5 space-y-3 min-w-0">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          <h3 className="font-semibold">能让 AI 做什么</h3>
          <p className="text-xs leading-relaxed text-[var(--text-dim)]">
            查一个场景，看看需要哪种授权、哪些步骤要自己操作。
          </p>
        </div>
        <button
          type="button"
          aria-expanded={open}
          aria-controls="mcp-access-guide-panel"
          onClick={() => setOpen((prev) => !prev)}
          className="inline-flex items-center gap-1.5 rounded-full border border-[var(--stroke-hi)] bg-[var(--bg-raised)] px-3 py-1.5 text-xs text-[var(--ink)] cursor-pointer whitespace-nowrap shrink-0"
        >
          <span>{open ? '收起说明' : '展开查看场景'}</span>
          <ChevronDown className={open ? 'size-4 rotate-180 transition-transform' : 'size-4 transition-transform'} />
        </button>
      </div>

      {(!open || !catalog.data) && (
        <div className="grid gap-2 sm:grid-cols-3">
          {DEFAULT_BOUNDARIES.map((item) => (
            <div
              key={item.key}
              className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 space-y-1 min-w-0 break-words"
            >
              <div className="flex flex-wrap items-center justify-between gap-1.5">
                <strong className="text-xs">{item.title}</strong>
                <span className="text-xs text-[var(--text-dim)]">{item.badge}</span>
              </div>
              <p className="text-xs leading-relaxed text-[var(--text-dim)]">{item.summary}</p>
            </div>
          ))}
        </div>
      )}

      {open && (
        <div id="mcp-access-guide-panel" className="space-y-4 pt-3 border-t border-[var(--stroke)] min-w-0">
          {!catalog.data && !catalog.isError && (
            <p className="text-xs text-[var(--text-dim)]">正在读取能力说明…</p>
          )}

          {catalog.isError && !catalog.data && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--stroke-hi)] bg-[var(--bg-raised)] p-3">
              <p className="text-xs leading-relaxed text-[var(--text-dim)] min-w-0 flex-1 break-words">
                暂时没能读取完整能力目录，不影响令牌创建与其余管理功能。
              </p>
              <GlassCapsule size="sm" onClick={() => void catalog.refetch()}>
                <RefreshCw className="size-4" />
                {catalog.isFetching ? '正在重试…' : '重试'}
              </GlassCapsule>
            </div>
          )}

          {catalog.data && (
            <div className="space-y-4 min-w-0">
              <div className="space-y-2.5">
                <div className="relative min-w-0">
                  <Search className="size-4 text-[var(--text-dim)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                  <input
                    type="text"
                    inputMode="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="按场景汉字或工具标识查找，例如 片单、只读、search"
                    aria-label="查找 AI 可执行的场景或工具标识"
                    className="rounded-xl w-full min-w-0 bg-[var(--bg-raised)] border border-[var(--stroke-hi)] pl-9 pr-9 py-2 text-sm"
                  />
                  {query && (
                    <button
                      type="button"
                      onClick={() => setQuery('')}
                      aria-label="清空搜索"
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 text-[var(--text-dim)] cursor-pointer"
                    >
                      <X className="size-4" />
                    </button>
                  )}
                </div>

                <div className="flex flex-wrap gap-2" role="group" aria-label="按权限筛选">
                  {FILTER_OPTIONS.map((option) => {
                    const active = filter === option.key;
                    return (
                      <button
                        key={option.key}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setFilter(option.key)}
                        className={`rounded-full border px-3 py-1 text-xs cursor-pointer whitespace-nowrap ${
                          active
                            ? 'border-[var(--accent)] bg-[var(--soft)] text-[var(--ink)] font-medium'
                            : 'border-[var(--stroke)] bg-[var(--bg-raised)] text-[var(--text-dim)]'
                        }`}
                      >
                        {option.label}
                      </button>
                    );
                  })}
                </div>
              </div>

              {totalMatches === 0 ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)] p-3 text-xs text-[var(--text-dim)]">
                  <span>没有找到匹配的场景，可以换个关键词或切换筛选。</span>
                  {(filter !== 'all' || query) && (
                    <button
                      type="button"
                      onClick={() => {
                        setFilter('all');
                        setQuery('');
                      }}
                      className="text-[var(--ink)] underline cursor-pointer whitespace-nowrap"
                    >
                      恢复全部
                    </button>
                  )}
                </div>
              ) : (
                <div className="space-y-4">
                  {BUCKETS.map((bucket) => {
                    const entries = matchedByBucket[bucket.key];
                    if (entries.length === 0) return null;
                    return (
                      <div key={bucket.key} className="space-y-2 min-w-0">
                        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                          <h4 className="font-semibold text-sm">{bucket.title}</h4>
                          <span className="text-xs text-[var(--text-dim)]">{bucket.subtitle}</span>
                        </div>
                        <div className="grid gap-2.5 sm:grid-cols-2">
                          {entries.map(({ group, matchedTools }, index) => {
                            const key = group.id || `${bucket.key}-${index}`;
                            const showAllExamples = Boolean(expandedGroups[key]) || tokens.length > 0;
                            const visibleExamples = showAllExamples
                              ? group.examples
                              : group.examples.slice(0, MAX_DEFAULT_EXAMPLES);
                            const hiddenCount = group.examples.length - visibleExamples.length;

                            return (
                              <div
                                key={key}
                                className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)] p-3 space-y-2 min-w-0 break-words"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <strong className="min-w-0 break-words">{group.title}</strong>
                                  <span
                                    className={`rounded-full border px-2.5 py-0.5 text-xs whitespace-nowrap shrink-0 ${badgeClass(group.level)}`}
                                  >
                                    {LEVEL_LABELS[group.level]}
                                  </span>
                                </div>

                                {group.hint && (
                                  <p className="text-xs leading-relaxed text-[var(--text-dim)] break-words">
                                    {group.hint}
                                  </p>
                                )}

                                {visibleExamples.length > 0 && (
                                  <ul className="space-y-1 text-xs leading-relaxed">
                                    {visibleExamples.map((example, exIndex) => (
                                      <li key={`${key}-ex-${exIndex}`} className="break-words">
                                        · {example}
                                      </li>
                                    ))}
                                  </ul>
                                )}

                                {group.examples.length > MAX_DEFAULT_EXAMPLES && tokens.length === 0 && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setExpandedGroups((prev) => ({ ...prev, [key]: !prev[key] }))
                                    }
                                    className="text-xs text-[var(--ink)] cursor-pointer"
                                  >
                                    {hiddenCount > 0 ? `展开其余 ${hiddenCount} 个场景` : '收起场景'}
                                  </button>
                                )}

                                {matchedTools.length > 0 && (
                                  <p className="text-xs text-[var(--text-dim)] break-all">
                                    匹配标识：{matchedTools.join('、')}
                                  </p>
                                )}

                                {group.tools.length > 0 && (
                                  <details className="text-xs text-[var(--text-dim)]">
                                    <summary className="cursor-pointer">
                                      查看能力标识（{group.tools.length}）
                                    </summary>
                                    <div className="flex flex-wrap gap-1.5 mt-2">
                                      {group.tools.map((tool) => (
                                        <code
                                          key={tool}
                                          className="rounded bg-[var(--soft)] px-1.5 py-0.5 break-all"
                                        >
                                          {tool}
                                        </code>
                                      ))}
                                    </div>
                                  </details>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          <div className="rounded-xl border border-[var(--stroke-hi)] bg-[var(--soft)] p-3 space-y-1 text-xs leading-relaxed">
            <p className="font-semibold">插件试跑与安全边界</p>
            <p className="text-[var(--text-dim)] break-words">
              试跑只模拟部分接口。插件代码会在 AVera 服务进程中运行，可能读取服务能访问的数据或导致服务中断。只允许你信任的来源编写和试跑插件。
            </p>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--stroke)]">
            <span className="text-xs text-[var(--text-dim)] min-w-0 break-words">
              {typeof catalog.data?.version === 'string' && catalog.data.version.trim()
                ? `目录版本：${catalog.data.version.trim()} · `
                : ''}
              脱敏提纲仅含固定模板与版本号，不含搜索词、地址、凭据或私库内容。
            </span>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              {catalog.isError && catalog.data && (
                <GlassCapsule size="sm" onClick={() => void catalog.refetch()}>
                  <RefreshCw className="size-4" />
                  {catalog.isFetching ? '正在重试…' : '重试'}
                </GlassCapsule>
              )}
              <GlassCapsule size="sm" onClick={() => void handleCopyOutline()}>
                <ClipboardCopy className="size-4" />
                {copied ? '已复制提纲' : '复制脱敏 Issue 提纲'}
              </GlassCapsule>
            </div>
          </div>

          {manualOutline && (
            <div className="space-y-2">
              <pre className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-raised)] p-3 text-xs leading-relaxed whitespace-pre-wrap break-words select-all">
                {outline}
              </pre>
              <GlassCapsule size="sm" onClick={() => setManualOutline(false)}>
                收起提纲
              </GlassCapsule>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
