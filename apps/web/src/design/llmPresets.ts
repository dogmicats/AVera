export interface LlmProviderPreset {
  id: string;
  name: string;
  shortName: string;
  baseUrl: string;
  models: string[];
  defaultModel: string;
  requiresKey: boolean;
  keyPlaceholder: string;
  keyHint?: string;
  priceInPerM?: number;
  priceOutPerM?: number;
  disableThinking?: boolean;
}

export interface ServerLlmPresetRaw {
  id?: string;
  name?: string;
  base_url?: string;
  models?: string[];
  default_model?: string;
  price_in_per_m?: number;
  price_out_per_m?: number;
  disable_thinking?: boolean;
}

export const BUILTIN_LLM_PRESETS: LlmProviderPreset[] = [
  {
    id: 'deepseek',
    name: 'DeepSeek 官方（推荐 · 国内直连）',
    shortName: 'DeepSeek',
    baseUrl: 'https://api.deepseek.com/v1',
    models: ['deepseek-chat', 'deepseek-reasoner'],
    defaultModel: 'deepseek-chat',
    requiresKey: true,
    keyPlaceholder: '粘贴 DeepSeek API Key（sk-...）',
    keyHint: '高性价比中文翻译与大白话搜索首选',
    priceInPerM: 0.27,
    priceOutPerM: 1.1,
    disableThinking: true,
  },
  {
    id: 'siliconflow',
    name: '硅基流动 SiliconFlow（国内直连）',
    shortName: '硅基流动',
    baseUrl: 'https://api.siliconflow.cn/v1',
    models: ['deepseek-ai/DeepSeek-V3', 'Qwen/Qwen2.5-72B-Instruct', 'Qwen/Qwen2.5-14B-Instruct'],
    defaultModel: 'deepseek-ai/DeepSeek-V3',
    requiresKey: true,
    keyPlaceholder: '粘贴 SiliconFlow API Key（sk-...）',
    keyHint: '国内聚合平台，稳定免代理',
    priceInPerM: 0.28,
    priceOutPerM: 1.12,
    disableThinking: true,
  },
  {
    id: 'dashscope',
    name: '通义千问 · 阿里云百炼（国内直连）',
    shortName: '通义千问',
    baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    models: ['qwen-plus', 'qwen-turbo', 'qwen-max'],
    defaultModel: 'qwen-plus',
    requiresKey: true,
    keyPlaceholder: '粘贴百炼 API Key（sk-...）',
    keyHint: '阿里云官方 OpenAI 兼容接口',
    priceInPerM: 0.11,
    priceOutPerM: 0.28,
    disableThinking: true,
  },
  {
    id: 'zhipu',
    name: '智谱清言 BigModel GLM（国内直连）',
    shortName: '智谱 GLM',
    baseUrl: 'https://open.bigmodel.cn/api/paas/v4',
    models: ['glm-4-flash', 'glm-4-air', 'glm-4-plus'],
    defaultModel: 'glm-4-flash',
    requiresKey: true,
    keyPlaceholder: '粘贴智谱 API Key',
    keyHint: 'glm-4-flash 速度快且有免费额度',
    priceInPerM: 0.0,
    priceOutPerM: 0.0,
    disableThinking: true,
  },
  {
    id: 'moonshot',
    name: 'Kimi · 月之暗面 Moonshot',
    shortName: 'Kimi',
    baseUrl: 'https://api.moonshot.cn/v1',
    models: ['moonshot-v1-8k', 'moonshot-v1-32k'],
    defaultModel: 'moonshot-v1-8k',
    requiresKey: true,
    keyPlaceholder: '粘贴 Moonshot API Key（sk-...）',
    keyHint: '中文语义理解与长文本表现稳定',
    priceInPerM: 1.65,
    priceOutPerM: 1.65,
    disableThinking: false,
  },
  {
    id: 'volcengine',
    name: '豆包 · 火山方舟 Ark（国内直连）',
    shortName: '火山方舟',
    baseUrl: 'https://ark.cn-beijing.volces.com/api/v3',
    models: ['doubao-1-5-pro-32k-250115', 'doubao-1-5-lite-32k-250115'],
    defaultModel: 'doubao-1-5-pro-32k-250115',
    requiresKey: true,
    keyPlaceholder: '粘贴火山方舟 API Key',
    keyHint: '也可在模型名处填写自定义推理接入点 ep-...',
    priceInPerM: 0.11,
    priceOutPerM: 0.28,
    disableThinking: true,
  },
  {
    id: 'gemini',
    name: 'Google Gemini（OpenAI 兼容）',
    shortName: 'Gemini',
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
    models: ['gemini-flash-latest', 'gemini-pro-latest', 'gemini-3.5-flash-lite', 'gemini-3.5-pro', 'gemini-2.5-pro'],
    defaultModel: 'gemini-flash-latest',
    requiresKey: true,
    keyPlaceholder: '粘贴 Gemini API Key（AIza...）',
    keyHint: '填完 Key 后点「拉取最新模型」可自动同步当前可用全部最新模型',
    priceInPerM: 0.15,
    priceOutPerM: 0.6,
    disableThinking: true,
  },
  {
    id: 'openai',
    name: 'OpenAI 官方',
    shortName: 'OpenAI',
    baseUrl: 'https://api.openai.com/v1',
    models: ['gpt-4o-mini', 'gpt-4.1-mini', 'gpt-4o'],
    defaultModel: 'gpt-4o-mini',
    requiresKey: true,
    keyPlaceholder: '粘贴 OpenAI API Key（sk-...）',
    keyHint: 'gpt-4o-mini / gpt-4.1-mini 响应迅速',
    priceInPerM: 0.15,
    priceOutPerM: 0.6,
    disableThinking: false,
  },
  {
    id: 'openrouter',
    name: 'OpenRouter（多模型聚合）',
    shortName: 'OpenRouter',
    baseUrl: 'https://openrouter.ai/api/v1',
    models: ['google/gemini-2.5-flash', 'deepseek/deepseek-chat-v3-0324', 'openai/gpt-4o-mini'],
    defaultModel: 'google/gemini-2.5-flash',
    requiresKey: true,
    keyPlaceholder: '粘贴 OpenRouter API Key（sk-or-...）',
    keyHint: '一个 Key 自由切换全球主流模型',
    priceInPerM: 0.2,
    priceOutPerM: 0.8,
    disableThinking: true,
  },
  {
    id: 'ollama',
    name: '本机 Ollama（本地免费 · 免 Key）',
    shortName: '本机 Ollama',
    baseUrl: 'http://127.0.0.1:11434/v1',
    models: ['sakura-14b:latest', 'qwen2.5:14b', 'qwen2.5:7b', 'llama3.1:8b'],
    defaultModel: 'sakura-14b:latest',
    requiresKey: false,
    keyPlaceholder: '本地模型无需 API Key，可直接留空',
    keyHint: '零费用隐私本地运行；如在局域网其他机器，改下方 IP 即可',
    priceInPerM: 0.0,
    priceOutPerM: 0.0,
    disableThinking: false,
  },
  {
    id: 'litellm',
    name: '本机 / 局域网 LiteLLM（沿用旧版通道）',
    shortName: 'LiteLLM',
    baseUrl: 'http://127.0.0.1:8000/v1',
    models: ['ollama/sakura-14b-v3.8:latest', 'sakura-14b'],
    defaultModel: 'ollama/sakura-14b-v3.8:latest',
    requiresKey: false,
    keyPlaceholder: '按需填写（未设主密钥可留空）',
    keyHint: '兼容旧版 LiteLLM 代理网关',
    priceInPerM: 0.0,
    priceOutPerM: 0.0,
    disableThinking: false,
  },
  {
    id: 'lmstudio',
    name: '本机 LM Studio（本地免费 · 免 Key）',
    shortName: 'LM Studio',
    baseUrl: 'http://127.0.0.1:1234/v1',
    models: ['local-model'],
    defaultModel: 'local-model',
    requiresKey: false,
    keyPlaceholder: '本地模型无需 API Key，可直接留空',
    keyHint: '请先在 LM Studio 中启动 Local Server',
    priceInPerM: 0.0,
    priceOutPerM: 0.0,
    disableThinking: false,
  },
  {
    id: 'custom',
    name: '自定义 OpenAI 兼容接口（中转 / 私有部署）',
    shortName: '自定义接口',
    baseUrl: '',
    models: [],
    defaultModel: '',
    requiresKey: true,
    keyPlaceholder: '粘贴你的 API Key',
    keyHint: '支持任意兼容 OpenAI Chat Completions 协议的服务',
    priceInPerM: 0.0,
    priceOutPerM: 0.0,
    disableThinking: true,
  },
];

function normalizeBaseUrl(url: string): string {
  return String(url || '').trim().replace(/\/+$/, '').toLowerCase();
}

export function mergeLlmPresets(serverPresets?: ServerLlmPresetRaw[]): LlmProviderPreset[] {
  const byId = new Map<string, LlmProviderPreset>();
  for (const preset of BUILTIN_LLM_PRESETS) {
    byId.set(preset.id, { ...preset, models: [...preset.models] });
  }

  for (const raw of serverPresets || []) {
    const id = String(raw.id || '').trim();
    if (!id) continue;
    const existing = byId.get(id);
    if (existing) {
      const mergedModels = Array.from(
        new Set([...(Array.isArray(raw.models) ? raw.models : []), ...existing.models].filter(Boolean)),
      );
      byId.set(id, {
        ...existing,
        name: raw.name ? String(raw.name) : existing.name,
        baseUrl: raw.base_url !== undefined && raw.base_url !== '' ? String(raw.base_url) : existing.baseUrl,
        models: mergedModels,
        defaultModel: raw.default_model ? String(raw.default_model) : existing.defaultModel,
        priceInPerM: raw.price_in_per_m ?? existing.priceInPerM,
        priceOutPerM: raw.price_out_per_m ?? existing.priceOutPerM,
        disableThinking: raw.disable_thinking ?? existing.disableThinking,
      });
    } else {
      const models = Array.isArray(raw.models) ? raw.models.map(String).filter(Boolean) : [];
      const baseUrl = String(raw.base_url || '');
      const isLocal = /^https?:\/\/(127\.0\.0\.1|localhost)(:|\/|$)/i.test(baseUrl);
      byId.set(id, {
        id,
        name: String(raw.name || id),
        shortName: String(raw.name || id).split('（')[0].trim(),
        baseUrl,
        models,
        defaultModel: String(raw.default_model || models[0] || ''),
        requiresKey: !isLocal,
        keyPlaceholder: isLocal ? '本地服务可留空' : '粘贴 API Key',
        priceInPerM: raw.price_in_per_m,
        priceOutPerM: raw.price_out_per_m,
        disableThinking: raw.disable_thinking,
      });
    }
  }

  const ordered: LlmProviderPreset[] = [];
  for (const preset of BUILTIN_LLM_PRESETS) {
    if (preset.id === 'custom') continue;
    const item = byId.get(preset.id);
    if (item) {
      ordered.push(item);
      byId.delete(preset.id);
    }
  }
  const customPreset = byId.get('custom');
  byId.delete('custom');
  for (const extra of byId.values()) {
    ordered.push(extra);
  }
  if (customPreset) {
    ordered.push(customPreset);
  }
  return ordered;
}

export function detectLlmPresetId(baseUrl: string, presets: LlmProviderPreset[]): string {
  const norm = normalizeBaseUrl(baseUrl);
  if (!norm) return '';
  for (const preset of presets) {
    if (preset.id === 'custom' || !preset.baseUrl) continue;
    if (normalizeBaseUrl(preset.baseUrl) === norm) {
      return preset.id;
    }
  }
  // Host-based fallback for minor path differences (e.g. missing /v1)
  for (const preset of presets) {
    if (preset.id === 'custom' || !preset.baseUrl) continue;
    try {
      const a = new URL(norm);
      const b = new URL(normalizeBaseUrl(preset.baseUrl));
      if (a.host === b.host && a.host !== '127.0.0.1' && a.host !== 'localhost') {
        return preset.id;
      }
      if ((a.hostname === '127.0.0.1' || a.hostname === 'localhost') && a.port && a.port === b.port) {
        return preset.id;
      }
    } catch {
      // ignore invalid URL while typing
    }
  }
  return 'custom';
}
