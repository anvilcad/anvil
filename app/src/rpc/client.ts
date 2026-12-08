// JSON-RPC 2.0 client over WebSocket (contract section 6). Reconnects with
// backoff; calls made while disconnected fail fast rather than queue, so the
// UI never acts on a stale engine state.

export class RpcError extends Error {
  /** data: the error's own data object (e.g. contract 57's references on a refused delete) */
  constructor(message: string, public code: number, public kind: string, public data?: Record<string, unknown>) { super(message); }
}

type Status = 'connecting' | 'open' | 'closed';
type Listener = (params: any) => void;

export class EngineClient {
  private ws: WebSocket | null = null;
  private seq = 0;
  private pending = new Map<number, { resolve: (v: any) => void; reject: (e: Error) => void; method: string }>();
  private listeners = new Map<string, Set<Listener>>();
  private statusListeners = new Set<(s: Status) => void>();
  private backoff = 250;
  private stopped = false;
  status: Status = 'closed';

  constructor(public url: string, private WS: typeof WebSocket = WebSocket) {}

  connect() {
    this.stopped = false;
    this.setStatus('connecting');
    const ws = new this.WS(this.url);
    this.ws = ws;
    ws.onopen = () => { this.backoff = 250; this.setStatus('open'); };
    ws.onmessage = (ev) => this.onMessage(typeof ev.data === 'string' ? ev.data : String(ev.data));
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      for (const [, p] of this.pending) p.reject(new RpcError(`engine connection closed during ${p.method}`, -1, 'internal'));
      this.pending.clear();
      this.setStatus('closed');
      if (!this.stopped) setTimeout(() => this.connect(), this.backoff = Math.min(this.backoff * 2, 4000));
    };
    ws.onerror = () => { /* onclose follows */ };
  }

  close() { this.stopped = true; this.ws?.close(); }

  private setStatus(s: Status) { this.status = s; for (const fn of this.statusListeners) fn(s); }
  onStatus(fn: (s: Status) => void) { this.statusListeners.add(fn); return () => this.statusListeners.delete(fn); }

  on(method: string, fn: Listener) {
    if (!this.listeners.has(method)) this.listeners.set(method, new Set());
    this.listeners.get(method)!.add(fn);
    return () => this.listeners.get(method)!.delete(fn);
  }

  private onMessage(raw: string) {
    let msg: any;
    try { msg = JSON.parse(raw); } catch { console.warn('[anvil] unparseable message from engine'); return; }
    if (msg.method && (msg.id === undefined || msg.id === null)) {
      for (const fn of this.listeners.get(msg.method) ?? []) fn(msg.params);
      for (const fn of this.listeners.get('*') ?? []) fn(msg);
      return;
    }
    const p = this.pending.get(msg.id);
    if (!p) return;
    this.pending.delete(msg.id);
    if (msg.error) p.reject(new RpcError(msg.error.message, msg.error.code, msg.error.data?.kind ?? 'internal', msg.error.data ?? undefined));
    else p.resolve(msg.result);
  }

  call<T = any>(method: string, params?: unknown, timeoutMs = 120_000): Promise<T> {
    const ws = this.ws;
    if (!ws || ws.readyState !== 1) return Promise.reject(new RpcError(`engine not connected (${this.url})`, -1, 'internal'));
    const id = ++this.seq;
    return new Promise<T>((resolve, reject) => {
      const t = setTimeout(() => { this.pending.delete(id); reject(new RpcError(`${method} timed out after ${timeoutMs} ms`, -2, 'internal')); }, timeoutMs);
      this.pending.set(id, { resolve: (v) => { clearTimeout(t); resolve(v); }, reject: (e) => { clearTimeout(t); reject(e); }, method });
      ws.send(JSON.stringify({ jsonrpc: '2.0', id, method, params: params ?? {} }));
    });
  }
}
