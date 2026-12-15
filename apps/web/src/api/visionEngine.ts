import { transport } from '@/adapters/transport';
import { fetchVisionEngineStatus } from './client';

export type VisionStatus = Awaited<ReturnType<typeof fetchVisionEngineStatus>> & {
  files_ready?: boolean;
  active_tier_label?: string;
  model_source?: 'managed' | 'existing' | '';
  precision?: string;
  reason?: string;
  loaded?: boolean;
  model_mb?: number;
  hardware?: { best_tier_label?: string; tiers?: string[]; reason?: string };
  cpu_faster?: boolean;
  sem_stills?: number;
  linked_sem_stills?: number;
  external_configured?: boolean;
  download?: { downloading: boolean; pct: number; bytes_total: number; error: string };
  error?: string;
  nothing_to_do?: boolean;
  already_running?: boolean;
};

export const getVisionStatus = (): Promise<VisionStatus> => fetchVisionEngineStatus();
export type VisionAction = 'install' | 'stop-download' | 'uninstall' | 'backfill' | 'backfill/stop';

export async function performVisionAction(action: VisionAction, limit?: number) {
  const status = await transport.request<VisionStatus>(`/api/user/vision/engine/${action}`, {
    method: 'POST',
    body: JSON.stringify(limit === undefined ? {} : { limit }),
  });
  return status;
}
