import { transport } from '@/adapters/transport';

export type PortraitTaskState =
  | 'idle'
  | 'pending'
  | 'running'
  | 'paused'
  | 'stopped'
  | 'changed'
  | 'miss'
  | 'error'
  | 'full'
  | 'ready';

export type PortraitTaskAction = 'pause' | 'resume' | 'stop';

export type PortraitTaskReason =
  | 'cached'
  | 'generated'
  | 'changed'
  | 'permission'
  | 'storage'
  | 'no_reference'
  | 'no_files'
  | 'no_motion'
  | 'no_frames'
  | 'no_match'
  | 'exhausted'
  | 'ffmpeg_missing'
  | 'detector_unavailable'
  | 'gone'
  | '';

export interface PortraitTaskAnalysis {
  frame_new?: number;
  frame_reused?: number;
  preview_new?: number;
  preview_reused?: number;
  stills?: number;
  sheets?: number;
  prioritized?: number;
  uncached?: number;
  preview_missing?: number;
  absent?: number;
  unclear?: number;
  identity?: number;
  group?: number;
  unstable?: number;
}

export interface PortraitTask {
  ok: boolean;
  state: PortraitTaskState;
  message: string;
  actor_id?: number;
  updated?: number;
  auto?: boolean;
  checked?: number;
  frames?: number;
  reason?: PortraitTaskReason;
  analysis?: PortraitTaskAnalysis;
}

export async function getPortraitTask(id: number): Promise<PortraitTask> {
  if (transport.isDemoMode?.()) {
    return { ok: true, state: 'idle', message: '', actor_id: id };
  }
  return transport.request<PortraitTask>(`/api/user/actors/${id}/live-portrait/task`, {
    method: 'GET',
  });
}

export async function startPortraitTask(
  id: number,
  regenerate = false,
): Promise<PortraitTask> {
  if (transport.isDemoMode?.()) {
    return {
      ok: false,
      state: 'idle',
      message: '演示模式暂不支持后台生成动态肖像',
      actor_id: id,
    };
  }
  return transport.request<PortraitTask>(`/api/user/actors/${id}/live-portrait`, {
    method: 'POST',
    body: JSON.stringify({ background: true, regenerate }),
  });
}

export async function controlPortraitTask(
  id: number,
  action: PortraitTaskAction,
): Promise<PortraitTask> {
  if (transport.isDemoMode?.()) {
    return {
      ok: false,
      state: 'idle',
      message: '演示模式暂不支持操作动态肖像任务',
      actor_id: id,
    };
  }
  return transport.request<PortraitTask>(`/api/user/actors/${id}/live-portrait/task`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  });
}

export type WarmupLaneKey = 'covers' | 'portraits' | 'photos' | 'creators' | 'vision';

export type ChapterWarmMode = 'on_demand' | 'new_only' | 'backfill';

export interface WarmupCoversLane {
  paused: boolean;
  running?: boolean;
  done?: number;
  failed?: boolean;
  updated?: number;
}

export interface WarmupPortraitsLane {
  paused: boolean;
  failed?: boolean;
  updated?: number;
}

export interface WarmupPhotosLane {
  paused: boolean;
  running?: boolean;
  done?: number;
  total?: number;
  failed?: boolean;
  updated?: number;
}

export interface WarmupCreatorsLane {
  paused: boolean;
  pending: number;
}

export interface WarmupVisionLane {
  paused: boolean;
  running: boolean;
  automatic: boolean;
  done: number;
  total: number;
}

export interface WarmupLanes {
  covers: WarmupCoversLane;
  portraits: WarmupPortraitsLane;
  photos: WarmupPhotosLane;
  creators: WarmupCreatorsLane;
  vision: WarmupVisionLane;
}

export type WarmupPortraitJob = Omit<PortraitTask, 'ok'> & {
  name: string;
};

export interface WarmupChaptersStatus {
  warm_mode: ChapterWarmMode;
  offpeak_only: boolean;
}

export interface WarmupStatus {
  ok: boolean;
  scheduled: boolean;
  lanes: WarmupLanes;
  jobs: WarmupPortraitJob[];
  chapters: WarmupChaptersStatus;
}

function createDemoWarmupStatus(ok: boolean): WarmupStatus {
  return {
    ok,
    scheduled: false,
    lanes: {
      covers: { paused: false, running: false, done: 0, failed: false },
      portraits: { paused: false, failed: false },
      photos: { paused: false, running: false, done: 0, total: 0, failed: false },
      creators: { paused: false, pending: 0 },
      vision: { paused: false, running: false, automatic: false, done: 0, total: 0 },
    },
    jobs: [],
    chapters: {
      warm_mode: 'on_demand',
      offpeak_only: true,
    },
  };
}

export async function getWarmupStatus(): Promise<WarmupStatus> {
  if (transport.isDemoMode?.()) {
    return createDemoWarmupStatus(true);
  }
  return transport.request<WarmupStatus>('/api/user/warmup', {
    method: 'GET',
  });
}

export async function setWarmupLanePaused(
  lane: WarmupLaneKey,
  paused: boolean,
): Promise<WarmupStatus> {
  if (transport.isDemoMode?.()) {
    return createDemoWarmupStatus(false);
  }
  return transport.request<WarmupStatus>('/api/user/warmup', {
    method: 'POST',
    body: JSON.stringify({ lane, paused }),
  });
}
