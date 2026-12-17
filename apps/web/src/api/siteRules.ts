import { transport } from '@/adapters/transport';

type Origin = { id: string; name: string; version: number; origin: string; uses: string[];
  author: string; note: string; fingerprint: string; base: string };
export interface SiteRule extends Origin {
  can_unpin: boolean; bundled: boolean; builtin_origin: string; installed: boolean; paused: boolean; changed_at: string; can_rollback: boolean;
  previous_origin: string; previous_version: number; declared_origin: string; custom_origin: boolean;
  approved_covers?: string[];
}
export interface RuleOffer extends Origin {
  digest: string; known: boolean; from_version: number; from_origin: string; changes: string[];
  via: string; checked: boolean; message: string; probe: string; routes: Record<string, string>; markers: Record<string, string>;
}
export interface RuleChannel { id: string; fingerprint: string; author: string; host: string }
export interface RuleState {
  items: SiteRule[]; pending: RuleOffer[]; feeds: RuleChannel[]; offers: RuleChannel[];
  checked_at: string; checking: boolean; issues: string[]; message: string;
  trial?: { id: string; base: string; origin: string; message: string; receipt: string };
  cover_trial?: { id: string; base: string; receipt: string; candidates: { origin: string; count: number }[] };
}
export type RuleAction = 'test' | 'dismiss' | 'apply' | 'pause' | 'resume' | 'reset' | 'unpin' | 'rollback' | 'clear-address';
export type RuleRequest =
  | { kind: 'decide'; data: { action: RuleAction; site: string; base: string; fingerprint?: string; digest?: string } }
  | { kind: 'subscription'; data: { id: string; fingerprint: string; follow: boolean } }
  | { kind: 'address'; data: { site: string; base: string; origin: string; receipt?: string } }
  | { kind: 'covers'; data: { site: string; base: string; action: 'scan' | 'allow' | 'remove'; origins?: string[]; receipt?: string } }
  | { kind: 'check'; data: { address?: string; content?: string } }
  | { kind: 'read' };

export async function siteRequest(input: RuleRequest, signal: AbortSignal) {
  const base = '/api/v1/site-rules';
  const response = await transport.request<RuleState>(input.kind === 'read' ? base : base + '/' + input.kind,
    input.kind === 'read' ? { signal } : { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input.data), signal });
  if (![response?.items, response?.pending, response?.feeds, response?.issues, response?.offers].every(Array.isArray)) {
    throw new Error('暂时读不到站点信息');
  }
  return response;
}
