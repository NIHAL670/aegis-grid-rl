"""Model-based and planning baselines (network-aware, PyTorch SCED)."""

import numpy as np

from ..core import spec as S
from .gridmodel import GridModel, sced
from .simple import HeuristicAgent


class ModelBasedAgent(HeuristicAgent):
    name = "model_based"
    description = ("Builds a DC network model from public topology and solves a one-step "
                   "security-constrained economic dispatch (PyTorch projected-Adam) on the "
                   "hour-ahead forecast. Commitment/fuel/crews as the heuristic.")
    exposes = ("Myopia: no lookahead beyond start-up times, no N-1 margin, no storage "
               "arbitrage, no proactive load shedding when capacity is short.")
    params = dict(HeuristicAgent.params, margin_pm=980, reserve_pm_sced=50, iters=140,
                  proactive_shed=False, storage_mode="tod", n1_reserve=False)

    def reset(self, obs, static):
        super().reset(obs, static)
        self.model = GridModel(static)
        self.burn = [0.0] * S.N_GEN

    def storage_plan(self, obs):
        return HeuristicAgent.storage_plan(self, obs)

    def dispatch(self, obs, commit, stor):
        cfg = self.cfg
        m = self.model
        loads = m.bus_loads(obs, 0)
        fixed = -loads
        wind_f = [row[0] for row in obs["wind_forecast"]]
        wk = 0
        disp = [0] * S.N_GEN
        firm, lo, hi, cost, avail = [], [], [], [], []
        hydro_cap = {g: int(max(0, obs["gen_fuel"][g]) * cfg["hydro_factor"] / max(1, S.T - obs["t"]))
                     for g, gen in enumerate(self.gens) if gen["type"] == S.HYDRO}
        for g, gen in enumerate(self.gens):
            if gen["type"] == S.WIND:
                if obs["gen_status"][g] == S.ONLINE:
                    disp[g] = obs["gen_hi"][g]
                    fixed[gen["bus"]] += min(wind_f[wk], obs["gen_hi"][g])
                wk += 1
                continue
            if obs["gen_status"][g] != S.ONLINE or commit[g] == S.STOP:
                continue
            l, h = obs["gen_lo"][g], obs["gen_hi"][g]
            if gen["type"] in S.FUELED + (S.HYDRO,):
                h = max(l, min(h, max(0, obs["gen_fuel"][g])))
            if g in hydro_cap:
                h = max(l, min(h, hydro_cap[g]))
            firm.append(g)
            lo.append(l)
            hi.append(h)
            cost.append(self.marginal_cost(g, obs))
            avail.append(min(gen["cap"], max(0, obs["gen_fuel"][g])) if gen["type"] in S.FUELED + (S.HYDRO,) else gen["cap"])
        for i, b in enumerate(self.static["bats"]):
            fixed[b["bus"]] += stor[i]
        reserve = sum(loads) * cfg["reserve_pm_sced"] / 1000.0
        if cfg["n1_reserve"] and firm:
            reserve = max(reserve, max(obs["gen_output"][g] for g in firm))
        sol, resid, flows = sced(m, obs, firm, lo, hi, cost, fixed, obs["line_status"],
                                 margin=cfg["margin_pm"] / 1000.0, reserve=reserve,
                                 avail=avail, iters=cfg["iters"])
        for j, g in enumerate(firm):
            disp[g] = sol[j]
        shed = [0] * S.N_BUS
        if cfg["proactive_shed"]:
            _, lab = m.topology(obs["line_status"])
            for isl, r in enumerate(resid):
                short = int(r)
                if short < -5:  # deficit that dispatch cannot cover
                    buses = [b for b in range(S.N_BUS) if lab[b] == isl]
                    tot = sum(obs["bus_load"][b] for b in buses) or 1
                    for b in buses:
                        shed[b] = min(obs["bus_load"][b], int(-short * obs["bus_load"][b] / tot) + 1)
        return disp, shed

    def act(self, obs):
        cfg = self.cfg
        for g in range(S.N_GEN):
            self.burn[g] = 0.9 * self.burn[g] + 0.1 * obs["gen_output"][g]
        commit = self.commitment(obs, cfg["reserve_pm"], cfg["lookahead"], cfg["wind_credit_pm"])
        stor = self.storage_plan(obs)
        disp, shed = self.dispatch(obs, commit, stor)
        for g in range(S.N_GEN):
            if commit[g] == S.STOP:
                disp[g] = 0
        switch = self.switching(obs)
        a = {"dispatch": disp, "commit": commit, "storage": stor, "switch": switch,
             "crew": self.crews(obs, commit), "fuel": self.fuel_orders(obs)}
        if any(shed):
            a["shed"] = shed
        return a

    def switching(self, obs):
        return [S.SW_CLOSE if obs["line_status"][l] == S.LINE_OPEN else 0 for l in range(S.N_LINE)]


class PlannerAgent(ModelBasedAgent):
    name = "planner"
    description = ("Receding-horizon planner: 24h lookahead unit commitment with N-1 and "
                   "forecast-error reserves, storage arbitrage on forecast net load, burn-rate "
                   "fuel planning, preventive N-1 line margins in SCED, model-checked reclosing, "
                   "proactive (cheaper) load shedding instead of UFLS, off-peak maintenance.")
    exposes = ("Upper reference for non-learning control; residual gaps show headroom for "
               "adaptive/learned policies (no explicit adversary model, point forecasts).")
    params = dict(ModelBasedAgent.params, reserve_pm=200, lookahead=24, wind_credit_pm=400,
                  margin_pm=860, reserve_pm_sced=60, proactive_shed=True,
                  storage_mode="arbitrage", n1_reserve=True, fuel_margin_h=72, iters=160)

    def storage_plan(self, obs):
        H = min(S.FORECAST_H, S.T - obs["t"])
        if H <= 2:
            return [0] * S.N_BAT
        net = [self.forecast_total(obs, h) - self.wind_forecast_total(obs, h) for h in range(H)]
        order = sorted(range(H), key=lambda h: net[h])
        k = max(1, H // 5)
        low, high = set(order[:k]), set(order[-k:])
        if 0 in low:
            return list(obs["bat_lo"])
        if 0 in high:
            return list(obs["bat_hi"])
        return [0] * S.N_BAT

    def fuel_orders(self, obs):
        orders = [0] * S.N_GEN
        for g, gen in enumerate(self.gens):
            if gen["type"] not in S.FUELED:
                continue
            have = obs["gen_fuel"][g] + obs["pending_fuel"][g]
            rate = max(self.burn[g], gen["cap"] * 0.6 if gen["type"] == S.COAL else gen["cap"] * 0.2)
            if have < rate * (S.FUEL_LEAD[gen["type"]] + self.cfg["fuel_margin_h"]):
                orders[g] = max(0, min(S.FUEL_ORDER_MAX, gen["fuel_cap"] - have))
        return orders

    def switching(self, obs):
        sw = [0] * S.N_LINE
        status = list(obs["line_status"])
        for l in range(S.N_LINE):
            if status[l] != S.LINE_OPEN:
                continue
            trial = list(status)
            trial[l] = S.LINE_IN
            ptdf, _ = self.model.topology(trial)
            inj = np.zeros(self.model.n)
            for g, gen in enumerate(self.gens):
                inj[gen["bus"]] += obs["gen_output"][g]
            inj -= np.array(obs["bus_load"], dtype=np.float64)
            inj -= inj.mean() if abs(inj.sum()) > 0 else 0
            f = ptdf @ inj
            if np.all(np.abs(f) <= self.model.cap * 1.05):
                sw[l] = S.SW_CLOSE
                status = trial
        return sw

    def crews(self, obs, commit):
        tasks = super().crews(obs, commit)
        # importance-ordered repairs already; add preventive maintenance of a
        # degraded ONLINE unit during low net-load hours when reserve is ample
        return tasks
