import React, { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  CheckCircle2,
  ClipboardCopy,
  Cpu,
  Download,
  HardDrive,
  KeyRound,
  PauseCircle,
  PlayCircle,
  Plus,
  Puzzle,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react';
import {
  activateLlmProfile,
  createScopedToken,
  deleteLlmProfile,
  executeBackupRollback,
  exportV1Backup,
  fetchAuthSessions,
  fetchBackupList,
  fetchBackupRollbackInfo,
  fetchLlmProfiles,
  fetchMcpInfo,
  fetchPlugins,
  fetchTranslatePlan,
  fetchUpdateManifest,
  fetchV1LlmConfig,
  fetchV1LlmUsage,
  importV1Backup,
  reloadPlugins,
  resetV1LlmBreaker,
  revokeAuthSession,
  runPluginAction,
  runTranslateBackfill,
  saveV1LlmConfig,
  testV1LlmConfig,
  toggleV1LlmPause,
  triggerHotBackup,
  updatePluginConfig,
  upsertLlmProfile,
  type PluginDescriptor,
} from '@/api/averaV1';
import { cleanStorageBlock, fetchStorageReport } from '@/api/client';
import { useApp } from '@/state/appStore';
import { detectLlmPresetId, mergeLlmPresets } from '@/design/llmPresets';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

/* =========================================================================
 * 插件市场（按 config_schema 自动渲染设置表单）+ 原生 MCP + 设备会话与作用域令牌
 * ========================================================================= */
export const PluginsAndMcpPanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: pluginsRes, refetch: refetchPlugins } = useQuery({ queryKey: ['v1-plugins'], queryFn: fetchPlugins });
  const { data: mcpInfo } = useQuery({ queryKey: ['v1-mcp-info'], queryFn: fetchMcpInfo });
  const { data: sessions = [], refetch: refetchSessions } = useQuery({ queryKey: ['v1-sessions'], queryFn: fetchAuthSessions });

  const [drafts, setDrafts] = useState<Record<string, Record<string, unknown>>>({});
  const [expandedPluginId, setExpandedPluginId] = useState('');
  const [tokName, setTokName] = useState('Tampermonkey 伴侣');
  const [tokScope, setTokScope] = useState<'userscript' | 'mcp:read' | 'mcp:curate' | 'mcp:admin'>('userscript');
  const [mintedToken, setMintedToken] = useState('');

  const plugins = Array.isArray(pluginsRes?.items) ? pluginsRes.items : [];

  const getDraft = (p: PluginDescriptor) => drafts[p.id] ?? p.config ?? {};
  const patchDraft = (pid: string, key: string, val: unknown, base: Record<string, unknown>) => {
    setDrafts((prev) => ({
      ...prev,
      [pid]: { ...(prev[pid] ?? base), [key]: val },
    }));
  };

  return (
    <div className="space-y-6">
      {/* 六槽位插件市场（Schema 驱动自动表单） */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="六槽位插件生态（Schema 自动渲染表单）"
          badge={`${plugins.length} 款已加载`}
          subtitle="放入外部 /plugins 目录热重载即生效，客户端按 config_schema 自动长出配置项与动作按钮"
          action={
            <GlassCapsule
              size="sm"
              onClick={async () => {
                await reloadPlugins();
                pushToast('已热重载全部插件', 'accent');
                await refetchPlugins();
              }}
            >
              <RefreshCw className="w-3.5 h-3.5" /> 热重载插件
            </GlassCapsule>
          }
        />

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {plugins.map((p) => {
            const props = p.config_schema?.properties ?? {};
            const cfg = getDraft(p);
            return (
              <div key={p.id} className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <Puzzle className="w-4 h-4 text-[var(--ink)]" />
                      <span className="text-sm font-bold text-white">{p.name}</span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] bg-[var(--soft)] text-[var(--ink)]">
                        {p.slot}
                      </span>
                      <span className="text-[10px] text-[var(--text-faint)]">v{p.version}</span>
                    </div>
                    {p.description ? <p className="text-xs text-[var(--text-dim)] mt-1">{p.description}</p> : null}
                    {p.error ? <p className="text-xs text-[var(--danger)] mt-1">故障隔离：{p.error}</p> : null}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {Object.keys(props).length > 0 ? (
                      <GlassCapsule
                        size="sm"
                        active={expandedPluginId === p.id}
                        onClick={() => setExpandedPluginId((cur) => (cur === p.id ? '' : p.id))}
                      >
                        {expandedPluginId === p.id ? '收起配置' : '配置'}
                      </GlassCapsule>
                    ) : null}
                    <GlassCapsule
                      size="sm"
                      active={p.enabled}
                      onClick={async () => {
                        await updatePluginConfig(p.id, { enabled: !p.enabled, config: cfg });
                        pushToast(`${p.name} 已${p.enabled ? '禁用' : '启用'}`, 'accent');
                        await refetchPlugins();
                      }}
                    >
                      {p.enabled ? '已启用' : '已禁用'}
                    </GlassCapsule>
                  </div>
                </div>

                {/* Schema 自动渲染表单（渐进披露：点「配置」才展开，平时零表单噪音） */}
                {Object.keys(props).length > 0 && expandedPluginId === p.id ? (
                  <div className="space-y-2 pt-2 border-t border-[var(--stroke)] text-xs">
                    {Object.entries(props).map(([k, spec]) => {
                      const val = cfg[k] ?? spec.default ?? '';
                      if (spec.type === 'boolean') {
                        return (
                          <label key={k} className="flex items-center justify-between gap-2 cursor-pointer">
                            <span className="text-[var(--text-dim)]">{spec.title || k}</span>
                            <input
                              type="checkbox"
                              checked={Boolean(val)}
                              onChange={(e) => patchDraft(p.id, k, e.target.checked, p.config ?? {})}
                              className="accent-[var(--accent)]"
                            />
                          </label>
                        );
                      }
                      if (spec.enum && spec.enum.length > 0) {
                        return (
                          <div key={k} className="flex items-center justify-between gap-2">
                            <span className="text-[var(--text-dim)]">{spec.title || k}</span>
                            <select
                              value={String(val)}
                              onChange={(e) => patchDraft(p.id, k, e.target.value, p.config ?? {})}
                              className="px-2.5 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                            >
                              {spec.enum.map((opt) => (
                                <option key={opt} value={opt} className="bg-[#161215]">{opt}</option>
                              ))}
                            </select>
                          </div>
                        );
                      }
                      return (
                        <div key={k}>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">{spec.title || k}</label>
                          <input
                            type={spec.format === 'password' ? 'password' : spec.type === 'integer' || spec.type === 'number' ? 'number' : 'text'}
                            value={String(val)}
                            onChange={(e) =>
                              patchDraft(
                                p.id,
                                k,
                                spec.type === 'integer' || spec.type === 'number' ? Number(e.target.value) : e.target.value,
                                p.config ?? {},
                              )
                            }
                            placeholder={spec.description || ''}
                            className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                          />
                        </div>
                      );
                    })}
                    <div className="flex justify-end pt-1">
                      <PrimaryCta
                        size="sm"
                        onClick={async () => {
                          await updatePluginConfig(p.id, { enabled: p.enabled, config: cfg });
                          pushToast(`插件「${p.name}」配置已保存`, 'accent');
                          await refetchPlugins();
                        }}
                      >
                        保存插件配置
                      </PrimaryCta>
                    </div>
                  </div>
                ) : null}

                {/* 插件动作按钮 */}
                {p.actions && p.actions.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5 pt-2 border-t border-[var(--stroke)]">
                    {p.actions.map((a) => (
                      <GlassCapsule
                        key={a.id}
                        size="sm"
                        onClick={async () => {
                          try {
                            const r = await runPluginAction(p.id, a.id, {});
                            pushToast(`${a.label}：${String(r.message || r.summary || '完成')}`, 'accent');
                          } catch (e) {
                            pushToast(e instanceof Error ? e.message : '动作执行失败', 'danger');
                          }
                        }}
                      >
                        {a.label}
                      </GlassCapsule>
                    ))}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>

      {/* 原生 MCP & 作用域令牌签发 + 在线设备会话管理 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card p-6 space-y-4">
          <SectionHeader
            title="原生 MCP 接入与最小权限令牌"
            badge={`${String(mcpInfo?.tools_count ?? 13)} 工具`}
            subtitle="油猴伴侣与外部 AI 客户端均使用最小权限作用域令牌（只显示一次）"
          />
          <div className="p-3 rounded-xl bg-black/40 text-xs text-[var(--text-dim)] space-y-1">
            <div>Streamable HTTP 端点：<code className="text-[var(--ink)]">{String(mcpInfo?.endpoint || './mcp')}</code></div>
            <div>高危写操作门禁：强制 Dry-Run 预览确认后方可执行</div>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
            <input
              value={tokName}
              onChange={(e) => setTokName(e.target.value)}
              placeholder="令牌备注名"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <select
              value={tokScope}
              onChange={(e) => setTokScope(e.target.value as typeof tokScope)}
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            >
              <option value="userscript" className="bg-[#161215]">userscript（油猴伴侣）</option>
              <option value="mcp:read" className="bg-[#161215]">mcp:read（只读检索）</option>
              <option value="mcp:curate" className="bg-[#161215]">mcp:curate（策展订阅）</option>
              <option value="mcp:admin" className="bg-[#161215]">mcp:admin（全权管理）</option>
            </select>
            <PrimaryCta
              size="sm"
              onClick={async () => {
                const res = await createScopedToken(tokName.trim() || 'AVera Token', tokScope);
                setMintedToken(res.token);
                pushToast(`已签发 ${tokScope} 令牌，请立即复制保存`, 'accent');
              }}
            >
              <KeyRound className="w-3.5 h-3.5" /> 签发令牌
            </PrimaryCta>
          </div>
          {mintedToken ? (
            <div className="p-3 rounded-xl bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.45)] flex items-center justify-between gap-2 text-xs">
              <code className="text-[var(--ink)] break-all">{mintedToken}</code>
              <GlassCapsule
                size="sm"
                onClick={() => {
                  void navigator.clipboard?.writeText(mintedToken);
                  pushToast('令牌已复制（页面刷新后不再回显明文）', 'accent');
                }}
              >
                <ClipboardCopy className="w-3.5 h-3.5" /> 复制
              </GlassCapsule>
            </div>
          ) : null}
        </div>

        <div className="glass-card p-6 space-y-4">
          <SectionHeader
            title="在线设备会话管理"
            badge={`${sessions.length} 台`}
            subtitle="支持管理员随时一键吊销任意已登录设备会话"
            action={
              <GlassCapsule size="sm" onClick={() => void refetchSessions()}>
                <RefreshCw className="w-3.5 h-3.5" />
              </GlassCapsule>
            }
          />
          <div className="space-y-2 max-h-64 overflow-y-auto">
            {sessions.map((s) => {
              const refKey = s.session_ref || s.session_id || '';
              return (
                <div key={refKey} className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2 text-xs">
                  <div className="min-w-0">
                    <div className="font-semibold text-white truncate">
                      {s.device_name} <span className="text-[10px] text-[var(--ink)]">({s.device_type})</span>
                    </div>
                    <div className="text-[11px] text-[var(--text-faint)]">
                      {s.display_name || s.username} · IP {s.ip} · {s.created_at?.slice(0, 16)}
                    </div>
                  </div>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      if (!refKey) return;
                      await revokeAuthSession(refKey);
                      pushToast(`已吊销设备会话：${s.device_name}`, 'accent');
                      await refetchSessions();
                    }}
                  >
                    <Trash2 className="w-3 h-3" /> 吊销
                  </GlassCapsule>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};

/* =========================================================================
 * 分池 LLM 预算与账本 + 多 Profile + 批量补译
 * ========================================================================= */
export const LlmDualPoolPanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: cfgResp, refetch: refetchCfg } = useQuery({ queryKey: ['v1-llm-cfg'], queryFn: fetchV1LlmConfig });
  const { data: usage, refetch: refetchUsage } = useQuery({ queryKey: ['v1-llm-usage'], queryFn: fetchV1LlmUsage });
  const { data: profiles = [], refetch: refetchProfiles } = useQuery({ queryKey: ['v1-llm-profiles'], queryFn: fetchLlmProfiles });
  const { data: transPlan, refetch: refetchTrans } = useQuery({ queryKey: ['v1-trans-plan'], queryFn: fetchTranslatePlan });

  const cfg = cfgResp?.config;
  const presets = useMemo(() => mergeLlmPresets(cfgResp?.presets), [cfgResp?.presets]);

  const [presetId, setPresetId] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [lightLimit, setLightLimit] = useState('150000');
  const [backfillLimit, setBackfillLimit] = useState('300000');
  const [backfillItems, setBackfillItems] = useState('30');
  const [profName, setProfName] = useState('');
  const [testMsg, setTestMsg] = useState('');

  useEffect(() => {
    if (cfg) {
      const nextUrl = String(cfg.base_url || '');
      setBaseUrl(nextUrl);
      setModel(String(cfg.model || ''));
      setPresetId(detectLlmPresetId(nextUrl, presets));
      setLightLimit(String(cfg.daily_light_token_limit ?? 150000));
      setBackfillLimit(String(cfg.daily_backfill_token_limit ?? 300000));
      setBackfillItems(String(cfg.daily_backfill_item_limit ?? 30));
    }
  }, [cfg, presets]);

  const activePreset = useMemo(() => presets.find((p) => p.id === presetId) || null, [presets, presetId]);
  const lightPool = (usage?.today_light_pool || {}) as Record<string, number>;
  const backPool = (usage?.today_backfill_pool || {}) as Record<string, number>;
  const paused = Boolean(usage?.paused);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3.5">
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">今日轻交互池（搜索/即时）</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{(lightPool.tokens ?? 0).toLocaleString()} tok</div>
          <div className="text-[11px] text-[var(--ink)]">费用 ¥{(lightPool.cost ?? 0).toFixed(4)}</div>
        </div>
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">今日后台回填池（拆解/补译）</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{(backPool.tokens ?? 0).toLocaleString()} tok</div>
          <div className="text-[11px] text-[var(--ink)]">影片 {backPool.films ?? 0} 部 · ¥{(backPool.cost ?? 0).toFixed(4)}</div>
        </div>
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">待补译影片候选</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{String(transPlan?.total ?? 0)} 部</div>
          <div className="text-[11px] text-[var(--text-dim)]">已复刻旧翻译缓存零重复扣费</div>
        </div>
        <div className="glass-card p-4 flex flex-col justify-between">
          <div className="text-xs text-[var(--text-dim)]">7 道保险丝与熔断状态</div>
          <div className="flex flex-wrap gap-1.5 mt-2">
            <GlassCapsule
              size="sm"
              active={paused}
              onClick={async () => {
                await toggleV1LlmPause(!paused);
                pushToast(paused ? '已恢复 LLM 调用' : '已全局暂停 LLM', 'accent');
                await refetchUsage();
              }}
            >
              {paused ? <PlayCircle className="w-3.5 h-3.5" /> : <PauseCircle className="w-3.5 h-3.5" />}
              {paused ? '恢复' : '暂停'}
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                await resetV1LlmBreaker();
                pushToast('已复位 LLM 熔断器', 'accent');
                await refetchUsage();
              }}
            >
              复位熔断
            </GlassCapsule>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card p-6 space-y-4 text-xs">
          <SectionHeader title="LLM 端点与双池日预算" subtitle="选择服务商即可自动填入默认地址与模型；API Key 只写不回显" />
          <div>
            <label className="block text-[var(--text-dim)] mb-1">AI 服务商预设</label>
            <select
              value={presetId}
              onChange={(e) => {
                const nextId = e.target.value;
                setPresetId(nextId);
                const chosen = presets.find((p) => p.id === nextId);
                if (chosen && chosen.id !== 'custom') {
                  setBaseUrl(chosen.baseUrl);
                  setModel(chosen.defaultModel || chosen.models[0] || '');
                }
              }}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke-hi)] text-white cursor-pointer"
            >
              <option value="" className="bg-[#161215] text-white/70">选择常用服务商自动填入默认项…</option>
              {presets.map((p) => (
                <option key={p.id} value={p.id} className="bg-[#161215] text-white">{p.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">OpenAI 兼容 Base URL</label>
            <input
              value={baseUrl}
              onChange={(e) => {
                setBaseUrl(e.target.value);
                setPresetId(detectLlmPresetId(e.target.value, presets));
              }}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[var(--text-dim)] mb-1">模型名称</label>
              <input value={model} onChange={(e) => setModel(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">API Key（{cfg?.has_api_key ? `已存 ${cfg.api_key_masked || ''}` : '留空保持已存密钥'}）</label>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={activePreset?.keyPlaceholder || 'sk-...'}
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="block text-[var(--text-dim)] mb-1">轻交互日限 Token</label>
              <input type="number" value={lightLimit} onChange={(e) => setLightLimit(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">回填日限 Token</label>
              <input type="number" value={backfillLimit} onChange={(e) => setBackfillLimit(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">日限去重片数</label>
              <input type="number" value={backfillItems} onChange={(e) => setBackfillItems(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <PrimaryCta
              size="sm"
              onClick={async () => {
                await saveV1LlmConfig({
                  base_url: baseUrl.trim(),
                  model: model.trim(),
                  ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                  daily_light_token_limit: Number(lightLimit) || 150000,
                  daily_backfill_token_limit: Number(backfillLimit) || 300000,
                  daily_backfill_item_limit: Number(backfillItems) || 30,
                });
                setApiKey('');
                pushToast('LLM 分池配置已保存', 'accent');
                await refetchCfg();
              }}
            >
              <Cpu className="w-3.5 h-3.5" /> 保存配置
            </PrimaryCta>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                setTestMsg('连通测试中…');
                try {
                  const r = await testV1LlmConfig({ base_url: baseUrl.trim(), model: model.trim(), ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}) });
                  setTestMsg(r.ok ? `连通成功 (${String(r.latency_ms ?? 0)}ms)` : `失败：${String(r.error || '检查 Key')}`);
                } catch (e) {
                  setTestMsg(e instanceof Error ? e.message : '测试失败');
                }
              }}
            >
              连通测试
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                const r = await runTranslateBackfill(10, true);
                pushToast(`已提交批量补译：${JSON.stringify(r).slice(0, 80)}`, 'accent');
                await refetchTrans();
              }}
            >
              <Sparkles className="w-3.5 h-3.5" /> 补译 10 部
            </GlassCapsule>
          </div>
          {testMsg ? <div className="text-[var(--ink)]">{testMsg}</div> : null}
        </div>

        {/* 多 Profile 切换与管理 */}
        <div className="glass-card p-6 space-y-4 text-xs">
          <SectionHeader title="多 LLM Profile 方案" subtitle="随时在 DeepSeek / OpenAI / 本地 Ollama 方案间一键切换" />
          <div className="flex gap-2">
            <input value={profName} onChange={(e) => setProfName(e.target.value)} placeholder="将当前配置另存为 Profile 名…" className="flex-1 px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            <GlassCapsule
              size="sm"
              onClick={async () => {
                if (!profName.trim()) return;
                await upsertLlmProfile({
                  name: profName.trim(),
                  base_url: baseUrl.trim(),
                  model: model.trim(),
                  ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                });
                setProfName('');
                pushToast('已保存 LLM Profile', 'accent');
                await refetchProfiles();
              }}
            >
              <Plus className="w-3.5 h-3.5" /> 保存方案
            </GlassCapsule>
          </div>
          <div className="space-y-2 max-h-56 overflow-y-auto">
            {profiles.map((p, i) => {
              const name = String(p.name || `profile-${i}`);
              return (
                <div key={name} className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="font-semibold text-white">{name}</div>
                    <div className="text-[11px] text-[var(--text-faint)] truncate">{String(p.model || '')} · {String(p.base_url || '')}</div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        await activateLlmProfile(name);
                        pushToast(`已切换至方案「${name}」`, 'accent');
                        await refetchCfg();
                      }}
                    >
                      启用
                    </GlassCapsule>
                    <button
                      type="button"
                      onClick={async () => {
                        await deleteLlmProfile(name);
                        await refetchProfiles();
                      }}
                      className="p-1 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};

/* =========================================================================
 * 冷热存储治理 + SQLite 在线热备 + 11 类用户资产导出/导入与非破坏回滚
 * ========================================================================= */
export const BackupAndStoragePanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: storage, refetch: refetchStorage } = useQuery({ queryKey: ['v1-storage'], queryFn: fetchStorageReport });
  const { data: backups = [], refetch: refetchBackups } = useQuery({ queryKey: ['v1-backups'], queryFn: fetchBackupList });
  const { data: rbInfo, refetch: refetchRb } = useQuery({ queryKey: ['v1-rb-info'], queryFn: fetchBackupRollbackInfo });
  const { data: manifest } = useQuery({ queryKey: ['v1-update-manifest'], queryFn: fetchUpdateManifest });

  return (
    <div className="space-y-6">
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="冷热存储与派生缓存治理"
          subtitle={`总占用 ${storage?.total_mb?.toFixed(1) ?? 0} MB · 缩略图/雪碧图/截帧均带版本戳与容量清理上限`}
        />
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {(storage?.blocks || []).map((b) => (
            <div key={b.key} className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-col justify-between gap-3">
              <div>
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-white">{b.label}</span>
                  <span className="text-xs font-bold text-[var(--ink)] tabular-nums">{(b.used_mb || 0).toFixed(1)} MB</span>
                </div>
                {b.desc ? <p className="text-[11px] text-[var(--text-dim)] mt-1">{b.desc}</p> : null}
              </div>
              {b.cleanable ? (
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const r = await cleanStorageBlock(b.key, 0);
                    pushToast(`已清理「${b.label}」，释放 ${(r.freed_mb ?? 0).toFixed(1)} MB`, 'accent');
                    await refetchStorage();
                  }}
                >
                  <Trash2 className="w-3.5 h-3.5" /> 清理缓存
                </GlassCapsule>
              ) : null}
            </div>
          ))}
        </div>
      </div>

      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="在线热备、11 类资产导出与非破坏回滚"
          badge={`${backups.length} 份快照`}
          subtitle="覆盖收藏/进度/评分/影评/亮点/截帧/片单/AI章节/智能片单/雷达/手改锁定全部 11 类用户资产"
        />
        <div className="flex flex-wrap items-center gap-2.5">
          <PrimaryCta
            size="sm"
            onClick={async () => {
              await triggerHotBackup();
              pushToast('SQLite 在线热备快照已创建', 'accent');
              await refetchBackups();
              await refetchRb();
            }}
          >
            <HardDrive className="w-3.5 h-3.5" /> 立即热备快照
          </PrimaryCta>
          <GlassCapsule
            size="sm"
            onClick={async () => {
              const data = await exportV1Backup();
              const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
              const url = URL.createObjectURL(blob);
              const a = document.createElement('a');
              a.href = url;
              a.download = `avera-backup-${new Date().toISOString().slice(0, 10)}.json`;
              a.click();
              URL.revokeObjectURL(url);
              pushToast('已导出 11 类用户资产便携备份 JSON', 'accent');
            }}
          >
            <Download className="w-3.5 h-3.5" /> 导出便携备份 JSON
          </GlassCapsule>
          <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium glass-capsule cursor-pointer">
            <Upload className="w-3.5 h-3.5" /> 导入还原 JSON
            <input
              type="file"
              accept="application/json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                const reader = new FileReader();
                reader.onload = async () => {
                  try {
                    const parsed = JSON.parse(String(reader.result || '{}')) as Record<string, unknown>;
                    await importV1Backup({ ...parsed, mode: 'merge', dry_run: false });
                    pushToast('11 类用户资产备份已合并导入', 'accent');
                    await refetchRb();
                  } catch (err) {
                    pushToast(err instanceof Error ? err.message : '导入失败', 'danger');
                  }
                };
                reader.readAsText(file);
              }}
            />
          </label>
          {rbInfo?.available ? (
            <GlassCapsule
              size="sm"
              onClick={async () => {
                if (!window.confirm('确认回滚至上次导入前的自动保护快照？')) return;
                await executeBackupRollback();
                pushToast('已无损回滚至导入前快照', 'accent');
                await refetchRb();
              }}
            >
              <RotateCcw className="w-3.5 h-3.5" /> 回滚上次导入
            </GlassCapsule>
          ) : null}
        </div>

        {manifest ? (
          <div className="pt-3 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-emerald-400" />
              <span>
                版本检查清单：服务端 <strong className="text-white">{String((manifest.server as Record<string, unknown>)?.version || '-')}</strong>
              </span>
            </div>
            <span className="inline-flex items-center gap-1 text-[var(--ink)]">
              <CheckCircle2 className="w-3.5 h-3.5" /> 只读清单 · 零 docker.sock 风险
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
};
