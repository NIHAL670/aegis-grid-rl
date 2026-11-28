import { useAuth } from "./store";
import type {
  AgentInfo, Aggregate, ConfigSetting, EpisodeInfo, Experiment, Frame, Report, ScenarioInfo, SimSummary, StaticInfo,
} from "./types";

export const API = "/api/v1";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  body: unknown;
  constructor(status: number, detail: unknown, body: unknown) {
    super(typeof detail === "string" ? detail : `HTTP ${status}`);
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    const b = e.body as { errors?: string[]; detail?: unknown } | undefined;
    if (b?.errors?.length) return `${e.message}: ${b.errors.join(", ")}`;
    if (typeof e.detail === "object" && e.detail) return `${e.status}: ${JSON.stringify(e.detail)}`;
    return `${e.status}: ${e.message}`;
  }
  if (e instanceof Error) return e.message;
  return String(e);
}

export async function request<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { token, logout } = useAuth.getState();
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  let body = init.body;
  if (init.json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(init.json);
  }
  let res: Response;
  try {
    res = await fetch(API + path, { ...init, headers: { ...headers, ...(init.headers as object) }, body });
  } catch {
    throw new ApiError(0, "network error: backend unreachable", undefined);
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let data: unknown = undefined;
  try {
    data = text ? JSON.parse(text) : undefined;
  } catch {
    data = text;
  }
  if (!res.ok) {
    if (res.status === 401 && token) logout();
    const detail = (data as { detail?: unknown })?.detail ?? res.statusText;
    throw new ApiError(res.status, detail, data);
  }
  return data as T;
}

export const api = {
  health: () => request<{ status: string; version: string; env_version: string; database: string; event_bus: string }>("/health"),
  login: (api_key: string) =>
    request<{ access_token: string; role: "admin" | "researcher" | "verifier"; name: string; expires_in: number }>(
      "/auth/token", { method: "POST", json: { api_key } }),
  me: () => request<{ name: string; role: string }>("/auth/me"),
  systemInfo: () => request<SystemInfo>("/system/info"),
  config: () => request<{ settings: ConfigSetting[]; editable: boolean }>("/system/config"),
  updateConfig: (changes: Record<string, number>) =>
    request<{ settings: ConfigSetting[] }>("/system/config", { method: "PUT", json: { changes } }),
  spaces: () => request<{ observation: Record<string, SpaceDesc>; action: Record<string, SpaceDesc> }>("/spaces"),
  agents: () => request<AgentInfo[]>("/agents"),
  scenarios: () => request<{ families: { name: string; description: string }[]; adversarial: ScenarioInfo[] }>("/scenarios"),
  topology: (seed: number) => request<StaticInfo>(`/topology/${seed}`),
  sims: () => request<SimSummary[]>("/simulations"),
  sim: (id: string) => request<SimSummary>(`/simulations/${id}`),
  createSim: (body: Record<string, unknown>) => request<SimSummary>("/simulations", { method: "POST", json: body }),
  stepSim: (id: string) => request<Frame>(`/simulations/${id}/step`, { method: "POST" }),
  startSim: (id: string, speed?: number) => request<SimSummary>(`/simulations/${id}/start`, { method: "POST", json: { speed } }),
  pauseSim: (id: string) => request<SimSummary>(`/simulations/${id}/pause`, { method: "POST" }),
  stopSim: (id: string) => request<SimSummary>(`/simulations/${id}/stop`, { method: "POST" }),
  deleteSim: (id: string) => request<void>(`/simulations/${id}`, { method: "DELETE" }),
  frames: (id: string, since = 0) => request<{ frames: Frame[]; next: number; status: string }>(`/simulations/${id}/frames?since=${since}`),
  observation: (id: string) => request<{ observation: Record<string, unknown>; done: boolean; status: string }>(`/simulations/${id}/observation`),
  action: (id: string, action: unknown, strict = true) =>
    request<Frame>(`/simulations/${id}/action`, { method: "POST", json: { action, strict } }),
  agentToken: (id: string) => request<{ access_token: string }>(`/simulations/${id}/agent-token`, { method: "POST" }),
  experiments: () => request<Experiment[]>("/experiments"),
  experiment: (id: string) => request<Experiment>(`/experiments/${id}`),
  createExperiment: (body: Record<string, unknown>) => request<Experiment>("/experiments", { method: "POST", json: body }),
  cancelExperiment: (id: string) => request<{ ok: boolean }>(`/experiments/${id}/cancel`, { method: "POST" }),
  episodes: (q = "") => request<{ total: number; items: EpisodeInfo[] }>(`/episodes${q}`),
  episode: (id: string) => request<EpisodeInfo>(`/episodes/${id}`),
  episodeFrames: (id: string, start = 0, end?: number) =>
    request<{ frames: Frame[]; start: number; total: number }>(`/episodes/${id}/frames?start=${start}${end !== undefined ? `&end=${end}` : ""}`),
  exportEpisode: (id: string) => request<{ episode: Record<string, unknown>; sha256: string; bytes: number }>(`/episodes/${id}/export`),
  verifyEpisode: (id: string) => request<Report>(`/verification/episodes/${id}`, { method: "POST" }),
  determinism: (id: string) => request<Report>(`/verification/episodes/${id}/determinism`, { method: "POST" }),
  verifySubmission: (submission: unknown) => request<Report>("/verification/submit", { method: "POST", json: { submission } }),
  reports: (episodeId?: string) => request<Report[]>(`/verification/reports${episodeId ? `?episode_id=${episodeId}` : ""}`),
  report: (id: string) => request<Report>(`/verification/reports/${id}`),
  overview: () => request<Overview>("/analytics/overview"),
  summary: (experimentId?: string, group: "family" | "coarse" = "family") =>
    request<Aggregate[]>(`/analytics/summary?group=${group}${experimentId ? `&experiment_id=${experimentId}` : ""}`),
  scenarioMatrix: (experimentId?: string) =>
    request<ScenarioCell[]>(`/analytics/scenarios${experimentId ? `?experiment_id=${experimentId}` : ""}`),
  leaderboard: (prefix?: string) => request<Aggregate[]>(`/analytics/leaderboard${prefix ? `?family_prefix=${encodeURIComponent(prefix)}` : ""}`),
  paired: (a: string, b: string, experimentId?: string) =>
    request<{ n: number; win_rate: number | null; mean_diff: number | null; diff_ci?: [number | null, number | null] }>(
      `/analytics/paired?a=${a}&b=${b}${experimentId ? `&experiment_id=${experimentId}` : ""}`),
};

export interface SpaceDesc { type: string; shape: number[]; low?: number; high?: number; nvec?: number[] }
export interface ScenarioCell { scenario: string; agent: string; n: number; iqm_score: number | null; collapse_rate: number | null; unserved_pct: number | null; mean_cost: number | null }
export interface Overview {
  episodes: number; accepted_episodes: number; experiments: number; running_experiments: number;
  verification_reports: number; rejected_reports: number; active_simulations: number;
  recent: EpisodeInfo[]; leaderboard: Aggregate[];
}
export interface SystemInfo {
  version: string; env_id: string; env_version: string; database_backend: string; event_bus_backend: string;
  experiment_workers: number; hidden_eval_enabled: boolean; insecure_defaults: boolean; uptime_s: number;
  active_simulations: number; counts: Record<string, number>;
  env: { horizon: number; n_bus: number; n_line: number; n_gen: number; n_bat: number; n_crew: number; families: string[]; adversarial: number; voll: number; shed_cost: number };
}
