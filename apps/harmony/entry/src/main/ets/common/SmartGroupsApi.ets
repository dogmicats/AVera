import { httpDelete, httpGet, httpPost, httpPut } from './Http';
import { Store } from './Store';

export interface SmartGroupItem {
  group_key: string;
  icon: string;
  name: string;
  pinned?: boolean;
  visibility_mode?: string;
  item_count: number;
  preview_posters?: string[];
}

interface SmartGroupsResp {
  items?: SmartGroupItem[];
  total?: number;
}

export interface SmartGroupCreateBody {
  name: string;
  icon: string;
  pinned: boolean;
  visibility_mode: string;
  default_sort: string;
  filter: Record<string, Object>;
}

export interface SmartGroupUpdateBody {
  name?: string;
  pinned?: boolean;
  visibility_mode?: string;
}

interface SmartGroupCreateResp {
  ok?: boolean;
  group?: SmartGroupItem;
  detail?: string;
}

export async function fetchSmartGroups(): Promise<SmartGroupItem[]> {
  try {
    const raw: string = await httpGet(
      `${Store.I.user}/api/v1/groups?include_previews=false`,
      Store.I.token
    );
    const parsed: SmartGroupsResp = JSON.parse(raw) as SmartGroupsResp;
    if (parsed !== undefined && parsed !== null && Array.isArray(parsed.items)) {
      return parsed.items;
    }
    return [];
  } catch (_err) {
    return [];
  }
}

export async function createSmartGroup(body: SmartGroupCreateBody): Promise<SmartGroupItem | undefined> {
  const raw: string = await httpPost(
    `${Store.I.user}/api/v1/groups`,
    Store.I.token,
    JSON.stringify(body)
  );
  const parsed: SmartGroupCreateResp = JSON.parse(raw) as SmartGroupCreateResp;
  if (parsed !== undefined && parsed !== null && parsed.group !== undefined) {
    return parsed.group;
  }
  return undefined;
}

export async function updateSmartGroup(groupKey: string, body: SmartGroupUpdateBody): Promise<boolean> {
  try {
    await httpPut(
      `${Store.I.user}/api/v1/groups/${encodeURIComponent(groupKey)}`,
      Store.I.token,
      JSON.stringify(body)
    );
    return true;
  } catch (_err) {
    return false;
  }
}

export async function deleteSmartGroup(groupKey: string): Promise<boolean> {
  try {
    await httpDelete(
      `${Store.I.user}/api/v1/groups/${encodeURIComponent(groupKey)}`,
      Store.I.token
    );
    return true;
  } catch (_err) {
    return false;
  }
}
