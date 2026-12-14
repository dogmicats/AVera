import { connection, http, socket } from '@kit.NetworkKit';
import { util } from '@kit.ArkTS';
import { BusinessError } from '@kit.BasicServicesKit';

/**
 * Emby 级零配置局域网自动发现（DESIGN_CLIENTS_PARITY.md §4.3.1）。
 *
 * 三路协同秒搜（兼顾 NAS host 模式、Docker bridge 模式与开发期 hdc rport）：
 *  1. UDP 8781 三轮错峰广播（0ms / 300ms / 800ms），同时打 `255.255.255.255` + 当前子网定向广播；
 *  2. 立即并发探测本地回环 `127.0.0.1:8780`（开发/rport）与已存局域网历史地址；
 *  3. 若 400ms 后尚未发现目标（或主动触发深度扫描），自动走 `/24` 子网并发 HTTP `:8780/api/v1/discover` 兜底。
 *
 * 严格隐私与安全护栏：
 *  - 仅识别 `service === 'AVera'` 的零登录脱敏负载；
 *  - 支持按永久 `server_id` 换 IP 自愈，绝不覆写用户已配置的外网地址。
 */

export const DISCOVERY_MAGIC: string = 'AVERA_DISCOVER_V1';
export const DISCOVERY_UDP_PORT: number = 8781;
export const DEFAULT_HTTP_PORT: number = 8780;

export interface DiscoveredServer {
  server_id: string;
  server_name: string;
  version: string;
  port: number;
  url: string;
  ip: string;
  sandbox_mode: boolean;
  setup_required: boolean;
  wan_url: string;
  via: string; // 'udp' | 'http' | 'loopback'
  latency_ms: number;
}

export interface LocalSubnetInfo {
  ip: string;
  prefix24: string;
  broadcastIp: string;
}

function asStr(v: Object | undefined): string {
  return typeof v === 'string' ? v : '';
}

function asNum(v: Object | undefined, fallback: number = 0): number {
  if (typeof v === 'number' && isFinite(v)) {
    return v;
  }
  return fallback;
}

function asBool(v: Object | undefined): boolean {
  return v === true || v === 1;
}

function isPrivateIpv4(ip: string): boolean {
  const parts: string[] = ip.split('.');
  if (parts.length !== 4) {
    return false;
  }
  const a: number = Number(parts[0]);
  const b: number = Number(parts[1]);
  const c: number = Number(parts[2]);
  const d: number = Number(parts[3]);
  if (!isFinite(a) || !isFinite(b) || !isFinite(c) || !isFinite(d)) {
    return false;
  }
  if (a === 10) {
    return true;
  }
  if (a === 172 && b >= 16 && b <= 31) {
    return true;
  }
  if (a === 192 && b === 168) {
    return true;
  }
  return false;
}

/** 读取本机当前活动网络的 IPv4 与 `/24` 子网定向广播地址。 */
export function detectLocalSubnet(): LocalSubnetInfo | undefined {
  try {
    const netHandle: connection.NetHandle = connection.getDefaultNetSync();
    if (netHandle === undefined || netHandle === null || netHandle.netId === 0) {
      return undefined;
    }
    const props: connection.ConnectionProperties = connection.getConnectionPropertiesSync(netHandle);
    if (props === undefined || props === null || !Array.isArray(props.linkAddresses)) {
      return undefined;
    }
    for (let i = 0; i < props.linkAddresses.length; i++) {
      const addrObj: connection.LinkAddress = props.linkAddresses[i];
      const ip: string = addrObj?.address?.address ?? '';
      if (isPrivateIpv4(ip)) {
        const seg: string[] = ip.split('.');
        const prefix24: string = `${seg[0]}.${seg[1]}.${seg[2]}`;
        return {
          ip,
          prefix24,
          broadcastIp: `${prefix24}.255`
        };
      }
    }
  } catch (err) {
    const e = err as BusinessError;
    console.info(`[avera] detectLocalSubnet: ${e.code} ${e.message}`);
  }
  return undefined;
}

function parseDiscoverJson(
  text: string,
  senderIp: string,
  via: string,
  latencyMs: number,
  fallbackPort: number = DEFAULT_HTTP_PORT
): DiscoveredServer | undefined {
  try {
    const raw = JSON.parse(text) as Record<string, Object>;
    if (raw === undefined || raw === null || asStr(raw['service']) !== 'AVera') {
      return undefined;
    }
    const port: number = asNum(raw['port'], fallbackPort) || fallbackPort;
    const adv: string = asStr(raw['advertise_url']).trim().replace(/\/+$/, '');
    const url: string = adv.length > 0 ? adv : `http://${senderIp}:${port}`;
    const sid: string = asStr(raw['server_id']).trim() || `${senderIp}:${port}`;
    const name: string = asStr(raw['server_name']).trim() || `AVera (${senderIp})`;
    return {
      server_id: sid,
      server_name: name,
      version: asStr(raw['version']),
      port,
      url,
      ip: senderIp,
      sandbox_mode: asBool(raw['sandbox_mode']),
      setup_required: asBool(raw['setup_required']),
      wan_url: asStr(raw['wan_url']).trim().replace(/\/+$/, ''),
      via,
      latency_ms: Math.max(1, Math.round(latencyMs))
    };
  } catch (_ignored) {
    return undefined;
  }
}

/** 对单个 URL 发起零登录 `/api/v1/discover` 探活。 */
export function probeHttpDiscover(
  baseUrl: string,
  timeoutMs: number = 650,
  via: string = 'http'
): Promise<DiscoveredServer | undefined> {
  return new Promise<DiscoveredServer | undefined>((resolve: (s: DiscoveredServer | undefined) => void) => {
    const clean: string = baseUrl.trim().replace(/\/+$/, '');
    if (clean.length === 0) {
      resolve(undefined);
      return;
    }
    const req: http.HttpRequest = http.createHttp();
    const t0: number = Date.now();
    let done: boolean = false;
    const finish = (srv: DiscoveredServer | undefined): void => {
      if (done) {
        return;
      }
      done = true;
      try {
        req.destroy();
      } catch (_ignored) {
        // ignore
      }
      resolve(srv);
    };
    const timer: number = setTimeout(() => {
      finish(undefined);
    }, timeoutMs + 80);

    // 提取 host 用于默认 URL 兜底
    const noScheme: string = clean.replace(/^https?:\/\//i, '');
    const hostPort: string = noScheme.split('/')[0];
    const colonIdx: number = hostPort.indexOf(':');
    const host: string = colonIdx >= 0 ? hostPort.substring(0, colonIdx) : hostPort;
    const port: number = colonIdx >= 0 ? (Number(hostPort.substring(colonIdx + 1)) || DEFAULT_HTTP_PORT) : DEFAULT_HTTP_PORT;

    req.request(`${clean}/api/v1/discover`, {
      method: http.RequestMethod.GET,
      connectTimeout: timeoutMs,
      readTimeout: timeoutMs,
      usingCache: false,
      expectDataType: http.HttpDataType.STRING
    }).then((resp: http.HttpResponse) => {
      clearTimeout(timer);
      if (resp.responseCode === 200 && typeof resp.result === 'string') {
        const parsed: DiscoveredServer | undefined = parseDiscoverJson(
          resp.result as string,
          host,
          via,
          Date.now() - t0,
          port
        );
        if (parsed !== undefined) {
          // 保留可达的真实探测地址（避免 Docker bridge advertise_url 为空或 loopback 场景错位）
          if (host === '127.0.0.1') {
            parsed.url = clean;
            parsed.via = 'loopback';
          }
          finish(parsed);
          return;
        }
      }
      finish(undefined);
    }).catch((_err: BusinessError) => {
      clearTimeout(timer);
      finish(undefined);
    });
  });
}

function decodeUtf8(buf: ArrayBuffer): string {
  try {
    const decoder = util.TextDecoder.create('utf-8', { ignoreBOM: true });
    return decoder.decodeToString(new Uint8Array(buf));
  } catch (_ignored) {
    const view: Uint8Array = new Uint8Array(buf);
    let out: string = '';
    for (let i = 0; i < view.length; i++) {
      out += String.fromCharCode(view[i]);
    }
    return out;
  }
}

export interface DiscoverOptions {
  /** 历史局域网地址（优先顺带探测）。 */
  knownLanUrl?: string;
  /** 是否开启 `/24` 子网 HTTP 兜底扫描（默认 true）。 */
  enableSubnetFallback?: boolean;
  /** 发现新节点时立即流式回调。 */
  onFound?: (srv: DiscoveredServer) => void;
  /** UDP 等待总时长（默认 1400ms）。 */
  udpWindowMs?: number;
}

/**
 * 发起一次完整的局域网三路并发发现。
 * 返回按延迟升序排列且按 `server_id` 去重后的服务器列表。
 */
export async function discoverLanServers(opts: DiscoverOptions = {}): Promise<DiscoveredServer[]> {
  const foundMap: Map<string, DiscoveredServer> = new Map<string, DiscoveredServer>();
  const subnet: LocalSubnetInfo | undefined = detectLocalSubnet();
  const nonce: string = `${Date.now().toString(36)}`;
  const tStart: number = Date.now();

  const record = (srv: DiscoveredServer | undefined): void => {
    if (srv === undefined) {
      return;
    }
    const existing: DiscoveredServer | undefined = foundMap.get(srv.server_id);
    if (existing === undefined) {
      foundMap.set(srv.server_id, srv);
      if (opts.onFound !== undefined) {
        opts.onFound(srv);
      }
    } else if (existing.via === 'loopback' && srv.via === 'udp') {
      // 若真局域网 UDP 与本地 rport 指向同一台服务，优先保留更短延迟或局域网条目
      if (srv.latency_ms < existing.latency_ms) {
        foundMap.set(srv.server_id, srv);
      }
    }
  };

  // 1) 并发快探：本机 rport (127.0.0.1:8780) + 已知局域网地址
  const fastProbes: Promise<void>[] = [
    probeHttpDiscover(`http://127.0.0.1:${DEFAULT_HTTP_PORT}`, 500, 'loopback').then((s) => record(s))
  ];
  const known: string = (opts.knownLanUrl ?? '').trim().replace(/\/+$/, '');
  if (known.length > 0 && known.indexOf('127.0.0.1') < 0) {
    fastProbes.push(probeHttpDiscover(known, 650, 'http').then((s) => record(s)));
  }

  // 2) UDP 8781 三轮错峰广播（0ms / 300ms / 800ms）
  const udpTask: Promise<void> = runUdpDiscovery(subnet, nonce, tStart, opts.udpWindowMs ?? 1350, record);

  // 3) 若 400ms 后尚未搜出局域网服务且启用子网兜底，自动触发 `/24` HTTP 并发探测
  const enableFallback: boolean = opts.enableSubnetFallback !== false;
  const fallbackTask: Promise<void> = new Promise<void>((resolve: () => void) => {
    if (!enableFallback || subnet === undefined) {
      resolve();
      return;
    }
    setTimeout(() => {
      // 若 UDP 已找到非 loopback 的局域网服务端，无需再扫整个 /24
      let hasLan: boolean = false;
      foundMap.forEach((v: DiscoveredServer) => {
        if (v.via !== 'loopback') {
          hasLan = true;
        }
      });
      if (hasLan) {
        resolve();
        return;
      }
      scanSubnetHttp(subnet, record).then(() => resolve()).catch(() => resolve());
    }, 420);
  });

  await Promise.all([Promise.all(fastProbes), udpTask, fallbackTask]);

  const list: DiscoveredServer[] = [];
  foundMap.forEach((v: DiscoveredServer) => {
    list.push(v);
  });
  list.sort((a: DiscoveredServer, b: DiscoveredServer) => a.latency_ms - b.latency_ms);
  return list;
}

/** 仅按永久 `server_id` 发起极速自愈扫描（换 IP 无感重连用）。 */
export async function healLanUrlByServerId(
  targetServerId: string,
  knownLanUrl: string = ''
): Promise<DiscoveredServer | undefined> {
  if (targetServerId.length === 0) {
    return undefined;
  }
  const list: DiscoveredServer[] = await discoverLanServers({
    knownLanUrl,
    enableSubnetFallback: true,
    udpWindowMs: 900
  });
  for (let i = 0; i < list.length; i++) {
    if (list[i].server_id === targetServerId) {
      return list[i];
    }
  }
  return undefined;
}

async function runUdpDiscovery(
  subnet: LocalSubnetInfo | undefined,
  nonce: string,
  tStart: number,
  windowMs: number,
  onHit: (srv: DiscoveredServer) => void
): Promise<void> {
  let udp: socket.UDPSocket | undefined = undefined;
  const timers: number[] = [];
  try {
    udp = socket.constructUDPSocketInstance();
    await udp.bind({ address: '0.0.0.0', port: 0, family: 1 });
    await udp.setExtraOptions({ broadcast: true });

    udp.on('message', (info: socket.SocketMessageInfo) => {
      const txt: string = decodeUtf8(info.message);
      const senderIp: string = info.remoteInfo?.address ?? '';
      if (senderIp.length === 0) {
        return;
      }
      const srv: DiscoveredServer | undefined = parseDiscoverJson(
        txt,
        senderIp,
        'udp',
        Date.now() - tStart,
        DEFAULT_HTTP_PORT
      );
      if (srv !== undefined) {
        onHit(srv);
      }
    });

    const payload: string = JSON.stringify({ magic: DISCOVERY_MAGIC, nonce });
    const targets: string[] = ['255.255.255.255'];
    if (subnet !== undefined && subnet.broadcastIp.length > 0) {
      targets.push(subnet.broadcastIp);
    }
    const sendWave = (): void => {
      if (udp === undefined) {
        return;
      }
      for (let i = 0; i < targets.length; i++) {
        udp.send({
          data: payload,
          address: { address: targets[i], port: DISCOVERY_UDP_PORT, family: 1 }
        }).catch((_e: BusinessError) => {
          // 某些路由器/环境拒绝受限广播时忽略，依赖定向广播或 HTTP 兜底
        });
      }
    };

    // 0ms / 300ms / 800ms 三轮错峰抗 Wi-Fi 丢包
    sendWave();
    timers.push(setTimeout(() => sendWave(), 300));
    timers.push(setTimeout(() => sendWave(), 800));

    await new Promise<void>((resolve: () => void) => {
      timers.push(setTimeout(() => resolve(), windowMs));
    });
  } catch (err) {
    const e = err as BusinessError;
    console.info(`[avera] UDP discovery fallback: ${e.code} ${e.message}`);
  } finally {
    for (let i = 0; i < timers.length; i++) {
      clearTimeout(timers[i]);
    }
    if (udp !== undefined) {
      try {
        udp.off('message');
        await udp.close();
      } catch (_ignored) {
        // ignore
      }
    }
  }
}

async function scanSubnetHttp(
  subnet: LocalSubnetInfo,
  onHit: (srv: DiscoveredServer) => void
): Promise<void> {
  // 优先探测高频 NAS 尾号段，再扫其余主机，并发上限 18 防耗尽 socket
  const priority: number[] = [];
  const rest: number[] = [];
  const selfLast: number = Number(subnet.ip.split('.')[3]) || 0;
  for (let host = 1; host <= 254; host++) {
    if (host === selfLast) {
      continue;
    }
    if (host <= 50 || host === 100 || host === 101 || host === 200 || host === 250) {
      priority.push(host);
    } else {
      rest.push(host);
    }
  }
  const order: number[] = priority.concat(rest);
  let cursor: number = 0;
  const concurrency: number = 18;
  const deadline: number = Date.now() + 2600;

  const worker = async (): Promise<void> => {
    while (cursor < order.length && Date.now() < deadline) {
      const idx: number = cursor;
      cursor++;
      const ip: string = `${subnet.prefix24}.${order[idx]}`;
      const hit: DiscoveredServer | undefined = await probeHttpDiscover(
        `http://${ip}:${DEFAULT_HTTP_PORT}`,
        420,
        'http'
      );
      if (hit !== undefined) {
        onHit(hit);
      }
    }
  };

  const workers: Promise<void>[] = [];
  for (let w = 0; w < concurrency; w++) {
    workers.push(worker());
  }
  await Promise.all(workers);
}
