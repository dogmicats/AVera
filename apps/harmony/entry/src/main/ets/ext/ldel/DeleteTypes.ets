/**
 * 私有扩展 local_delete：单个资源的删除预览 / 结果。
 *
 * 场景是「这部片子在库里挂了多个副本（网盘一份 + 本地一份 / 去重脚本还没跑到），
 * 手动删掉其中某一个」，所以粒度是**一条 media_files**，不是整个条目。
 *
 * 字段名**刻意与服务端 JSON 一致（snake_case）**：ArkUI 这边 `JSON.parse` 出来就是
 * 这个形状，再套一层 camelCase 映射只会多一处能对错的地方
 * （踩过：服务端给 `folders_ok`、客户端读 `foldersOk` → 恒为 0 → 弹层永远是空的）。
 *
 * 解析一律走 safe*：缺字段退回默认值，老服务端（没装扩展）返回 404 时页面
 * 显示「服务端未装扩展」而不是崩在半路。
 */

/** 一个可删的资源（= amane 的一条 media_files）。本地盘与网盘都走这里。 */
export interface DeleteFilePlan {
  file_id: number;
  path: string;           // 容器路径
  name: string;
  size: number;
  library: string;        // 库名
  library_id: number;
  folder: string;         // 所在目录（容器路径）
  folder_host: string;    // 所在目录（NAS 宿主路径，展示优先用它）
  folder_files: number;   // 目录内文件总数
  folder_size: number;    // 目录总字节
  folder_entries: string[];
  exists: boolean;
  kind: string;           // 'local' 本地盘 / 'cloud' 网盘挂载 / '' 不可删
  cloud: boolean;         // kind === 'cloud' 的便利位（服务端已算好）
  file_blocked: string;   // 「只删文件」被拦的原因
  folder_blocked: string; // 「连目录一起删」被拦的原因
}

/** GET /api/user/ldel/{id} 的结果。 */
export interface DeletePlan {
  ok: boolean;
  id: number;
  number: string;
  title: string;
  files: DeleteFilePlan[];
  local_files: number;
  local_folders: number;
  cloud_files: number;
  reason: string;
}

export interface DeleteResultItem {
  path: string;
  files: number;
  size: number;
  error: string;
}

/** POST /api/user/ldel/{id} 的结果。 */
export interface DeleteResult {
  ok: boolean;
  mode: string;
  file_id: number;
  kind: string;
  deleted: DeleteResultItem[];
  freed: number;
  remaining_files: number;
  entry_removed: boolean;
}

export function emptyFilePlan(): DeleteFilePlan {
  return {
    file_id: 0, path: '', name: '', size: 0, library: '', library_id: 0,
    folder: '', folder_host: '', folder_files: 0, folder_size: 0, folder_entries: [],
    exists: false, kind: '', cloud: false, file_blocked: '', folder_blocked: ''
  };
}

export function emptyPlan(): DeletePlan {
  return {
    ok: false, id: 0, number: '', title: '', files: [], local_files: 0,
    local_folders: 0, cloud_files: 0, reason: ''
  };
}

function str(v: string | undefined | null): string {
  return v === undefined || v === null ? '' : v;
}

function num(v: number | undefined | null): number {
  const n: number = v === undefined || v === null ? 0 : v;
  return isNaN(n) || n < 0 ? 0 : n;
}

function safeFilePlan(raw: DeleteFilePlan): DeleteFilePlan {
  const out: DeleteFilePlan = emptyFilePlan();
  out.file_id = num(raw.file_id);
  out.path = str(raw.path);
  out.name = str(raw.name);
  out.size = num(raw.size);
  out.library = str(raw.library);
  out.library_id = num(raw.library_id);
  out.folder = str(raw.folder);
  out.folder_host = str(raw.folder_host);
  out.folder_files = num(raw.folder_files);
  out.folder_size = num(raw.folder_size);
  out.exists = raw.exists === true;
  out.kind = str(raw.kind);
  out.cloud = raw.cloud === true || out.kind === 'cloud';
  out.file_blocked = str(raw.file_blocked);
  out.folder_blocked = str(raw.folder_blocked);
  const list: string[] | undefined = raw.folder_entries;
  if (list !== undefined && list !== null) {
    for (let i = 0; i < list.length; i++) {
      const name: string = str(list[i]);
      if (name.length > 0) {
        out.folder_entries.push(name);
      }
    }
  }
  return out;
}

export function safePlan(raw: DeletePlan): DeletePlan {
  if (raw === undefined || raw === null) {
    return emptyPlan();
  }
  const out: DeletePlan = emptyPlan();
  out.ok = raw.ok === true;
  out.id = num(raw.id);
  out.number = str(raw.number);
  out.title = str(raw.title);
  out.local_files = num(raw.local_files);
  out.local_folders = num(raw.local_folders);
  out.cloud_files = num(raw.cloud_files);
  out.reason = str(raw.reason);
  const files: DeleteFilePlan[] | undefined = raw.files;
  if (files !== undefined && files !== null) {
    for (let i = 0; i < files.length; i++) {
      out.files.push(safeFilePlan(files[i]));
    }
  }
  return out;
}

export function safeResult(raw: DeleteResult): DeleteResult {
  const out: DeleteResult = {
    ok: false, mode: '', file_id: 0, kind: '', deleted: [], freed: 0,
    remaining_files: 0, entry_removed: false
  };
  if (raw === undefined || raw === null) {
    return out;
  }
  out.ok = raw.ok === true;
  out.mode = str(raw.mode);
  out.file_id = num(raw.file_id);
  out.kind = str(raw.kind);
  out.freed = num(raw.freed);
  out.remaining_files = num(raw.remaining_files);
  out.entry_removed = raw.entry_removed === true;
  const list: DeleteResultItem[] | undefined = raw.deleted;
  if (list !== undefined && list !== null) {
    for (let i = 0; i < list.length; i++) {
      const item: DeleteResultItem = list[i];
      out.deleted.push({
        path: str(item.path),
        files: num(item.files),
        size: num(item.size),
        error: str(item.error)
      });
    }
  }
  return out;
}
