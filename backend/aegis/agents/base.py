"""Common agent interface.

Every agent receives ONLY the public static description (at reset) and the
JSON observation (each step). It never receives the environment, scenario,
or any hidden state. Agents must return a JSON-compatible action dict.
"""

from ..core import spec as S


class Agent:
    name = "agent"
    description = ""
    exposes = ""
    params = {}

    def __init__(self, seed=0, **overrides):
        self.seed = seed
        self.cfg = dict(self.params)
        self.cfg.update({k: v for k, v in overrides.items() if k in self.params})

    def reset(self, obs, static):
        self.static = static
        self.gens = static["gens"]
        self.lines = static["lines"]

    def act(self, obs):  # pragma: no cover
        raise NotImplementedError

    # ---------------------------------------------------------- helpers
    def marginal_cost(self, g, obs):
        gen = self.gens[g]
        ty = gen["type"]
        if ty == S.COAL:
            return S.COAL_PRICE + gen["om"]
        if ty == S.GAS:
            return obs["gas_price"] * gen["gas_rate_pm"] / 1000.0 + gen["om"]
        if ty == S.PEAKER:
            return S.OIL_PRICE + gen["om"]
        if ty == S.HYDRO:
            return 35.0  # opportunity cost of stored water
        return 0.0

    def forecast_total(self, obs, h):
        return sum(obs["area_forecast"][a][h] for a in range(S.N_AREAS))

    def wind_forecast_total(self, obs, h):
        return sum(row[h] for row in obs["wind_forecast"])

    def empty_action(self, obs):
        return {"dispatch": [min(max(p, lo), hi) for p, lo, hi in
                             zip(obs["gen_output"], obs["gen_lo"], obs["gen_hi"])]}


def hydro_pace(agent, obs, factor=2.0):
    """Cap energy-limited hydro at `factor` x its even share of remaining water."""
    caps = {}
    left = max(1, S.T - obs["t"])
    for g, gen in enumerate(agent.gens):
        if gen["type"] == S.HYDRO:
            caps[g] = int(max(0, obs["gen_fuel"][g]) * factor / left)
    return caps


def merit_dispatch(agent, obs, target, commit=None, prefer=None, caps=None):
    """Meet `target` MW with online units in merit order within ramp bounds.
    Wind is always offered at full forecast (setpoint = cap)."""
    commit = commit or [0] * S.N_GEN
    disp = [0] * S.N_GEN
    remaining = target
    firm = []
    for g in range(S.N_GEN):
        lo, hi = obs["gen_lo"][g], obs["gen_hi"][g]
        if commit[g] == S.STOP or obs["gen_status"][g] != S.ONLINE:
            continue
        if agent.gens[g]["type"] == S.WIND:
            disp[g] = hi
            continue
        disp[g] = lo
        remaining -= lo
        firm.append(g)
    order = sorted(firm, key=lambda g: (prefer[g] if prefer else agent.marginal_cost(g, obs), g))
    for g in order:
        if remaining <= 0:
            break
        top = obs["gen_hi"][g] if not caps or g not in caps else max(disp[g], min(obs["gen_hi"][g], caps[g]))
        room = top - disp[g]
        add = min(room, int(remaining))
        disp[g] += add
        remaining -= add
    return disp
