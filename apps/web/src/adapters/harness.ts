import { copyToClipboard } from '@/utils/clipboard';

export type ExternalHarnessId =
  | 'copy_only'
  | 'antigravity'
  | 'cursor'
  | 'vscode'
  | 'claude'
  | 'codex'
  | 'custom';

export interface ExternalHarnessConfig {
  preset: ExternalHarnessId;
  customUri: string;
}

export interface HarnessHandoffContext {
  title: string;
  route?: string;
  query?: string;
  summary?: string;
  diagnosticJson?: string;
}

const STORAGE_KEY = 'avera_external_harness_v1';

export const EXTERNAL_HARNESS_OPTIONS: Array<{
  id: ExternalHarnessId;
  label: string;
  uriPrefix: string;
}> = [
  { id: 'antigravity', label: 'Antigravity', uriPrefix: 'antigravity://' },
  { id: 'cursor', label: 'Cursor', uriPrefix: 'cursor://' },
  { id: 'vscode', label: 'VS Code', uriPrefix: 'vscode://' },
  { id: 'claude', label: 'Claude Desktop', uriPrefix: 'claude://' },
  { id: 'codex', label: 'Codex', uriPrefix: 'codex://' },
  { id: 'custom', label: '自定义协议', uriPrefix: '' },
  { id: 'copy_only', label: '仅复制上下文', uriPrefix: '' },
];

export function loadExternalHarnessConfig(): ExternalHarnessConfig {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<ExternalHarnessConfig>;
      const valid = EXTERNAL_HARNESS_OPTIONS.some((o) => o.id === parsed.preset);
      return {
        preset: valid && parsed.preset ? parsed.preset : 'copy_only',
        customUri: typeof parsed.customUri === 'string' ? parsed.customUri.trim() : '',
      };
    }
  } catch {
    // ignore storage errors
  }
  return { preset: 'copy_only', customUri: '' };
}

export function saveExternalHarnessConfig(cfg: ExternalHarnessConfig): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(cfg));
  } catch {
    // ignore storage errors
  }
}

function scrubSecrets(raw: string): string {
  return raw
    .replace(/avr_[A-Za-z0-9_-]{12,}/g, 'avr_***')
    .replace(/(bearer\s+)[A-Za-z0-9._-]{12,}/gi, '$1***')
    .replace(/("(?:token|api_key|apikey|password|cookie|authorization|secret)"\s*:\s*)"[^"]*"/gi, '$1"***"');
}

export function buildSanitizedHarnessPrompt(ctx: HarnessHandoffContext): string {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const mcpUrl = origin ? `${origin}/mcp` : '/mcp';
  const lines: string[] = [
    `请通过已连接的 AVera MCP（${mcpUrl}）协助处理以下上下文：`,
    `- 任务：${scrubSecrets(ctx.title || '片库协助')}`,
  ];
  if (ctx.route) lines.push(`- 当前页面：${scrubSecrets(ctx.route)}`);
  if (ctx.query) lines.push(`- 当前查询：${scrubSecrets(ctx.query)}`);
  if (ctx.summary) lines.push(`- 摘要：${scrubSecrets(ctx.summary)}`);
  if (ctx.diagnosticJson) {
    const cleanJson = scrubSecrets(ctx.diagnosticJson).slice(0, 3500);
    lines.push('', '```json', cleanJson, '```');
  }
  lines.push('', '请先调用 AVera MCP 只读工具核查状态，再给出可执行的修改或修复建议。');
  return lines.join('\n');
}

export function resolveHarnessLaunchUri(cfg: ExternalHarnessConfig): string {
  if (cfg.preset === 'copy_only') return '';
  if (cfg.preset === 'custom') {
    const u = cfg.customUri.trim();
    return /^[a-z][a-z0-9+.-]*:\/\//i.test(u) ? u : '';
  }
  return EXTERNAL_HARNESS_OPTIONS.find((o) => o.id === cfg.preset)?.uriPrefix || '';
}

export async function handoffToExternalHarness(
  ctx: HarnessHandoffContext,
  overrideCfg?: ExternalHarnessConfig,
): Promise<{ copied: boolean; launched: boolean; label: string; prompt: string }> {
  const cfg = overrideCfg ?? loadExternalHarnessConfig();
  const prompt = buildSanitizedHarnessPrompt(ctx);
  const copied = await copyToClipboard(prompt);
  const uri = resolveHarnessLaunchUri(cfg);
  let launched = false;
  if (uri && typeof window !== 'undefined') {
    try {
      const a = document.createElement('a');
      a.href = uri;
      a.style.display = 'none';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      launched = true;
    } catch {
      launched = false;
    }
  }
  const label = EXTERNAL_HARNESS_OPTIONS.find((o) => o.id === cfg.preset)?.label || '外部 AI 助手';
  return { copied, launched, label, prompt };
}
