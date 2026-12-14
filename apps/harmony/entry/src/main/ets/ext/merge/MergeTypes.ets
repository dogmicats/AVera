/**
 * 私有扩展 facet_merge：手动合并分类的数据模型与安全解析。
 *
 * 这是**私有**能力（scope=private）：public 导出时整个目录被剔除，
 * 由 tools/release.py 的 MergeBar 桩顶替，公版工程里不存在这些类型。
 */

export interface MergeRef {
  id: number;
  name: string;
  count: number;
}

/** 合并前的现场：影响多少部影片、要改多少份 nfo。 */
export interface MergePreview {
  kind: string;
  target: MergeRef;
  sources: MergeRef[];
  /** 会被并掉的项数 */
  merged: number;
  /** 受影响的影片数 */
  works: number;
  /** 待回写的 nfo 份数 */
  nfoFiles: number;
  /** nfoFiles 是逐份 stat 出来的（true）还是按样本估算的（false） */
  nfoExact: boolean;
  /** 这一类支持 nfo 回写吗（目前只有 tag / series） */
  nfoSupported: boolean;
  nfoSample: string[];
}

/** 合并已提交：返回 nfo 回写任务号。 */
export interface MergeApply {
  jobId: number;
  nfoTotal: number;
  kind: string;
  target: MergeRef;
  sources: MergeRef[];
}

export interface MergeJob {
  id: number;
  kind: string;
  targetName: string;
  status: string;
  total: number;
  done: number;
  skipped: number;
  missing: number;
  failed: number;
  createdAt: string;
  updatedAt: string;
}

export function emptyRef(): MergeRef {
  const r: MergeRef = { id: 0, name: '', count: 0 };
  return r;
}

export function emptyPreview(): MergePreview {
  const p: MergePreview = {
    kind: '', target: emptyRef(), sources: [], merged: 0, works: 0,
    nfoFiles: 0, nfoExact: true, nfoSupported: false, nfoSample: []
  };
  return p;
}

export function emptyJob(): MergeJob {
  const j: MergeJob = {
    id: 0, kind: '', targetName: '', status: '', total: 0, done: 0,
    skipped: 0, missing: 0, failed: 0, createdAt: '', updatedAt: ''
  };
  return j;
}

function str(v: string): string {
  return v === undefined || v === null ? '' : v;
}

function num(v: number): number {
  if (v === undefined || v === null) {
    return 0;
  }
  const x: number = Number(v);
  return isFinite(x) ? x : 0;
}

function safeRef(raw: MergeRef): MergeRef {
  const r: MergeRef = emptyRef();
  if (raw === undefined || raw === null) {
    return r;
  }
  r.id = Math.trunc(num(raw.id));
  r.name = str(raw.name);
  r.count = Math.trunc(num(raw.count));
  return r;
}

function safeRefs(raw: MergeRef[]): MergeRef[] {
  const out: MergeRef[] = [];
  if (raw === undefined || raw === null || !Array.isArray(raw)) {
    return out;
  }
  for (let i = 0; i < raw.length; i++) {
    out.push(safeRef(raw[i]));
  }
  return out;
}

export function safePreview(raw: MergePreview): MergePreview {
  const p: MergePreview = emptyPreview();
  if (raw === undefined || raw === null) {
    return p;
  }
  p.kind = str(raw.kind);
  p.target = safeRef(raw.target);
  p.sources = safeRefs(raw.sources);
  p.merged = Math.trunc(num(raw.merged));
  p.works = Math.trunc(num(raw.works));
  p.nfoFiles = Math.trunc(num(raw.nfoFiles));
  p.nfoExact = raw.nfoExact === true;
  p.nfoSupported = raw.nfoSupported === true;
  p.nfoSample = Array.isArray(raw.nfoSample) ? raw.nfoSample : [];
  return p;
}

export function safeApply(raw: MergeApply): MergeApply {
  const a: MergeApply = {
    jobId: 0, nfoTotal: 0, kind: '', target: emptyRef(), sources: []
  };
  if (raw === undefined || raw === null) {
    return a;
  }
  a.jobId = Math.trunc(num(raw.jobId));
  a.nfoTotal = Math.trunc(num(raw.nfoTotal));
  a.kind = str(raw.kind);
  a.target = safeRef(raw.target);
  a.sources = safeRefs(raw.sources);
  return a;
}

export function safeJob(raw: MergeJob): MergeJob {
  const j: MergeJob = emptyJob();
  if (raw === undefined || raw === null) {
    return j;
  }
  j.id = Math.trunc(num(raw.id));
  j.kind = str(raw.kind);
  j.targetName = str(raw.targetName);
  j.status = str(raw.status);
  j.total = Math.trunc(num(raw.total));
  j.done = Math.trunc(num(raw.done));
  j.skipped = Math.trunc(num(raw.skipped));
  j.missing = Math.trunc(num(raw.missing));
  j.failed = Math.trunc(num(raw.failed));
  j.createdAt = str(raw.createdAt);
  j.updatedAt = str(raw.updatedAt);
  return j;
}
