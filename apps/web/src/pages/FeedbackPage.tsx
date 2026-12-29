import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ClipboardCopy,
  Download,
  ExternalLink,
  FileText,
  History,
  ImagePlus,
  Loader2,
  Send,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  getClientDiagnostics,
  resolveRouteLabel,
  sanitizeDiagnosticPath,
  sanitizeDiagnosticText,
  sanitizeMultilineDiagnosticText,
  suggestCategoryForRoute,
} from '@/state/diagnosticsBuffer';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { copyToClipboard } from '@/utils/clipboard';
import {
  AmbientBackdrop,
  EmptyGlassState,
  GlassCapsule,
  PrimaryCta,
  SectionHeader,
} from '@/components/ui/GlassKit';

interface FeedbackSnapshot {
  ok: boolean;
  app_version: string;
  captured_at: string;
  environment: Record<string, unknown>;
  health_summary: {
    libraries_total?: number;
    libraries_online?: number;
    download_providers?: Array<{ name: string; state: string; quota_left?: number }>;
    ai_configured?: boolean;
  };
  recent_backend_issues: Array<{
    time: string;
    category: string;
    target: string;
    status: 'error' | 'warn';
    summary: string;
  }>;
}

interface FeedbackDraftResponse {
  ok: boolean;
  used_ai: boolean;
  ai_status?: 'local' | 'used' | 'fallback';
  attached_error_count?: number;
  omitted_error_count?: number;
  title: string;
  markdown: string;
  matched_log_count: number;
  snapshot?: Record<string, unknown>;
}

interface FeedbackSubmitResponse {
  ok: boolean;
  report_id: string;
  created_at: string;
  matched_log_count: number;
  screenshot_count: number;
  bundle_filename: string;
}

interface FeedbackHistoryItem {
  report_id: string;
  category: string;
  title: string;
  page_route: string;
  created_at: string;
  matched_log_count: number;
  screenshot_count: number;
  status: string;
}

interface FeedbackHistoryResponse {
  ok: boolean;
  items: FeedbackHistoryItem[];
}

interface FeedbackReportDetail {
  ok?: boolean;
  report_id: string;
  category?: string;
  title?: string;
  user_note?: string;
  markdown?: string;
  page_route?: string;
  created_at?: string;
  matched_log_count?: number;
  screenshot_count?: number;
  bundle_filename?: string;
  diagnostic_bundle?: Record<string, unknown>;
  screenshot_data_urls?: string[];
}

const CATEGORIES = [
  '下载与路径',
  '播放与字幕',
  '订阅与核对',
  '推荐与画廊',
  '资料与演员',
  '卡顿与报错',
  '功能建议',
] as const;

const PAGE_CHOICES: Array<{ route: string; label: string }> = [
  { route: '/', label: '首页' },
  { route: '/library', label: '片库' },
  { route: '/influencers', label: '国产/网黄' },
  { route: '/dramas', label: '短剧' },
  { route: '/downloads', label: '下载中心' },
  { route: '/radar', label: '订阅雷达' },
  { route: '/discover?tab=gallery', label: '视觉画廊' },
  { route: '/discover', label: '发现' },
  { route: '/actors', label: '演员墙' },
  { route: '/play/', label: '播放器' },
  { route: '/item/', label: '影片详情' },
  { route: '/story/', label: '视觉小说' },
  { route: '/mine', label: '我的' },
  { route: '/admin', label: '管理与设置' },
];

const MAX_SCREENSHOTS = 3;
const DIAGNOSTIC_START = '<!-- AVERA_DIAGNOSTICS_START -->';
const DIAGNOSTIC_END = '<!-- AVERA_DIAGNOSTICS_END -->';

function stripDiagnosticBlocks(text: string): string {
  const start = text.indexOf(DIAGNOSTIC_START);
  if (start < 0) return text
    .replace(/^### 自动捕获的关联异常记录\s*\n[\s\S]*?(?:<details><summary>脱敏诊断日志与运行环境快照<\/summary>[\s\S]*?<\/details>|$)/gm, '')
    .replace(/^<details><summary>脱敏诊断日志与运行环境快照<\/summary>[\s\S]*?<\/details>/gm, '').trim();
  const end = text.indexOf(DIAGNOSTIC_END, start);
  // An incomplete marker must not expose the diagnostic tail.
  return stripDiagnosticBlocks(text.slice(0, start) + (end < 0 ? '' : text.slice(end + DIAGNOSTIC_END.length))).trim();
}

function diagnosticBlocks(text: string): string {
  const blocks: string[] = [];
  let remaining = text;
  while (remaining.includes(DIAGNOSTIC_START)) {
    const start = remaining.indexOf(DIAGNOSTIC_START);
    const end = remaining.indexOf(DIAGNOSTIC_END, start);
    if (end < 0) break;
    blocks.push(remaining.slice(start, end + DIAGNOSTIC_END.length));
    remaining = remaining.slice(end + DIAGNOSTIC_END.length);
  }
  return blocks.join('\n\n');
}

function reportExport(detail: FeedbackReportDetail, includeLogs: boolean): Record<string, unknown> {
  if (!includeLogs) {
    return {
      category: detail.category || '', title: detail.title || '', user_note: detail.user_note || '',
      markdown: stripDiagnosticBlocks(detail.markdown || ''), page_route: '',
      snapshot: {}, client_errors: [], attached_error_count: 0, omitted_error_count: 0,
    };
  }
  if (detail.diagnostic_bundle) return detail.diagnostic_bundle;
  const { screenshot_data_urls: _screenshots, ...withoutImages } = detail;
  return withoutImages;
}

const GITHUB_ISSUES_NEW_URL = 'https://github.com/dogmicats/AVera/issues/new';

function formatShortTime(iso?: string): string {
  const s = String(iso || '').trim();
  if (!s) return '';
  const ms = Date.parse(s);
  if (Number.isNaN(ms)) return s.slice(0, 16);
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function downloadJsonFile(filename: string, payload: unknown): void {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename.endsWith('.json') ? filename : `${filename}.json`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function fileToCompressedDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('读取图片失败'));
    reader.onload = () => {
      const rawUrl = typeof reader.result === 'string' ? reader.result : '';
      if (!rawUrl) {
        reject(new Error('图片内容为空'));
        return;
      }
      // 小于 450KB 直接保留原始清晰度；较大截图等比缩放至宽 <= 1600px，避免上传超时
      if (file.size <= 450 * 1024) {
        resolve(rawUrl);
        return;
      }
      const img = new Image();
      img.onload = () => {
        const maxDim = 1600;
        let w = img.naturalWidth || img.width;
        let h = img.naturalHeight || img.height;
        if (w > maxDim || h > maxDim) {
          const scale = maxDim / Math.max(w, h);
          w = Math.max(1, Math.round(w * scale));
          h = Math.max(1, Math.round(h * scale));
        }
        const canvas = document.createElement('canvas');
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          resolve(rawUrl);
          return;
        }
        ctx.drawImage(img, 0, 0, w, h);
        try {
          resolve(canvas.toDataURL('image/jpeg', 0.85));
        } catch {
          resolve(rawUrl);
        }
      };
      img.onerror = () => resolve(rawUrl);
      img.src = rawUrl;
    };
    reader.readAsDataURL(file);
  });
}

function buildLocalFallbackDraft(params: {
  category: string;
  pageLabel: string;
  pageRoute: string;
  userNote: string;
  clientCount: number;
  backendCount: number;
  version?: string;
  includeLogs: boolean;
}): { title: string; markdown: string } {
  const cleanNote = sanitizeMultilineDiagnosticText(params.userNote, 4000);
  const shortSummary = cleanNote
    ? sanitizeDiagnosticText(cleanNote, 42)
    : '遇到异常';
  const title = sanitizeDiagnosticText(`[${params.category}] ${shortSummary}`, 160);
  const lines = [
    `### 问题描述`,
    cleanNote || '操作时出现异常。',
    '',
    ...(params.includeLogs ? [
    DIAGNOSTIC_START,
    `### 发生位置与环境`,
    `- 页面：${params.pageLabel}（\`${sanitizeDiagnosticPath(params.pageRoute)}\`）`,
    `- 分类：${params.category}`,
    ...(params.version ? [`- 版本：${params.version}`] : []),
    '',
    `### 捕获到的异常线索`,
    `- 前端异常/慢请求：${params.clientCount} 条`,
    `- 服务端近期异常：${params.backendCount} 条`,
    DIAGNOSTIC_END,
    ] : []),
  ];
  return { title, markdown: sanitizeMultilineDiagnosticText(lines.join('\n'), 8000) };
}

const FeedbackPageContent: React.FC = () => {
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const { authUser, bossMode, connected, transportCfg, pushToast } = useApp();
  const canUseApi = Boolean(authUser) && !bossMode && !transport.isDemoMode() && connected !== false;
  const authKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
  const sessionKey = JSON.stringify([authKey, transportCfg.serverBase]);

  const initialDiagnostics = useMemo(() => getClientDiagnostics(), []);
  const fromParam = searchParams.get('from');
  const detectedRoute = useMemo(() => {
    if (fromParam && fromParam.trim() && !fromParam.startsWith('/feedback')) {
      return sanitizeDiagnosticPath(fromParam);
    }
    const lastNonFeedback = initialDiagnostics.routeTrail.find((r) => !r.path.startsWith('/feedback'));
    return lastNonFeedback?.path || '/';
  }, [fromParam, initialDiagnostics.routeTrail]);

  const [pageRoute, setPageRoute] = useState<string>(detectedRoute);
  const [category, setCategory] = useState<string>(() => suggestCategoryForRoute(detectedRoute));
  const [userNote, setUserNote] = useState<string>('');
  const [includeLogs, setIncludeLogs] = useState<boolean>(true);
  const [useAi, setUseAi] = useState<boolean>(true);
  const [cluesExpanded, setCluesExpanded] = useState<boolean>(false);
  const [screenshots, setScreenshots] = useState<Array<{ id: string; name: string; dataUrl: string }>>([]);

  const [draftTitle, setDraftTitle] = useState<string>('');
  const [draftMarkdown, setDraftMarkdown] = useState<string>('');
  const [draftDiagnostics, setDraftDiagnostics] = useState<string>('');
  const [draftMeta, setDraftMeta] = useState<{ aiStatus: 'local' | 'used' | 'fallback' | 'unknown'; matchedLogs: number; attached: number; omitted: number } | null>(null);
  const [drafting, setDrafting] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [submittedReceipt, setSubmittedReceipt] = useState<FeedbackSubmitResponse | null>(null);
  const [activeReport, setActiveReport] = useState<FeedbackReportDetail | null>(null);
  const [loadingReportId, setLoadingReportId] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const generation = useRef(0);
  const lifecycle = useRef(0);
  const sessionRef = useRef(sessionKey);
  if (sessionRef.current !== sessionKey) {
    sessionRef.current = sessionKey;
    generation.current += 1;
  }
  useEffect(() => {
    setUserNote('');
    setDraftTitle('');
    setDraftMarkdown('');
    setDraftDiagnostics('');
    setDraftMeta(null);
    setScreenshots([]);
    setSubmittedReceipt(null);
    setActiveReport(null);
    setLoadingReportId(null);
    setDrafting(false);
    setSubmitting(false);
  }, [sessionKey]);
  useEffect(() => () => { generation.current += 1; lifecycle.current += 1; }, []);
  const pageLabel = useMemo(() => resolveRouteLabel(pageRoute), [pageRoute]);

  useEffect(() => {
    if (fromParam && fromParam.trim() && !fromParam.startsWith('/feedback')) {
      const safe = sanitizeDiagnosticPath(fromParam);
      setPageRoute(safe);
      setCategory(suggestCategoryForRoute(safe));
    }
  }, [fromParam]);

  const { data: snapshot, isLoading: snapshotLoading } = useQuery({
    queryKey: ['v1-feedback-snapshot', authKey, transportCfg.serverBase],
    queryFn: () => transport.request<FeedbackSnapshot>('/api/v1/feedback/snapshot'),
    enabled: canUseApi,
    retry: false,
    staleTime: 15_000,
  });

  const {
    data: historyRes,
    isLoading: historyLoading,
    refetch: refetchHistory,
  } = useQuery({
    queryKey: ['v1-feedback-history', authKey, transportCfg.serverBase],
    queryFn: () => transport.request<FeedbackHistoryResponse>('/api/v1/feedback/history'),
    enabled: canUseApi,
    retry: false,
    staleTime: 15_000,
  });

  const addImageFiles = useCallback(
    async (files: FileList | File[]) => {
      const requestGeneration = generation.current;
      const list = Array.from(files).filter((f) => f.type.startsWith('image/'));
      if (!list.length) return;
      const remaining = MAX_SCREENSHOTS - screenshots.length;
      if (remaining <= 0) {
        pushToast(`最多可附带 ${MAX_SCREENSHOTS} 张截图`, 'info');
        return;
      }
      const toProcess = list.slice(0, remaining);
      const added: Array<{ id: string; name: string; dataUrl: string }> = [];
      for (const file of toProcess) {
        try {
          const dataUrl = await fileToCompressedDataUrl(file);
          added.push({
            id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
            name: file.name || `截图-${added.length + 1}.png`,
            dataUrl,
          });
        } catch {
          pushToast('有一张图片读取失败，已跳过', 'danger');
        }
      }
      if (requestGeneration !== generation.current) return;
      if (added.length > 0) {
        setScreenshots((prev) => [...prev, ...added].slice(0, MAX_SCREENSHOTS));
        pushToast(`已添加 ${added.length} 张截图`, 'accent');
      }
    },
    [screenshots.length, pushToast],
  );

  // 支持页面任意位置 Ctrl+V 粘贴剪贴板截图
  useEffect(() => {
    if (bossMode) return;
    const onPaste = (ev: ClipboardEvent) => {
      const items = ev.clipboardData?.items;
      if (!items) return;
      const images: File[] = [];
      for (let i = 0; i < items.length; i += 1) {
        const it = items[i];
        if (it.kind === 'file' && it.type.startsWith('image/')) {
          const f = it.getAsFile();
          if (f) images.push(f);
        }
      }
      if (images.length > 0) {
        ev.preventDefault();
        void addImageFiles(images);
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [bossMode, addImageFiles]);

  const liveDiagnostics = getClientDiagnostics();
  const clientErrors = liveDiagnostics.clientErrors;
  const backendIssues = snapshot?.recent_backend_issues ?? [];
  const totalCluesCount = clientErrors.length + backendIssues.length;

  const pageSelectOptions = useMemo(() => {
    const exists = PAGE_CHOICES.some((p) => p.route === pageRoute);
    return exists ? PAGE_CHOICES : [{ route: pageRoute, label: `${pageLabel} (${pageRoute})` }, ...PAGE_CHOICES];
  }, [pageRoute, pageLabel]);

  const handleGenerateDraft = async (): Promise<{ title: string; markdown: string }> => {
    if (drafting) {
      return { title: draftTitle, markdown: draftMarkdown };
    }
    const diag = getClientDiagnostics();
    const requestGeneration = ++generation.current;
    setDrafting(true);
    try {
      if (canUseApi) {
        const res = await transport.request<FeedbackDraftResponse>('/api/v1/feedback/draft', {
          method: 'POST',
          body: JSON.stringify({
            category,
            user_note: userNote.trim(),
            page_route: includeLogs ? pageRoute : '',
            page_title: includeLogs ? pageLabel : '',
            client_errors: includeLogs ? diag.clientErrors : [],
            omitted_error_count: includeLogs ? diag.omittedErrorCount : 0,
            include_logs: includeLogs,
            use_ai: Boolean(useAi && authUser?.can_use_ai && snapshot?.health_summary.ai_configured),
          }),
          timeoutMs: 30_000,
        });
        if (requestGeneration !== generation.current) return { title: '', markdown: '' };
        const nextTitle = (res.title || '').trim();
        const nextMd = (res.markdown || '').trim();
        if (nextTitle || nextMd) {
          setDraftTitle(nextTitle);
          setDraftMarkdown(stripDiagnosticBlocks(nextMd));
          setDraftDiagnostics(diagnosticBlocks(nextMd));
          setDraftMeta({
            aiStatus: res.ai_status || (res.used_ai ? 'used' : 'local'),
            matchedLogs: Number(res.matched_log_count ?? 0),
            attached: Number(res.attached_error_count ?? 0),
            omitted: Number(res.omitted_error_count ?? 0),
          });
          pushToast(res.ai_status === 'fallback' ? 'AI 整理失败，已改用本地模板' : res.used_ai ? '已使用 AI 整理问题报告' : '已使用本地模板整理问题报告', 'accent');
          return { title: nextTitle, markdown: nextMd };
        }
      }
    } catch {
      // 后端草稿接口暂不可用时平滑退回到本地结构化整理，绝不卡死用户
    } finally {
      if (requestGeneration === generation.current) setDrafting(false);
    }

    if (requestGeneration !== generation.current) return { title: '', markdown: '' };
    const fallback = buildLocalFallbackDraft({
      category,
      pageLabel,
      pageRoute,
      userNote,
      clientCount: includeLogs ? diag.clientErrors.length : 0,
      backendCount: includeLogs ? backendIssues.length : 0,
      version: snapshot?.app_version,
      includeLogs,
    });
    setDraftTitle(fallback.title);
    setDraftMarkdown(stripDiagnosticBlocks(fallback.markdown));
    setDraftDiagnostics(diagnosticBlocks(fallback.markdown));
    setDraftMeta({ aiStatus: canUseApi && useAi ? 'unknown' : 'local', matchedLogs: 0, attached: 0, omitted: 0 });
    pushToast(canUseApi && useAi ? '草稿请求未完成，已使用本地模板；无法确认 AI 是否曾被调用' : '已使用本地模板整理报告', 'info');
    return fallback;
  };

  const handleSubmitReport = async () => {
    if (submitting) return;
    if (!canUseApi) {
      pushToast('当前未登录或处于演示/隐私遮罩模式，可先导出诊断日志包或复制报告', 'info');
      return;
    }
    const diag = getClientDiagnostics();
    const requestSession = sessionRef.current;
    const requestLifecycle = lifecycle.current;
    let finalTitle = draftTitle.trim();
    let finalMarkdown = [draftMarkdown.trim(), includeLogs ? draftDiagnostics : ''].filter(Boolean).join('\n\n');

    if (!finalTitle || !finalMarkdown) {
      const auto = buildLocalFallbackDraft({
        category,
        pageLabel,
        pageRoute,
        userNote,
        clientCount: includeLogs ? diag.clientErrors.length : 0,
        backendCount: includeLogs ? backendIssues.length : 0,
        version: snapshot?.app_version,
        includeLogs,
      });
      if (!finalTitle) finalTitle = auto.title;
      if (!finalMarkdown) finalMarkdown = auto.markdown;
      setDraftTitle(finalTitle);
      setDraftMarkdown(stripDiagnosticBlocks(finalMarkdown));
      setDraftDiagnostics(diagnosticBlocks(finalMarkdown));
    }

    setSubmitting(true);
    try {
      const res = await transport.request<FeedbackSubmitResponse>('/api/v1/feedback/submit', {
        method: 'POST',
        body: JSON.stringify({
          category,
          title: finalTitle,
          user_note: userNote.trim(),
          markdown: finalMarkdown,
          page_route: includeLogs ? pageRoute : '',
          client_errors: includeLogs ? diag.clientErrors : [],
          omitted_error_count: includeLogs ? diag.omittedErrorCount : 0,
          include_logs: includeLogs,
          screenshots: screenshots.map((s) => s.dataUrl),
        }),
        timeoutMs: 35_000,
      });
      if (requestSession !== sessionRef.current || requestLifecycle !== lifecycle.current) return;
      setSubmittedReceipt(res);
      pushToast(`反馈已提交（单号 ${res.report_id}）`, 'accent');
      void qc.invalidateQueries({ queryKey: ['v1-feedback-history'] });
      void refetchHistory();
    } catch (err) {
      if (requestSession !== sessionRef.current || requestLifecycle !== lifecycle.current) return;
      const msg = err instanceof Error && err.message ? err.message : '提交反馈失败，请稍后重试或先下载诊断包';
      pushToast(msg, 'danger');
    } finally {
      if (requestSession === sessionRef.current && requestLifecycle === lifecycle.current) setSubmitting(false);
    }
  };

  const handleCopyFullReport = async () => {
    const fallback = buildLocalFallbackDraft({
      category,
      pageLabel,
      pageRoute,
      userNote,
      clientCount: includeLogs ? clientErrors.length : 0,
      backendCount: includeLogs ? backendIssues.length : 0,
      version: snapshot?.app_version,
      includeLogs,
    });
    const title = sanitizeDiagnosticText(draftTitle.trim() || fallback.title, 180);
    const body = sanitizeMultilineDiagnosticText([draftMarkdown.trim(), includeLogs ? draftDiagnostics : ''].filter(Boolean).join('\n\n') || fallback.markdown, 8000);
    const ok = await copyToClipboard(`# ${title}\n\n${body}`);
    pushToast(ok ? '已复制脱敏后的完整问题报告' : '复制失败，请手动选中复制', ok ? 'accent' : 'danger');
  };

  const handleDownloadLocalBundle = () => {
    const diag = getClientDiagnostics();
    const fallback = buildLocalFallbackDraft({
      category,
      pageLabel,
      pageRoute,
      userNote,
      clientCount: includeLogs ? diag.clientErrors.length : 0,
      backendCount: includeLogs ? backendIssues.length : 0,
      version: snapshot?.app_version,
      includeLogs,
    });
    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    downloadJsonFile(`avera-diagnostics-${stamp}.json`, {
      exported_at: new Date().toISOString(),
      category,
      page_route: includeLogs ? sanitizeDiagnosticPath(pageRoute) : '',
      page_label: includeLogs ? pageLabel : '',
      title: sanitizeDiagnosticText(draftTitle.trim() || fallback.title, 180),
      user_note: sanitizeMultilineDiagnosticText(userNote, 4000),
      markdown: sanitizeMultilineDiagnosticText([draftMarkdown.trim(), includeLogs ? draftDiagnostics : ''].filter(Boolean).join('\n\n') || fallback.markdown, 8000),
      include_logs: includeLogs,
      client_diagnostics: includeLogs ? diag : null,
      server_snapshot: includeLogs ? snapshot ?? null : null,
      screenshot_count: screenshots.length,
    });
    pushToast('已导出脱敏诊断日志包 (.json)', 'accent');
  };

  const handleOpenGithubIssue = () => {
    const fallback = buildLocalFallbackDraft({
      category,
      pageLabel,
      pageRoute,
      userNote,
      clientCount: includeLogs ? clientErrors.length : 0,
      backendCount: includeLogs ? backendIssues.length : 0,
      version: snapshot?.app_version,
      includeLogs,
    });
    const title = sanitizeDiagnosticText(draftTitle.trim() || fallback.title, 160);
    let body = sanitizeMultilineDiagnosticText([draftMarkdown.trim(), includeLogs ? draftDiagnostics : ''].filter(Boolean).join('\n\n') || fallback.markdown, 8000);
    if (body.length > 3400) {
      body = `${body.slice(0, 3360)}\n\n…（内容较长，完整日志请附带导出的诊断包）`;
    }
    const url = `${GITHUB_ISSUES_NEW_URL}?title=${encodeURIComponent(title)}&body=${encodeURIComponent(body)}`;
    window.open(url, '_blank', 'noopener,noreferrer');
  };

  const handleFetchReportDetail = async (reportId: string, downloadOnly = false) => {
    if (!canUseApi || loadingReportId) return;
    const requestSession = sessionRef.current;
    const requestLifecycle = lifecycle.current;
    setLoadingReportId(reportId);
    try {
      const detail = await transport.request<FeedbackReportDetail>(
        `/api/v1/feedback/reports/${encodeURIComponent(reportId)}`,
      );
      if (requestSession !== sessionRef.current || requestLifecycle !== lifecycle.current) return;
      if (downloadOnly) {
        downloadJsonFile(
          detail.bundle_filename || `${reportId}.json`,
          reportExport(detail, includeLogs),
        );
        pushToast(`已下载 ${reportId} 诊断日志包`, 'accent');
      } else {
        setActiveReport(detail);
      }
    } catch {
      if (requestSession !== sessionRef.current || requestLifecycle !== lifecycle.current) return;
      pushToast('读取该条反馈详情失败，请稍后重试', 'danger');
    } finally {
      if (requestSession === sessionRef.current && requestLifecycle === lifecycle.current) setLoadingReportId(null);
    }
  };

  const historyItems = historyRes?.items ?? [];

  if (bossMode) {
    return (
      <div className="relative min-h-[60vh] px-4 py-8 max-w-4xl mx-auto">
        <EmptyGlassState
          title="隐私遮罩已开启"
          desc="关闭隐私遮罩后即可查看运行诊断线索、生成问题报告或查阅历史提交记录。"
        />
      </div>
    );
  }

  return (
    <div className="relative min-h-screen pb-16">
      <AmbientBackdrop />
      <div className="relative mx-auto max-w-4xl px-4 sm:px-6 pt-5 space-y-6">
        <SectionHeader
          title="问题反馈与日志诊断"
          badge={snapshot?.app_version ? `v${snapshot.app_version}` : undefined}
          subtitle="用大白话描述遇到的问题，系统会自动附带脱敏后的运行线索并帮你整理好问题报告"
        />

        {/* 第一区：一句话说问题 + 自动带现场 */}
        <section className="glass-card p-4 sm:p-5 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="space-y-1.5 text-xs">
              <span className="text-[var(--text-dim)] font-medium">问题发生位置</span>
              <select
                value={pageRoute}
                onChange={(e) => {
                  const next = e.target.value;
                  setPageRoute(next);
                  setCategory(suggestCategoryForRoute(next));
                }}
                className="w-full h-9 rounded-xl border border-white/12 bg-[#161220] px-3 text-xs text-white focus:border-[var(--ink)] focus:outline-none"
              >
                {pageSelectOptions.map((opt) => (
                  <option key={opt.route} value={opt.route} className="bg-[#161220] text-white">
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>

            <div className="space-y-1.5 text-xs">
              <span className="text-[var(--text-dim)] font-medium">运行环境状态</span>
              <div className="h-9 rounded-xl border border-white/[0.08] bg-black/25 px-3 flex items-center justify-between gap-2 text-[11.5px] text-white/80">
                {snapshotLoading ? (
                  <span className="inline-flex items-center gap-1.5 text-[var(--text-dim)]">
                    <Loader2 className="size-3.5 animate-spin" /> 正在收集运行快照…
                  </span>
                ) : snapshot ? (
                  <>
                    <span className="truncate tabular-nums">
                      片库在线 {snapshot.health_summary.libraries_online ?? 0}/{snapshot.health_summary.libraries_total ?? 0}
                      {snapshot.health_summary.download_providers?.length
                        ? ` · 网盘 ${snapshot.health_summary.download_providers.length} 个`
                        : ''}
                    </span>
                    <span className="shrink-0 text-emerald-300 text-[11px]">已就绪</span>
                  </>
                ) : (
                  <span className="text-[var(--text-dim)]">本地诊断记录已就绪</span>
                )}
              </div>
            </div>
          </div>

          {/* 问题类型胶囊 */}
          <div className="space-y-1.5">
            <div className="text-xs text-[var(--text-dim)] font-medium">问题类型</div>
            <div className="flex flex-wrap items-center gap-1.5">
              {CATEGORIES.map((cat) => {
                const active = category === cat;
                return (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setCategory(cat)}
                    className={`px-3 py-1 rounded-full text-xs font-medium border transition-colors cursor-pointer ${
                      active
                        ? 'bg-[var(--accent)] text-[var(--on-accent)] border-transparent shadow-sm'
                        : 'bg-white/[0.04] text-white/75 border-white/[0.08] hover:bg-white/[0.1] hover:text-white'
                    }`}
                  >
                    {cat}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 一句话描述输入框 */}
          <div className="space-y-1.5">
            <label htmlFor="feedback-user-note" className="text-xs text-[var(--text-dim)] font-medium">
              遇到了什么问题？（选填，一句话就行）
            </label>
            <textarea
              id="feedback-user-note"
              rows={3}
              value={userNote}
              onChange={(e) => setUserNote(e.target.value)}
              placeholder="随便用一句话描述哪里不对劲，比如“网黄点下载被塞进破解目录了”或“某部片点播放没反应”…"
              className="w-full rounded-2xl border border-white/12 bg-black/30 px-3.5 py-2.5 text-sm text-white placeholder:text-white/35 focus:border-[var(--ink)] focus:outline-none leading-relaxed resize-y"
            />
          </div>

          {/* 截图附带区（支持 Ctrl+V 粘贴或点选，最多 3 张） */}
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="text-[var(--text-dim)] font-medium">
                附带截图（选填，最多 {MAX_SCREENSHOTS} 张 · 可直接 <kbd className="rounded bg-white/10 px-1.5 py-0.5 text-[10px] text-white/85">Ctrl+V</kbd> 粘贴）
              </span>
              {screenshots.length < MAX_SCREENSHOTS && (
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className="inline-flex items-center gap-1 rounded-full border border-white/12 bg-white/[0.05] px-2.5 py-1 text-[11px] text-white/85 hover:bg-white/[0.1] cursor-pointer"
                >
                  <ImagePlus className="size-3.5 text-[var(--ink)]" />
                  <span>选择图片</span>
                </button>
              )}
              <input
                ref={fileInputRef}
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                multiple
                className="hidden"
                onChange={(e) => {
                  if (e.target.files) void addImageFiles(e.target.files);
                  e.target.value = '';
                }}
              />
            </div>

            <p className="text-[11px] text-[var(--text-dim)]">截图提交后私密保存在本地 AVera 服务端，仅本人或有权限的管理员可在报告详情查看；导出的诊断 JSON 不含图片。</p>
            {screenshots.length > 0 ? (
              <div className="grid grid-cols-3 gap-2.5">
                {screenshots.map((shot) => (
                  <div
                    key={shot.id}
                    className="group relative aspect-video overflow-hidden rounded-xl border border-white/12 bg-black/40"
                  >
                    <img src={shot.dataUrl} alt={shot.name} className="w-full h-full object-cover" />
                    <button
                      type="button"
                      aria-label={`移除截图 ${shot.name}`}
                      onClick={() => setScreenshots((prev) => prev.filter((s) => s.id !== shot.id))}
                      className="absolute top-1.5 right-1.5 grid size-6 place-items-center rounded-full bg-black/75 text-white/85 hover:bg-[var(--danger)] hover:text-white cursor-pointer"
                    >
                      <X className="size-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            ) : null}
          </div>

          {/* 脱敏诊断日志开关 + 异常线索折叠预览 */}
          <div className="rounded-2xl border border-white/[0.08] bg-black/25 p-3 space-y-2.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="inline-flex items-center gap-2 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={includeLogs}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    generation.current += 1;
                    setDrafting(false);
                    setIncludeLogs(checked);
                    if (!checked) {
                      setDraftDiagnostics('');
                      setDraftMeta((current) => current ? { ...current, matchedLogs: 0, attached: 0, omitted: 0 } : null);
                    }
                  }}
                  className="size-4 accent-[var(--accent)] cursor-pointer"
                />
                <ShieldCheck className="size-4 text-emerald-400 shrink-0" />
                <span className="text-white/90">
                  自动附上近期运行诊断与异常日志（已自动抹除密码、IP 与私密链接）
                </span>
              </label>

              <button
                type="button"
                onClick={() => setCluesExpanded((v) => !v)}
                className="inline-flex items-center gap-1 text-[11.5px] text-[var(--ink)] hover:underline cursor-pointer"
              >
                <span>查看抓到的异常线索 ({totalCluesCount})</span>
                {cluesExpanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
              </button>
            </div>

            {cluesExpanded && (
              <div className="border-t border-white/[0.07] pt-2.5 space-y-2.5 text-[11.5px]">
                {totalCluesCount === 0 ? (
                  <p className="text-[var(--text-dim)]">近期未捕获到明显的报错或超时记录，仍会附上当前页面与版本信息帮助定位。</p>
                ) : (
                  <div className="max-h-56 overflow-y-auto pr-1 space-y-1.5">
                    {clientErrors.map((err, i) => (
                      <div
                        key={`c-${i}-${err.time}`}
                        className="rounded-xl border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5 flex items-start justify-between gap-2"
                      >
                        <div className="min-w-0 flex-1">
                          <span className="font-mono text-[10.5px] text-[var(--gold)] mr-1.5">
                            {err.kind === 'api_slow'
                              ? `慢响应 ${err.duration_ms ?? 0}ms`
                              : err.kind === 'api_error'
                                ? `接口 ${err.status ?? 0}`
                                : '页面异常'}
                          </span>
                          {err.path ? <span className="font-mono text-white/75 mr-1.5">{err.path}</span> : null}
                          <span className="text-white/85 break-words">{err.summary}</span>
                        </div>
                        <span className="shrink-0 text-[10px] text-white/40 tabular-nums">
                          {formatShortTime(err.time).slice(11)}
                        </span>
                      </div>
                    ))}
                    {backendIssues.map((iss, i) => (
                      <div
                        key={`b-${i}-${iss.time}`}
                        className="rounded-xl border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5 flex items-start justify-between gap-2"
                      >
                        <div className="min-w-0 flex-1">
                          <span
                            className={`font-mono text-[10.5px] mr-1.5 ${
                              iss.status === 'error' ? 'text-rose-300' : 'text-amber-300'
                            }`}
                          >
                            服务端 · {iss.category || '运行'}
                          </span>
                          {iss.target ? <span className="text-white/75 mr-1.5">{iss.target}</span> : null}
                          <span className="text-white/85 break-words">{iss.summary}</span>
                        </div>
                        <span className="shrink-0 text-[10px] text-white/40 tabular-nums">
                          {formatShortTime(iss.time).slice(11)}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </section>

        {/* 第二区：一键自动撰写报告（Issue） */}
        <section className="glass-card p-4 sm:p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div>
              <h2 className="text-sm font-semibold text-white">问题报告预览与编辑</h2>
              <p className="text-xs text-[var(--text-dim)] mt-0.5">
                点一下自动整理成清晰的标题与复现说明，可直接修改或直接提交
              </p>
            </div>
            <PrimaryCta
              size="sm"
              disabled={drafting || submitting}
              onClick={() => void handleGenerateDraft()}
            >
              {drafting ? <Loader2 className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5" />}
              <span>{drafting ? '正在整理报告…' : '自动帮我生成问题报告'}</span>
            </PrimaryCta>
          </div>

          <label className="flex items-center gap-2 text-xs text-white/80">
            <input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} />
            允许使用已配置的 AI 模型整理报告
          </label>
          <p className="text-xs text-[var(--text-dim)]">
            {useAi && canUseApi && authUser?.can_use_ai && snapshot?.health_summary.ai_configured
              ? '将尝试使用已配置的 AI 模型，发送问题描述与分类；诊断线索不发送给 AI。'
              : '当前将使用本地模板；未启用 AI、没有权限或未配置模型时不会调用模型。'}
          </p>
          {draftMeta && (
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-emerald-300/90">
              <CheckCircle2 className="size-3.5" />
              <span>
                {draftMeta.aiStatus === 'used' ? '已使用 AI 模型整理报告' : draftMeta.aiStatus === 'fallback' ? 'AI 尝试失败，已改用本地模板' : draftMeta.aiStatus === 'unknown' ? '已使用本地模板；无法确认 AI 尝试是否发生' : '已使用本地模板整理报告'}
                {draftMeta.matchedLogs > 0 ? ` · 已关联 ${draftMeta.matchedLogs} 条近期日志线索` : ''}
                {draftMeta.attached > 0 || draftMeta.omitted > 0 ? ` · 附带 ${draftMeta.attached} 条客户端异常，省略 ${draftMeta.omitted} 条` : ''}
              </span>
            </div>
          )}

          <div className="space-y-3">
            <div className="space-y-1">
              <label htmlFor="feedback-draft-title" className="text-xs text-[var(--text-dim)]">
                报告标题
              </label>
              <input
                id="feedback-draft-title"
                type="text"
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
                placeholder="可点击上方「自动帮我生成问题报告」，或直接填写标题"
                className="w-full h-10 rounded-xl border border-white/12 bg-black/30 px-3.5 text-sm text-white placeholder:text-white/35 focus:border-[var(--ink)] focus:outline-none"
              />
            </div>

            <div className="space-y-1">
              <label htmlFor="feedback-draft-md" className="text-xs text-[var(--text-dim)]">
                详细说明（支持自由微调）
              </label>
              <textarea
                id="feedback-draft-md"
                rows={7}
                value={draftMarkdown}
                onChange={(e) => setDraftMarkdown(e.target.value)}
                placeholder="自动生成的问题复现步骤、环境信息与异常摘要会出现在这里，也可以直接提交让系统自动补齐。"
                className="w-full rounded-2xl border border-white/12 bg-black/30 px-3.5 py-2.5 text-xs sm:text-sm text-white/90 placeholder:text-white/35 focus:border-[var(--ink)] focus:outline-none leading-relaxed font-mono"
              />
            </div>
            {includeLogs && draftDiagnostics && (
              <details className="text-xs text-[var(--text-dim)]">
                <summary className="cursor-pointer">自动附带的诊断内容（关闭诊断开关即可移除）</summary>
                <pre className="whitespace-pre-wrap break-words mt-2">{draftDiagnostics.replace(DIAGNOSTIC_START, '').replace(DIAGNOSTIC_END, '').trim()}</pre>
              </details>
            )}
          </div>

          {/* 第三区：一键提交日志 / 导出 / 发 GitHub */}
          <div className="pt-2 border-t border-white/[0.07] flex flex-wrap items-center gap-2.5">
            <PrimaryCta
              disabled={submitting || drafting}
              onClick={() => void handleSubmitReport()}
            >
              {submitting ? <Loader2 className="size-4 animate-spin" /> : <Send className="size-4" />}
              <span>{submitting ? '正在提交…' : '一键提交问题与诊断日志'}</span>
            </PrimaryCta>

            <GlassCapsule size="sm" onClick={() => void handleCopyFullReport()}>
              <ClipboardCopy className="size-3.5" />
              <span>复制报告全文</span>
            </GlassCapsule>

            <GlassCapsule size="sm" onClick={handleDownloadLocalBundle}>
              <Download className="size-3.5" />
              <span>下载诊断 JSON（不含截图图片）</span>
            </GlassCapsule>

            <GlassCapsule size="sm" onClick={handleOpenGithubIssue}>
              <ExternalLink className="size-3.5" />
              <span>打开 GitHub 提交 Issue</span>
            </GlassCapsule>
          </div>

          {submittedReceipt && (
            <div className="rounded-2xl border border-emerald-400/35 bg-emerald-500/12 p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div className="space-y-0.5 text-emerald-100">
                <div className="flex items-center gap-1.5 font-semibold text-sm">
                  <CheckCircle2 className="size-4 text-emerald-300" />
                  <span>问题反馈已记录 · 单号 {submittedReceipt.report_id}</span>
                </div>
                <p className="text-emerald-200/85 tabular-nums">
                  已保存 {submittedReceipt.matched_log_count} 条诊断日志与 {submittedReceipt.screenshot_count} 张截图。截图私密保存在本地 AVera 服务端，仅本人或有权限的管理员可在报告详情查看；导出的诊断 JSON 不含图片。
                </p>
              </div>
              <GlassCapsule
                size="sm"
                disabled={loadingReportId === submittedReceipt.report_id}
                onClick={() => void handleFetchReportDetail(submittedReceipt.report_id, true)}
              >
                <Download className="size-3.5" />
                <span>下载本次诊断 JSON（不含截图）</span>
              </GlassCapsule>
            </div>
          )}
        </section>

        {/* 第四区：历史提交记录 */}
        <section className="glass-card p-4 sm:p-5 space-y-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="inline-flex items-center gap-2">
              <History className="size-4 text-[var(--ink)]" />
              <h2 className="text-sm font-semibold text-white">历史提交记录</h2>
              {historyItems.length > 0 && (
                <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-white/75 tabular-nums">
                  {historyItems.length}
                </span>
              )}
            </div>
            {canUseApi && (
              <button
                type="button"
                onClick={() => void refetchHistory()}
                className="text-xs text-[var(--text-dim)] hover:text-white cursor-pointer"
              >
                刷新
              </button>
            )}
          </div>

          {!canUseApi ? (
            <p className="text-xs text-[var(--text-dim)]">连接服务并登录后可查看历史反馈记录。</p>
          ) : historyLoading ? (
            <div className="py-4 text-xs text-[var(--text-dim)] inline-flex items-center gap-1.5">
              <Loader2 className="size-3.5 animate-spin" /> 正在读取历史记录…
            </div>
          ) : historyItems.length === 0 ? (
            <p className="text-xs text-[var(--text-dim)] py-2">还没有提交过问题反馈。</p>
          ) : (
            <div className="divide-y divide-white/[0.06]">
              {historyItems.map((it) => (
                <div
                  key={it.report_id}
                  className="py-2.5 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between text-xs"
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded-md bg-white/[0.07] px-1.5 py-0.5 font-mono text-[10.5px] text-[var(--gold)]">
                        {it.report_id}
                      </span>
                      <span className="rounded-full bg-[var(--soft)] px-2 py-0.5 text-[10.5px] text-[var(--ink)]">
                        {it.category || '反馈'}
                      </span>
                      <strong className="truncate text-white font-medium">{it.title || '未命名反馈'}</strong>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-[var(--text-dim)] tabular-nums">
                      <span>{resolveRouteLabel(it.page_route || '/')}</span>
                      <span>{formatShortTime(it.created_at)}</span>
                      <span>日志 {it.matched_log_count ?? 0} 条</span>
                      {(it.screenshot_count ?? 0) > 0 && <span>截图 {it.screenshot_count} 张</span>}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <GlassCapsule
                      size="sm"
                      disabled={loadingReportId === it.report_id}
                      onClick={() => void handleFetchReportDetail(it.report_id, false)}
                    >
                      <FileText className="size-3.5" />
                      <span>查看详情</span>
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      disabled={loadingReportId === it.report_id}
                      onClick={() => void handleFetchReportDetail(it.report_id, true)}
                    >
                      <Download className="size-3.5" />
                      <span>下载日志包</span>
                    </GlassCapsule>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* 单条反馈详情弹窗 */}
        {activeReport && (
          <div
            role="dialog"
            aria-modal="true"
            aria-label={activeReport.title || activeReport.report_id}
            onClick={() => setActiveReport(null)}
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-md p-4"
          >
            <div
              onClick={(e) => e.stopPropagation()}
              className="w-full max-w-2xl max-h-[85vh] flex flex-col rounded-3xl border border-white/15 bg-[#15111E]/95 shadow-2xl overflow-hidden"
            >
              <div className="p-4 border-b border-white/[0.08] flex items-start justify-between gap-3">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="font-mono text-[var(--gold)]">{activeReport.report_id}</span>
                    {activeReport.category && (
                      <span className="rounded-full bg-[var(--soft)] px-2 py-0.5 text-[11px] text-[var(--ink)]">
                        {activeReport.category}
                      </span>
                    )}
                    <span className="text-[var(--text-dim)] tabular-nums">
                      {formatShortTime(activeReport.created_at)}
                    </span>
                  </div>
                  <h3 className="text-base font-bold text-white break-words">
                    {activeReport.title || '反馈详情'}
                  </h3>
                </div>
                <button
                  type="button"
                  aria-label="关闭详情"
                  onClick={() => setActiveReport(null)}
                  className="p-2 rounded-full bg-white/[0.06] hover:bg-white/[0.14] text-white/80 cursor-pointer"
                >
                  <X className="size-4" />
                </button>
              </div>
              <div className="p-4 overflow-y-auto space-y-3 text-xs">
                <pre className="whitespace-pre-wrap break-words rounded-2xl border border-white/[0.08] bg-black/35 p-3.5 text-white/90 font-mono leading-relaxed">
                  {activeReport.markdown || activeReport.user_note || '（无正文内容）'}
                </pre>
                {activeReport.screenshot_data_urls && activeReport.screenshot_data_urls.length > 0 && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {activeReport.screenshot_data_urls.filter((url) => /^data:image\/(png|jpeg|webp|gif);base64,/i.test(url)).map((url, index) => (
                      <img key={index} src={url} alt={`反馈截图 ${index + 1}`} className="w-full rounded-xl" />
                    ))}
                  </div>
                )}
              </div>
              <div className="p-4 border-t border-white/[0.08] flex flex-wrap items-center justify-end gap-2">
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const body = activeReport.markdown || activeReport.user_note || '';
                    const text = `# ${activeReport.title || activeReport.report_id}\n\n${includeLogs ? body : stripDiagnosticBlocks(body)}`;
                    const ok = await copyToClipboard(text);
                    pushToast(ok ? '已复制该条报告内容' : '复制失败', ok ? 'accent' : 'danger');
                  }}
                >
                  <ClipboardCopy className="size-3.5" /> 复制全文
                </GlassCapsule>
                <PrimaryCta
                  size="sm"
                  onClick={() => {
                    downloadJsonFile(
                      activeReport.bundle_filename || `${activeReport.report_id}.json`,
                      reportExport(activeReport, includeLogs),
                    );
                    pushToast('已导出诊断日志包', 'accent');
                  }}
                >
                  <Download className="size-3.5" /> 下载日志包 (.json)
                </PrimaryCta>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

export const FeedbackPage: React.FC = () => {
  const { authUser, transportCfg, bossMode } = useApp();
  const key = JSON.stringify([authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon', transportCfg.serverBase, bossMode]);
  return <FeedbackPageContent key={key} />;
};
