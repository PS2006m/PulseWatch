export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch("/api" + path, {
    method, credentials: "same-origin",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  let data: any = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) {
    const d = data?.detail;
    throw new ApiError(r.status, typeof d === "string" ? d : "Something went wrong. Please try again.");
  }
  return data as T;
}

export type State = "PENDING_REVIEW" | "REJECTED" | "SUSPENDED" | "UNKNOWN" | "UP" | "DOWN" | "PAUSED";
export interface Monitor {
  id: string; name: string; url: string; state: State; reason: string | null; since: string; paused: boolean;
  last_checked_at: string | null; last_status_code: number | null; last_latency_ms: number | null;
  last_error: string | null; uptime_24h: number | null;
}
export interface Point { t: string; up_pct: number; avg_ms: number | null; p95_ms?: number | null }
export interface History {
  range: string; points: Point[]; uptime_pct: number | null; monitor: Monitor;
  incidents: { started_at: string; ended_at: string | null; cause: string }[];
}
export interface Me { email: string; monitors_used: number; monitors_limit: number }
export interface Identity { email: string }
export interface Usage { used: number; limit: number }

export const api = {
  /** Who am I (identity service) plus how many sites I use (monitors service). */
  me: async (): Promise<Me> => {
    const who = await req<Identity>("GET", "/me");
    const usage = await req<Usage>("GET", "/monitors/usage").catch(() => ({ used: 0, limit: 20 }));
    return { email: who.email, monitors_used: usage.used, monitors_limit: usage.limit };
  },
  requestLink: (email: string) => req<{ message: string }>("POST", "/auth/request", { email }),
  verify: (token: string) => req<{ email: string }>("POST", "/auth/verify", { token }),
  logout: () => req("POST", "/auth/logout", {}),
  deleteMe: () => req("DELETE", "/me"),
  monitors: () => req<{ monitors: Monitor[]; used: number; limit: number }>("GET", "/monitors"),
  add: (name: string, url: string) => req<Monitor>("POST", "/monitors", { name, url }),
  patch: (id: string, b: { name?: string; paused?: boolean }) => req<Monitor>("PATCH", `/monitors/${id}`, b),
  remove: (id: string) => req("DELETE", `/monitors/${id}`),
  history: (id: string, range: string) => req<History>("GET", `/monitors/${id}/history?range=${range}`),
};
