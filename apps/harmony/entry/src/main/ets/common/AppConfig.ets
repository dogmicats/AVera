/**
 * AVera 单轨运行配置与服务端能力发现（取代旧版双轨 BuildConfig.ets）。PolyForm Noncommercial 1.0.0 仅适用于 AVera 自有代码，第三方各循原许可。
 *
 * - 零内置凭据、零内网硬编码地址：由用户通过扫码登录或在连接设置中填入服务器地址；
 * - 全部扩展/能力开关由 `GET /api/v1/capabilities` 动态驱动，服务端未启用则自动隐藏入口。
 */

export interface CapabilityPluginInfo {
  id: string;
  name: string;
  enabled: boolean;
  slots: string[];
  tags: string[];
}

export class AppConfig {
  static readonly CHANNEL: string = 'open';
  static readonly APP_VERSION: string = '0.4.0-m4';
  static readonly MIN_SERVER: string = '0.3.5';
  static readonly DEFAULT_AMANE: string = '';
  static readonly DEFAULT_USER: string = '';
  static readonly DEFAULT_WAN: string = '';
  static readonly DEFAULT_TOKEN: string = '';
  static readonly BUILD_TIME: string = '2026-12-09';

  // 核心模块能力开关（默认全开；可通过 /api/v1/capabilities 动态调整）
  static ENABLE_ACTORS: boolean = true;
  static ENABLE_FACETS: boolean = true;
  static ENABLE_SUBTITLES: boolean = true;
  static ENABLE_GACHA: boolean = true;
  static ENABLE_HIGHLIGHTS: boolean = true;
  static ENABLE_COLLECTIONS: boolean = true;
  static ENABLE_RATINGS: boolean = true;
  static ENABLE_WATCHLATER: boolean = true;
  static ENABLE_FACET_MERGE: boolean = true;

  // AVera V1.0 能力开关（由 /api/v1/capabilities 动态同步）
  /** 预告片入口：遵守冻结契约 trailers_enabled_default = false，仅服务端显式开启时显示。 */
  static ENABLE_TRAILERS: boolean = false;
  static ENABLE_CARETAKER: boolean = true;
  static ENABLE_SUBSCRIPTION_POOL: boolean = true;
  static ENABLE_AI_EXPERIENCE: boolean = true;

  // 插件能力（默认关闭，发现服务端插件槽位后动态开启，绝不硬编码私有通道）
  static ENABLE_INGEST: boolean = false;
  static ENABLE_OK: boolean = false;
  static ENABLE_LOCAL_DELETE: boolean = false;
  /** pending_pick 支持的标签列表：完全由 capabilities.plugins 下发，零硬编码中文标签名。 */
  static PENDING_PICK_TAGS: string[] = [];
  static SERVER_VERSION: string = '';
  static SETUP_REQUIRED: boolean = false;
  static PLUGINS: CapabilityPluginInfo[] = [];

  static hasPendingPickTag(tagName: string): boolean {
    if (tagName.length === 0 || AppConfig.PENDING_PICK_TAGS.length === 0) {
      return false;
    }
    return AppConfig.PENDING_PICK_TAGS.indexOf(tagName) >= 0;
  }

  static hasPlugin(pluginId: string): boolean {
    for (let i = 0; i < AppConfig.PLUGINS.length; i++) {
      if (AppConfig.PLUGINS[i].id === pluginId && AppConfig.PLUGINS[i].enabled) {
        return true;
      }
    }
    return false;
  }

  static applyCapabilities(raw: Record<string, Object>): void {
    const ver: Object | undefined = raw['version'];
    if (typeof ver === 'string') {
      AppConfig.SERVER_VERSION = ver;
    }
    const setupReq: Object | undefined = raw['setup_required'];
    if (typeof setupReq === 'boolean') {
      AppConfig.SETUP_REQUIRED = setupReq;
    }

    const featuresObj: Object | undefined = raw['features'];
    if (featuresObj !== undefined && featuresObj !== null && typeof featuresObj === 'object') {
      const features = featuresObj as Record<string, Object>;
      const trailersObj: Object | undefined = features['trailers'];
      if (trailersObj !== undefined && trailersObj !== null && typeof trailersObj === 'object') {
        const enabledVal: Object | undefined = (trailersObj as Record<string, Object>)['enabled'];
        AppConfig.ENABLE_TRAILERS = enabledVal === true;
      } else {
        AppConfig.ENABLE_TRAILERS = false;
      }
      const caretakerVal: Object | undefined = features['caretaker_sla_watchdog'];
      if (typeof caretakerVal === 'boolean') {
        AppConfig.ENABLE_CARETAKER = caretakerVal;
      }
      const poolVal: Object | undefined = features['subscription_pool'];
      if (typeof poolVal === 'boolean') {
        AppConfig.ENABLE_SUBSCRIPTION_POOL = poolVal;
      }
      const aiVal: Object | undefined = features['ai_experience'];
      if (typeof aiVal === 'boolean') {
        AppConfig.ENABLE_AI_EXPERIENCE = aiVal;
      }
    }

    // 解析插件能力列表（同时支持数组或按槽位分组对象）
    const parsedPlugins: CapabilityPluginInfo[] = [];
    const pickTags: string[] = [];
    let ingestOn: boolean = false;
    let okOn: boolean = false;
    let localDelOn: boolean = false;

    const pluginsRaw: Object | undefined = raw['plugins'];
    if (Array.isArray(pluginsRaw)) {
      const arr = pluginsRaw as Object[];
      for (let i = 0; i < arr.length; i++) {
        const entry = arr[i];
        if (entry === undefined || entry === null || typeof entry !== 'object') {
          continue;
        }
        const rec = entry as Record<string, Object>;
        const id: string = typeof rec['id'] === 'string' ? rec['id'] as string : '';
        const name: string = typeof rec['name'] === 'string' ? rec['name'] as string : id;
        const enabled: boolean = rec['enabled'] !== false;
        const slots: string[] = [];
        const rawSlots = rec['slots'];
        if (Array.isArray(rawSlots)) {
          for (let j = 0; j < rawSlots.length; j++) {
            if (typeof rawSlots[j] === 'string') {
              slots.push(rawSlots[j] as string);
            }
          }
        }
        const tags: string[] = [];
        const rawTags = rec['tags'];
        if (Array.isArray(rawTags)) {
          for (let j = 0; j < rawTags.length; j++) {
            if (typeof rawTags[j] === 'string') {
              tags.push(rawTags[j] as string);
            }
          }
        }
        parsedPlugins.push({ id, name, enabled, slots, tags });
        if (enabled) {
          if (id === 'ingest' || id === 'pending_pick' || slots.indexOf('ingest_pipeline') >= 0) {
            ingestOn = true;
            for (let j = 0; j < tags.length; j++) {
              if (pickTags.indexOf(tags[j]) < 0) {
                pickTags.push(tags[j]);
              }
            }
          }
          if (id === 'ok' || id === 'ok_manager') {
            okOn = true;
          }
          if (id === 'local_delete' || id === 'quality_clean') {
            localDelOn = true;
          }
        }
      }
    } else if (pluginsRaw !== undefined && pluginsRaw !== null && typeof pluginsRaw === 'object') {
      const rec = pluginsRaw as Record<string, Object>;
      const listObj: Object | undefined = rec['items'] !== undefined ? rec['items'] : rec['loaded'];
      if (Array.isArray(listObj)) {
        const arr = listObj as Object[];
        for (let i = 0; i < arr.length; i++) {
          const item = arr[i];
          if (typeof item === 'string') {
            parsedPlugins.push({ id: item, name: item, enabled: true, slots: [], tags: [] });
            if (item === 'ingest' || item === 'pending_pick') {
              ingestOn = true;
            } else if (item === 'ok') {
              okOn = true;
            } else if (item === 'local_delete') {
              localDelOn = true;
            }
          } else if (item !== undefined && item !== null && typeof item === 'object') {
            const pRec = item as Record<string, Object>;
            const id: string = typeof pRec['id'] === 'string' ? pRec['id'] as string : '';
            const enabled: boolean = pRec['enabled'] !== false;
            const tags: string[] = [];
            if (Array.isArray(pRec['tags'])) {
              const tArr = pRec['tags'] as Object[];
              for (let j = 0; j < tArr.length; j++) {
                if (typeof tArr[j] === 'string') {
                  tags.push(tArr[j] as string);
                }
              }
            }
            parsedPlugins.push({
              id,
              name: typeof pRec['name'] === 'string' ? pRec['name'] as string : id,
              enabled,
              slots: [],
              tags
            });
            if (enabled) {
              if (id === 'ingest' || id === 'pending_pick') {
                ingestOn = true;
                for (let j = 0; j < tags.length; j++) {
                  if (pickTags.indexOf(tags[j]) < 0) {
                    pickTags.push(tags[j]);
                  }
                }
              } else if (id === 'ok') {
                okOn = true;
              } else if (id === 'local_delete') {
                localDelOn = true;
              }
            }
          }
        }
      }
    }

    AppConfig.PLUGINS = parsedPlugins;
    AppConfig.ENABLE_INGEST = ingestOn;
    AppConfig.ENABLE_OK = okOn;
    AppConfig.ENABLE_LOCAL_DELETE = localDelOn;
    AppConfig.PENDING_PICK_TAGS = pickTags;
  }
}
