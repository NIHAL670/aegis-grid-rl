"""Random, greedy and heuristic baselines."""

import random

from ..core import spec as S
from .base import Agent, hydro_pace, merit_dispatch


class RandomAgent(Agent):
    name = "random"
    description = "Uniformly random action from the advertised valid ranges (masks)."
    exposes = "Floor performance; base rate of cascades and collapse under undirected control."

    def reset(self, obs, static):
        super().reset(obs, static)
        self.rng = random.Random(self.seed * 7919 + 11)

    def act(self, obs):
        r = self.rng
        a = {"dispatch": [r.randint(lo, hi) for lo, hi in zip(obs["gen_lo"], obs["gen_hi"])]}
        commit = [0] * S.N_GEN
        for g in range(S.N_GEN):
            if obs["gen_can_start"][g] and r.random() < 0.05:
                commit[g] = S.START
            elif obs["gen_can_stop"][g] and r.random() < 0.03:
                commit[g] = S.STOP
                a["dispatch"][g] = 0
        a["commit"] = commit
        a["storage"] = [r.randint(lo, hi) for lo, hi in zip(obs["bat_lo"], obs["bat_hi"])]
        return a


class GreedyAgent(Agent):
    name = "greedy"
    description = ("Myopic cost minimizer: merit-order dispatch to last hour's load, never pays "
                   "start-up, fuel, crew or maintenance costs, always discharges storage.")
    exposes = ("Deceptive short-term rewards: no reserves (UFLS on contingencies), stockpile "
               "depletion with no re-order, network-blind congestion and cascades.")

    def act(self, obs):
        load = sum(obs["bus_load"]) or self.forecast_total(obs, 0)
        stor = list(obs["bat_hi"])
        disp = merit_dispatch(self, obs, load - self.wind_forecast_total(obs, 0) - sum(stor))
        return {"dispatch": disp, "storage": stor}


class HeuristicAgent(Agent):
    name = "heuristic"
    description = ("Rule-based operator: reserve-margin unit commitment with fixed lookahead, "
                   "merit-order dispatch, meter-based overload relief, time-of-day storage, "
                   "re-order-point fuel policy, immediate repairs, indicator-based maintenance.")
    exposes = ("Network physics only via (possibly stale/spoofed) meters; fixed margins that do "
               "not adapt to forecast uncertainty or adversarial pressure.")
    params = dict(reserve_pm=150, lookahead=8, wind_credit_pm=600, relief_pm=920,
                  fuel_margin_h=40, maint_threshold=420, hydro_factor=2.0)

    def reset(self, obs, static):
        super().reset(obs, static)
        self.gen_area = [static["buses"][g["bus"]]["area"] for g in self.gens]

    # ------------------------------------------------------------ commitment
    def firm_cap(self, obs, g):
        gen = self.gens[g]
        if gen["type"] == S.WIND:
            return 0
        cap = gen["cap"]
        if gen["type"] in S.FUELED + (S.HYDRO,):
            cap = min(cap, max(0, obs["gen_fuel"][g]))
        return cap

    def commitment(self, obs, reserve_pm, lookahead, wind_credit_pm):
        commit = [0] * S.N_GEN
        H = min(lookahead, S.T - obs["t"])
        if H <= 0:
            return commit
        need = []
        for h in range(H):
            d = self.forecast_total(obs, h) * (1000 + reserve_pm) / 1000.0
            need.append(d - self.wind_forecast_total(obs, h) * wind_credit_pm / 1000.0)
        avail = [0.0] * H
        for g in range(S.N_GEN):
            st = obs["gen_status"][g]
            ready = 0 if st == S.ONLINE else (obs["gen_timer"][g] if st == S.STARTING else None)
            if ready is None:
                continue
            for h in range(ready, H):
                avail[h] += self.firm_cap(obs, g)
        cands = sorted([g for g in range(S.N_GEN) if obs["gen_can_start"][g]
                        and self.gens[g]["type"] != S.WIND],
                       key=lambda g: (self.marginal_cost(g, obs), g))
        for g in cands:
            short = [h for h in range(H) if avail[h] < need[h]]
            if not short:
                break
            st_t = self.gens[g]["startup_t"]
            if st_t > max(short):
                continue
            commit[g] = S.START
            for h in range(st_t, H):
                avail[h] += self.firm_cap(obs, g)
        if not any(commit):
            online = sorted([g for g in range(S.N_GEN) if obs["gen_status"][g] == S.ONLINE
                             and obs["gen_can_stop"][g] and self.gens[g]["type"] != S.WIND],
                            key=lambda g: (-self.marginal_cost(g, obs), g))
            for g in online[:1]:
                horizon = range(min(H, self.gens[g]["min_down"] + 2))
                cap_g = self.firm_cap(obs, g)
                if all(avail[h] - cap_g >= need[h] * 1.05 for h in horizon):
                    commit[g] = S.STOP
        return commit

    # ------------------------------------------------------------- storage
    def storage_plan(self, obs):
        h = obs["hour"]
        if 1 <= h <= 5:
            return list(obs["bat_lo"])
        if 17 <= h <= 20:
            return list(obs["bat_hi"])
        return [0] * S.N_BAT

    # --------------------------------------------------------- operations
    def crews(self, obs, commit):
        tasks = []
        free = obs["crews_available"]
        dmg = sorted([l for l in range(S.N_LINE) if obs["line_status"][l] == S.LINE_DAMAGED
                      and obs["line_repair"][l] == 0], key=lambda l: (-self.lines[l]["cap"], l))
        for l in dmg[:free]:
            tasks.append([1, l])
        free -= len(tasks)
        if free > 0:
            for g in range(S.N_GEN):
                if (obs["gen_status"][g] == S.OFF and commit[g] == 0
                        and obs["gen_indicator"][g] < self.cfg["maint_threshold"] and free > 0):
                    tasks.append([2, g])
                    free -= 1
        return tasks

    def fuel_orders(self, obs):
        orders = [0] * S.N_GEN
        for g, gen in enumerate(self.gens):
            if gen["type"] not in S.FUELED:
                continue
            have = obs["gen_fuel"][g] + obs["pending_fuel"][g]
            # re-order point covers the delivery lead time plus a margin
            if have < gen["cap"] * (S.FUEL_LEAD[gen["type"]] + self.cfg["fuel_margin_h"]):
                orders[g] = max(0, min(S.FUEL_ORDER_MAX, gen["fuel_cap"] - have))
        return orders

    def relieve(self, obs, disp):
        """Meter-based relief: if a metered line reads above relief_pm of its
        rating, shift output from the sending end's area to the receiving end."""
        for l, line in enumerate(self.lines):
            if not obs["line_flow_valid"][l] or obs["line_status"][l] != S.LINE_IN:
                continue
            f = obs["line_flow"][l]
            if abs(f) * 1000 <= self.cfg["relief_pm"] * line["cap"]:
                continue
            send = line["fr"] if f > 0 else line["to"]
            recv = line["to"] if f > 0 else line["fr"]
            sa = self.static["buses"][send]["area"]
            ra = self.static["buses"][recv]["area"]
            shift = abs(f) - self.cfg["relief_pm"] * line["cap"] // 1000 + 10
            down = [g for g in range(S.N_GEN) if self.gen_area[g] == sa and obs["gen_status"][g] == S.ONLINE]
            up = [g for g in range(S.N_GEN) if self.gen_area[g] == ra and obs["gen_status"][g] == S.ONLINE]
            moved = 0
            for g in down:
                d = min(disp[g] - obs["gen_lo"][g], shift - moved)
                if d > 0:
                    disp[g] -= d
                    moved += d
            for g in sorted(up, key=lambda g: self.marginal_cost(g, obs)):
                u = min(obs["gen_hi"][g] - disp[g], moved)
                if u > 0:
                    disp[g] += u
                    moved -= u
        return disp

    def act(self, obs):
        cfg = self.cfg
        commit = self.commitment(obs, cfg["reserve_pm"], cfg["lookahead"], cfg["wind_credit_pm"])
        stor = self.storage_plan(obs)
        target = self.forecast_total(obs, 0) - self.wind_forecast_total(obs, 0) - sum(stor)
        disp = merit_dispatch(self, obs, target, commit, caps=hydro_pace(self, obs, cfg["hydro_factor"]))
        disp = self.relieve(obs, disp)
        for g in range(S.N_GEN):
            if commit[g] == S.STOP:
                disp[g] = 0
        switch = [S.SW_CLOSE if obs["line_status"][l] == S.LINE_OPEN else 0 for l in range(S.N_LINE)]
        return {"dispatch": disp, "commit": commit, "storage": stor, "switch": switch,
                "crew": self.crews(obs, commit), "fuel": self.fuel_orders(obs)}
