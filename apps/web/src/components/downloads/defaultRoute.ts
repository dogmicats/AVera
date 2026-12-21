import type { DownloadChoices } from '@/api/downloads';

interface ResolvedDefaultRoute {
  provider: string;
  useRoute: boolean;
  selectionRevision?: string;
  serviceName: string;
  folderName: string;
}

export function linkProtocol(uri: string): 'ed2k' | 'magnet' {
  return /^ed2k:/i.test(uri) ? 'ed2k' : 'magnet';
}

export function resolveDefaultDownloadRoute(
  choices: DownloadChoices | undefined,
  uri: string,
): ResolvedDefaultRoute | null {
  if (!choices || !uri) return null;
  const proto = linkProtocol(uri);
  if (choices.restricted) {
    const rule = choices.selection?.routes?.[proto];
    if (!rule || !rule.available || !rule.provider || !choices.selection?.revision) return null;
    return {
      provider: rule.provider,
      useRoute: false,
      selectionRevision: choices.selection.revision,
      serviceName: rule.name || rule.provider,
      folderName: rule.folder || rule.label || '',
    };
  }
  const routeProvider = choices.routes?.[proto];
  if (routeProvider) {
    const svc = choices.services.find(s => s.id === routeProvider);
    if (!svc) return null;
    return {
      provider: svc.id,
      useRoute: true,
      serviceName: svc.name || svc.id,
      folderName: '',
    };
  }
  if (choices.services.length === 1) {
    const sole = choices.services[0];
    return {
      provider: sole.id,
      useRoute: false,
      serviceName: sole.name || sole.id,
      folderName: '',
    };
  }
  return null;
}
