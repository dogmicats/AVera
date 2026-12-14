import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  ChevronRight,
  Cloud,
  Folder,
  HardDrive,
  Info,
  Server,
} from 'lucide-react';
import { browseMountedDirsV1, type MountEntryV1 } from '@/api/averaV1';
import { useApp } from '@/state/appStore';

export type ServerEnvironment = 'windows' | 'docker' | 'native' | 'unknown';

export type ServerPathGuideVariant =
  | 'setup_admin'
  | 'empty_admin'
  | 'category_sources'
  | 'migration_local'
  | 'migration_amane'
  | 'migration_jvedio';

export interface LocalDirValidationResult {
  ok: boolean;
  path: string;
  error?: string;
  warning?: string;
}

export interface ServerPathCopy {
  envLabel: string;
  examplePath: string;
  manualPlaceholder: string;
  editPlaceholder: string;
  pickerRootLabel: string;
  pickerRootHint: string;
  pickerEmptyText: string;
  readOnlyMountNotice: string;
  offlineScanToast: string;
  upgradeNote: string;
}

const URL_SCHEME_RE = /^[a-zA-Z]{2,}[a-zA-Z0-9+.-]*:\/\//;
const WIN_DRIVE_PATH_RE = /^[a-zA-Z]:[\\/]/;
const WIN_DRIVE_ANY_RE = /^[a-zA-Z]:(?:[\\/]|$)/;
const WIN_DRIVE_ROOT_RE = /^[a-zA-Z]:[\\/]*$/;
const UNC_PREFIX_RE = /^\\\\/;
const UNC_VALID_RE = /^\\\\[^\\/\s]+\\[^\\/]+/;
const HOST_ADDR_PREFIX_RE = /^\d{1,3}(?:\.\d{1,3}){3}[:\\/]/;

export function getServerEnvironment(capabilities: unknown): ServerEnvironment {
  if (!capabilities || typeof capabilities !== 'object') return 'unknown';
  const features = (capabilities as { features?: unknown }).features;
  if (!features || typeof features !== 'object') return 'unknown';
  const raw = (features as { server_environment?: unknown }).server_environment;
  if (typeof raw !== 'string') return 'unknown';
  const norm = raw.trim().toLowerCase();
  if (norm === 'windows' || norm === 'docker' || norm === 'native') {
    return norm;
  }
  return 'unknown';
}

export function useServerEnvironment(): ServerEnvironment {
  const { capabilities } = useApp();
  return getServerEnvironment(capabilities);
}

export function normalizeLocalDirPath(raw: string): string {
  let s = raw.trim();
  if (s.length >= 2 && s.startsWith('"') && s.endsWith('"')) {
    s = s.slice(1, -1).trim();
  }
  return s;
}

export function isWindowsDriveRoot(rawPath: string): boolean {
  const path = normalizeLocalDirPath(rawPath);
  return WIN_DRIVE_ROOT_RE.test(path);
}

export function validateLocalDirPath(
  rawInput: string,
  env: ServerEnvironment,
): LocalDirValidationResult {
  const path = normalizeLocalDirPath(rawInput);

  if (!path) {
    return {
      ok: false,
      path: '',
      error:
        env === 'windows'
          ? '请先选择或填写文件夹路径（如 D:\\影片 或 \\\\NAS\\影片）。'
          : env === 'docker'
            ? '请先选择或填写容器内目录路径（如 /media/影片）。'
            : '请先选择或填写目录路径。',
    };
  }

  if (env === 'windows') {
    if (URL_SCHEME_RE.test(path)) {
      if (/^smb:\/\//i.test(path)) {
        return {
          ok: false,
          path,
          error: 'Windows 本机服务请使用已授权的 共享目录路径（如 \\\\NAS\\影片），不要填写 smb:// 网址。',
        };
      }
      return {
        ok: false,
        path,
        error: '这里需要填写这台 Windows 的文件夹路径（如 D:\\影片 或 \\\\NAS\\影片），不是网址。',
      };
    }

    if (/^\/(?!\/)/.test(path)) {
      return {
        ok: false,
        path,
        error: '这是 Windows 本机服务。请选择影片文件夹，如 D:\\影片。',
      };
    }

    if (/^[a-zA-Z]:$/.test(path)) {
      return {
        ok: false,
        path,
        error: '盘符后请补全具体影片文件夹路径，例如 D:\\影片。',
      };
    }

    if (UNC_PREFIX_RE.test(path) || path.startsWith('//')) {
      if (!UNC_VALID_RE.test(path.replace(/\//g, '\\'))) {
        return {
          ok: false,
          path,
          error: '共享路径需要包含具体共享文件夹名，例如 \\\\NAS\\影片。',
        };
      }
      return { ok: true, path };
    }

    if (WIN_DRIVE_PATH_RE.test(path)) {
      if (WIN_DRIVE_ROOT_RE.test(path)) {
        return {
          ok: true,
          path,
          warning: '不建议直接添加整个盘符，建议选择盘内的具体影片文件夹（如 D:\\影片），避免整盘扫描。',
        };
      }
      return { ok: true, path };
    }

    return {
      ok: false,
      path,
      error: '请填写完整的 Windows 文件夹路径，例如 D:\\影片、D:/影片 或 \\\\NAS\\影片。',
    };
  }

  if (env === 'docker') {
    if (WIN_DRIVE_ANY_RE.test(path)) {
      return {
        ok: false,
        path,
        error: '请先映射这个文件夹，再填写容器内路径，如 /media/影片。',
      };
    }

    if (path.startsWith('//') || UNC_PREFIX_RE.test(path) || /^smb:\/\//i.test(path) || HOST_ADDR_PREFIX_RE.test(path)) {
      return {
        ok: false,
        path,
        error: '当前是 Docker 服务，不能直接填共享路径或 NAS 宿主机地址。请先映射到容器内，再填写容器内路径（如 /media/影片）。',
      };
    }

    if (URL_SCHEME_RE.test(path)) {
      return {
        ok: false,
        path,
        error: '这里需要填写容器内的目录路径（如 /media/影片），不是网址。如需接入 Emby / Jellyfin 请使用对应入口。',
      };
    }

    if (path.includes('\\')) {
      return {
        ok: false,
        path,
        error: 'Docker 容器内路径请使用正斜杠 /（如 /media/影片），不要使用反斜杠 \\。',
      };
    }

    if (!path.startsWith('/')) {
      return {
        ok: false,
        path,
        error: '当前是 Docker 服务，请填写以 / 开头的容器内路径（如 /media/影片）。',
      };
    }

    return { ok: true, path };
  }

  // native 或无字段：不猜环境、不新增格式限制
  return { ok: true, path };
}

export function getServerPathCopy(env: ServerEnvironment): ServerPathCopy {
  if (env === 'windows') {
    return {
      envLabel: 'Windows 本机服务',
      examplePath: 'D:\\影片',
      manualPlaceholder: '或手动输入文件夹路径，如 D:\\影片 或 \\\\NAS\\影片',
      editPlaceholder: '如 D:\\影片 或 \\\\NAS\\影片',
      pickerRootLabel: '选择盘符进入影片文件夹',
      pickerRootHint: '选好文件夹再添加，避免扫描整个盘。',
      pickerEmptyText: '未发现更多子目录，可在下方输入盘符路径（如 D:\\影片）或已授权的 共享目录（如 \\\\NAS\\影片）。',
      readOnlyMountNotice:
        '当前文件夹处于系统只读或写保护状态——即使取消上方「只读保护」，AVera 也无法移动或清理文件。如需直接在 AVera 内洗版或整理，请先检查 Windows 文件夹权限、磁盘写保护或共享写入权限。',
      offlineScanToast: '无法读取片库，请检查该文件夹是否在线（如外接硬盘或共享路径）及读取权限后重试。',
      upgradeNote: '换版本前从托盘退出旧版，保留整个旧目录。把原来的 data 文件夹拖到未启动过的新版 AVera.exe 上，即可复制原有记录。',
    };
  }

  if (env === 'docker') {
    return {
      envLabel: 'Docker 容器服务',
      examplePath: '/media/影片',
      manualPlaceholder: '或手动输入容器内路径，如 /media/影片',
      editPlaceholder: '如 /media/影片',
      pickerRootLabel: '选择容器内已挂载目录',
      pickerRootHint: '找不到文件夹时，检查 Docker 映射后重试。',
      pickerEmptyText: '未发现更多子目录。请先确认目标目录已在 Docker 中只读映射，或在下方输入容器内路径（如 /media/影片）。',
      readOnlyMountNotice:
        'Docker 容器当前以只读 (:ro) 挂载了此目录——即使取消上方「只读保护」，容器内也无法移动或清理文件。如需直接在 AVera 内洗版或整理，请先将 Docker 挂载配置中的 :ro 改为读写并重启容器。',
      offlineScanToast: '无法读取片库，请检查容器挂载和目录读取权限后重试。',
      upgradeNote: '先备份服务端数据卷，再用新镜像创建容器。保留原来的数据和媒体目录映射。桌面客户端可以单独更新。',
    };
  }

  return {
    envLabel: env === 'native' ? '本机服务' : '',
    examplePath: '/media/影片 或 D:\\影片',
    manualPlaceholder: '或手动输入目录路径，如 /media/影片 或 D:\\影片',
    editPlaceholder: '输入服务端可访问的目录路径',
    pickerRootLabel: '选择服务端可访问目录',
    pickerRootHint: '点右侧箭头可逐层查看子目录，也可在下方直接输入目录路径。',
    pickerEmptyText: '未发现更多子目录，可在下方直接输入目录路径。',
    readOnlyMountNotice:
      '当前目录在服务端处于只读状态——即使取消上方「只读保护」，服务端也无法移动或清理文件。如需直接在 AVera 内洗版或整理，请先确认对应目录或挂载具有写入权限。',
    offlineScanToast: '无法读取片库，请检查目录路径和读取权限后重试。',
    upgradeNote: '升级前请先备份服务端数据，客户端可以单独更新。',
  };
}

function getGuideMessage(variant: ServerPathGuideVariant, env: ServerEnvironment): { badge: string; text: string } {
  if (env === 'windows') {
    switch (variant) {
      case 'setup_admin':
        return {
          badge: 'Windows 本机服务',
          text: '创建账号后选择这台电脑上的影片文件夹。观看记录保存在运行 AVera 的电脑上。',
        };
      case 'empty_admin':
        return {
          badge: 'Windows 本机服务',
          text: '先选盘符，再进入具体文件夹。也可以粘贴共享路径，如 \\\\NAS\\影片。',
        };
      case 'category_sources':
        return {
          badge: 'Windows 本机服务',
          text: '从运行 AVera 的电脑选目录，或粘贴共享路径，如 \\\\NAS\\影片。默认只读。',
        };
      case 'migration_local':
        return {
          badge: 'Windows 本机服务',
          text: '点击浏览目录，或从资源管理器复制文件夹路径，如 D:\\影片。',
        };
      case 'migration_amane':
        return {
          badge: 'Windows 本机服务',
          text: '选择旧版 Amane 的数据目录，如 D:\\Amane\\data。迁入时保留旧库。',
        };
      case 'migration_jvedio':
        return {
          badge: 'Windows 本机服务',
          text: '从当前设备选择 Jvedio 数据库文件预检。以后接入影片目录时按番号关联。',
        };
    }
  }

  if (env === 'docker') {
    switch (variant) {
      case 'setup_admin':
        return {
          badge: 'Docker 容器服务',
          text: '账号和记录留在容器的数据目录。创建账号后可接入已映射的影片文件夹。',
        };
      case 'empty_admin':
        return {
          badge: 'Docker 容器服务',
          text: '把影片目录只读映射到容器，再选择映射后的目录。',
        };
      case 'category_sources':
        return {
          badge: 'Docker 容器服务',
          text: '先只读映射，再选容器里的目录，如 /media/影片。请勿填写宿主机路径。',
        };
      case 'migration_local':
        return {
          badge: 'Docker 容器服务',
          text: '选择映射后的容器内目录，如 /media/影片。媒体目录建议只读挂载。',
        };
      case 'migration_amane':
        return {
          badge: 'Docker 容器服务',
          text: '请把旧数据只读映射到容器。映射到 /legacy/amane-data 后可留空自动查找。',
        };
      case 'migration_jvedio':
        return {
          badge: 'Docker 容器服务',
          text: '从当前设备选择 Jvedio 数据库文件预检。以后接入容器内的影片目录时按番号关联。',
        };
    }
  }

  switch (variant) {
    case 'setup_admin':
      return {
        badge: env === 'native' ? '本机服务' : '',
        text: '创建管理员账号后可接入影片目录，或迁入已有片库。',
      };
    case 'empty_admin':
      return {
        badge: env === 'native' ? '本机服务' : '',
        text: '可迁入原有片库，也可以直接接入服务能访问的文件夹。',
      };
    case 'category_sources':
      return {
        badge: env === 'native' ? '本机服务' : '',
        text: '选择服务端可访问的影片文件夹，默认只读。',
      };
    case 'migration_local':
      return {
        badge: env === 'native' ? '本机服务' : '',
        text: '填写服务端能读取的目录，或点击浏览目录逐层选择。',
      };
    case 'migration_amane':
      return {
        badge: env === 'native' ? '本机服务' : '',
        text: '填写服务端能读取的旧版 Amane 数据目录。迁入时保留原数据。',
      };
    case 'migration_jvedio':
      return {
        badge: env === 'native' ? '本机服务' : '',
        text: '从当前设备选择 Jvedio 数据库文件预检，以后接入影片目录时按番号关联。',
      };
  }
}

export const ServerPathGuide: React.FC<{
  variant: ServerPathGuideVariant;
  env?: ServerEnvironment;
  compact?: boolean;
  className?: string;
}> = ({ variant, env, compact = false, className = '' }) => {
  const detectedEnv = useServerEnvironment();
  const effectiveEnv = env ?? detectedEnv;
  const { badge, text } = getGuideMessage(variant, effectiveEnv);

  return (
    <div
      className={[
        'rounded-xl border border-[var(--stroke)] bg-white/[0.03] text-[var(--text-dim)] leading-relaxed flex flex-wrap items-start gap-2',
        compact ? 'px-3 py-2 text-[11px]' : 'px-3.5 py-2.5 text-xs',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <div className="flex items-center gap-1.5 shrink-0 pt-0.5">
        {effectiveEnv === 'windows' ? (
          <HardDrive className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
        ) : effectiveEnv === 'docker' ? (
          <Server className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
        ) : (
          <Info className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
        )}
        {badge ? (
          <span className="px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)] text-[10px] font-semibold whitespace-nowrap">
            {badge}
          </span>
        ) : null}
      </div>
      <p className="min-w-0 flex-1 break-words">{text}</p>
    </div>
  );
};

export const ServerDirBrowser: React.FC<{
  env?: ServerEnvironment;
  onSelect: (path: string) => void;
  selectLabel?: string;
  className?: string;
}> = ({ env, onSelect, selectLabel = '选择', className = '' }) => {
  const detectedEnv = useServerEnvironment();
  const effectiveEnv = env ?? detectedEnv;
  const copy = getServerPathCopy(effectiveEnv);
  const [browsePath, setBrowsePath] = useState('');

  const { data: mountsResp, isFetching: mountsLoading } = useQuery({
    queryKey: ['v1-browse-mounts', browsePath],
    queryFn: () => browseMountedDirsV1(browsePath),
  });

  const entries: MountEntryV1[] = mountsResp?.entries ?? [];
  const canSelectCurrent =
    Boolean(browsePath) && !(effectiveEnv === 'windows' && isWindowsDriveRoot(browsePath));

  return (
    <div
      className={[
        'p-3 rounded-xl bg-black/40 border border-[var(--stroke-hi)] space-y-2 text-xs',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-[11px] text-[var(--text-dim)] min-w-0 break-all">
          {browsePath ? `当前目录：${browsePath}` : copy.pickerRootLabel}
        </span>
        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {canSelectCurrent ? (
            <button
              type="button"
              onClick={() => onSelect(browsePath)}
              className="px-2 py-0.5 rounded-md bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-semibold cursor-pointer whitespace-nowrap"
            >
              {selectLabel}当前目录
            </button>
          ) : null}
          {browsePath ? (
            <button
              type="button"
              onClick={() => setBrowsePath(mountsResp?.parent_path || '')}
              className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer whitespace-nowrap"
            >
              返回上级
            </button>
          ) : null}
        </div>
      </div>

      {!browsePath ? (
        <div className="text-[11px] text-[var(--text-faint)] leading-relaxed break-words">
          {copy.pickerRootHint}
        </div>
      ) : null}

      {mountsLoading ? (
        <div className="py-3 text-center text-[11px] text-[var(--text-faint)]">读取目录中…</div>
      ) : entries.length > 0 ? (
        <div className="max-h-48 overflow-y-auto space-y-1 pr-1">
          {entries.map((ent) => {
            const isWinDrive = effectiveEnv === 'windows' && isWindowsDriveRoot(ent.path);
            return (
              <div
                key={ent.path}
                className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] transition-colors"
              >
                <button
                  type="button"
                  onClick={() => (isWinDrive ? setBrowsePath(ent.path) : onSelect(ent.path))}
                  className="flex items-center gap-2 min-w-0 flex-1 text-left cursor-pointer"
                >
                  {ent.is_cloud_hint ? (
                    <Cloud className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                  ) : isWinDrive ? (
                    <HardDrive className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                  ) : (
                    <Folder className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                  )}
                  <span className="text-white font-medium truncate">{ent.name}</span>
                  <span className="text-[10px] text-[var(--text-faint)] font-mono truncate hidden sm:inline">
                    {ent.path}
                  </span>
                </button>
                <div className="flex items-center gap-1 shrink-0">
                  {isWinDrive ? (
                    <button
                      type="button"
                      onClick={() => setBrowsePath(ent.path)}
                      className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-md bg-[var(--soft)] text-[var(--ink)] text-[11px] font-medium cursor-pointer whitespace-nowrap"
                    >
                      进入 <ChevronRight className="w-3 h-3" />
                    </button>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => onSelect(ent.path)}
                        className="px-2 py-0.5 rounded-md bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-semibold cursor-pointer whitespace-nowrap"
                      >
                        {selectLabel}
                      </button>
                      <button
                        type="button"
                        title="查看子文件夹"
                        onClick={() => setBrowsePath(ent.path)}
                        className="p-1 rounded-md text-[var(--text-dim)] hover:text-white hover:bg-white/[0.08] cursor-pointer"
                      >
                        <ChevronRight className="w-3.5 h-3.5" />
                      </button>
                    </>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="text-[11px] text-[var(--text-faint)] py-1 leading-relaxed break-words">
          {copy.pickerEmptyText}
        </div>
      )}
    </div>
  );
};
