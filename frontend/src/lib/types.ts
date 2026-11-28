export type Role = "admin" | "researcher" | "verifier" | "agent";

export interface Bus { id: number; area: number; x: number; y: number; load_w: number }
export interface Line { id: number; fr: number; to: number; kind: "ring" | "chord" | "tie"; b: number; cap: number; repair_steps: number }
export interface Gen {
  id: number; type: number; type_name: string; bus: number; cap: number; pmin: number; ramp: number;
  startup_t: number; min_up: number; min_down: number; startup_cost: number; om: number; emis: number;
  gas_rate_pm: number; fuel_cap: number;
}
export interface Battery { id: number; bus: number; pmax: number; emax: number }

export interface StaticInfo {
  env_id: string; version: string; horizon: number; n_bus: number; n_line: number; n_gen: number; n_bat: number;
  buses: Bus[]; lines: Line[]; gens: Gen[]; bats: Battery[]; metered: number[];
  peak_nominal: number; emis_cap_t: number; crews: number; gas_price_daily: number[];
}

export interface Components {
  gas_fuel: number; fuel_purchase: number; startup: number; om: number; shed: number; unserved: number;
  crew: number; invalid: number; emissions: number; term_penalty: number; terminal_value: number;
}

export interface Frame {
  t: number; hour: number; day: number; step: number | null; reward: number | null;
  cost_total: number; load_total: number; gen_total: number; forecast_next: number; wind_forecast_next: number;
  line_status: number[]; line_flow: number[]; line_flow_valid: number[]; line_overload: number[]; line_repair: number[];
  gen_status: number[]; gen_output: number[]; gen_fuel: number[]; bat_soc: number[]; bus_load: number[];
  pending_fuel: number[]; crews_available: number; emissions_t: number; collapse_count: number;
  valid?: boolean; errors?: string[]; components?: Components; unserved?: number; shed?: number;
  cascade_rounds?: number; islands?: number; tripped?: number[]; reason?: string | null;
  action?: string | null;
}

export interface SimSummary {
  id: string; owner: string; agent: string; family: string; seed: number | null; hidden_seed: boolean;
  hidden_index: number | null; status: string; speed: number; t: number; horizon: number; cost_total: number;
  frames: number; episode_id: string | null; error: string | null; external: boolean; created_at: number;
  verification: { verdict: string; score: number | null; issues: string[]; env_score: number } | null;
  static?: StaticInfo;
}

export interface AgentInfo { name: string; description: string; exposes: string; params: Record<string, unknown> }
export interface ScenarioInfo { name: string; category: string; description: string }

export interface EpisodeInfo {
  id: string; owner: string; source: string; sim_id: string | null; experiment_id: string | null; agent: string;
  family: string; seed: number | null; hidden_seed: boolean; steps: number; reason: string | null;
  verified_score: number | null; verified_cost: number | null; verdict: string | null; collapsed: boolean;
  unserved_mwh: number; shed_mwh: number; demand_mwh: number; cascade_steps: number; lines_tripped: number;
  invalid_steps: number; wall_s: number; final_chain: string | null; created_at: string;
  static?: StaticInfo; frame_count?: number;
}

export interface Aggregate {
  agent: string; family?: string; n: number; rejected: number; mean_score: number | null; iqm_score: number | null;
  iqm_ci: [number | null, number | null]; median_score: number | null; mean_cost: number | null;
  collapse_rate: number | null; collapse_ci: [number | null, number | null]; unserved_mwh: number | null;
  unserved_pct: number | null; shed_mwh: number | null; cascade_steps: number | null; lines_tripped: number | null;
  invalid_rate: number | null; rank?: number;
}

export interface Experiment {
  id: string; owner: string; name: string; config: Record<string, unknown>; status: string; total: number;
  done: number; failed: number; error: string | null; created_at: string; finished_at: string | null;
  summary?: Aggregate[];
}

export interface Issue { code: string; detail: unknown }
export interface Report {
  id: string; episode_id: string | null; kind: string; verdict: string; issues: Issue[]; score: number | null;
  requested_by: string; created_at: string;
  details?: {
    reason?: string; cost?: number; final_chain?: string; commitment?: string; collapsed?: boolean;
    metrics?: Record<string, number>; rewards?: number[]; chains?: string[];
    steps?: { unserved: number; shed: number; rounds: number; valid: boolean }[];
    checks?: Record<string, boolean | number>;
  };
}

export interface ConfigSetting { key: string; value: number; default: number; min: number; max: number; type: string; help: string }
