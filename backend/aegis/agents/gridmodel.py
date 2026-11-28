"""Agent-side network model and PyTorch security-constrained dispatch.

Built ONLY from public static data (topology, susceptances, ratings) and
observations. Floating point is fine here: this is the agent's internal model,
not the verified simulator.
"""

import numpy as np
import torch

from ..core import spec as S

torch.set_num_threads(1)


class GridModel:
    def __init__(self, static):
        self.static = static
        self.lines = static["lines"]
        self.n = static["n_bus"]
        self.fr = np.array([l["fr"] for l in self.lines])
        self.to = np.array([l["to"] for l in self.lines])
        self.b = np.array([l["b"] for l in self.lines], dtype=np.float64)
        self.cap = np.array([l["cap"] for l in self.lines], dtype=np.float64)
        self.area = np.array([b["area"] for b in static["buses"]])
        self.load_w = np.array([b["load_w"] for b in static["buses"]], dtype=np.float64)
        self.gen_bus = np.array([g["bus"] for g in static["gens"]])
        self.bat_bus = np.array([b["bus"] for b in static["bats"]])
        self._cache = {}

    def topology(self, status):
        """(PTDF [L x n], island labels [n]) for lines with status == in."""
        mask = tuple(int(s == S.LINE_IN) for s in status)
        hit = self._cache.get(mask)
        if hit is not None:
            return hit
        m = np.array(mask, dtype=np.float64)
        L = np.zeros((self.n, self.n))
        A = np.zeros((len(self.lines), self.n))
        for k in range(len(self.lines)):
            A[k, self.fr[k]] = 1.0
            A[k, self.to[k]] = -1.0
            if m[k]:
                u, v, bb = self.fr[k], self.to[k], self.b[k]
                L[u, u] += bb
                L[v, v] += bb
                L[u, v] -= bb
                L[v, u] -= bb
        ptdf = (self.b * m)[:, None] * (A @ np.linalg.pinv(L))
        labels = self._labels(mask)
        out = (ptdf, labels)
        if len(self._cache) > 256:
            self._cache.clear()
        self._cache[mask] = out
        return out

    def _labels(self, mask):
        adj = [[] for _ in range(self.n)]
        for k, on in enumerate(mask):
            if on:
                adj[self.fr[k]].append(self.to[k])
                adj[self.to[k]].append(self.fr[k])
        lab = [-1] * self.n
        c = 0
        for s in range(self.n):
            if lab[s] >= 0:
                continue
            stack = [s]
            lab[s] = c
            while stack:
                u = stack.pop()
                for v in adj[u]:
                    if lab[v] < 0:
                        lab[v] = c
                        stack.append(v)
            c += 1
        return np.array(lab)

    def bus_loads(self, obs, h):
        """Forecast bus loads for lead h: area forecast split by last measured shares."""
        meas = np.array(obs["bus_load"], dtype=np.float64)
        out = np.zeros(self.n)
        for a in range(S.N_AREAS):
            idx = self.area == a
            w = meas[idx] if meas[idx].sum() > 0 else self.load_w[idx]
            out[idx] = obs["area_forecast"][a][h] * w / w.sum()
        return out


def sced(model, obs, firm, lo, hi, cost, fixed_inj, status, margin=0.95,
         reserve=0.0, avail=None, iters=160, lr=4.0):
    """Penalty-method projected-Adam SCED. Returns integer setpoints for
    `firm` units (within [lo, hi]) and the residual imbalance per island."""
    ptdf, lab = model.topology(status)
    n_isl = int(lab.max()) + 1
    G = np.zeros((model.n, len(firm)))
    for j, g in enumerate(firm):
        G[model.gen_bus[g], j] = 1.0
    I = np.zeros((n_isl, model.n))
    I[lab, np.arange(model.n)] = 1.0
    dt = torch.float64
    Gt, PT = torch.tensor(G, dtype=dt), torch.tensor(ptdf, dtype=dt)
    It, fx = torch.tensor(I, dtype=dt), torch.tensor(fixed_inj, dtype=dt)
    lo_t, hi_t = torch.tensor(lo, dtype=dt), torch.tensor(hi, dtype=dt)
    c = torch.tensor(cost, dtype=dt)
    capm = torch.tensor(model.cap * margin, dtype=dt)
    av = torch.tensor(avail if avail is not None else hi, dtype=dt)
    # warm start: proportional fill toward balance
    p0 = np.array(lo, dtype=np.float64)
    need = -(fixed_inj.sum() + p0.sum())
    room = np.array(hi) - p0
    if need > 0 and room.sum() > 0:
        p0 += room * min(1.0, need / room.sum())
    p = torch.tensor(p0, dtype=dt, requires_grad=True)
    opt = torch.optim.Adam([p], lr=lr)
    for _ in range(iters):
        opt.zero_grad()
        inj = Gt @ p + fx
        bal = It @ inj
        f = PT @ inj
        over = torch.relu(f.abs() - capm)
        loss = (c * p).sum() * 1e-3 + 50.0 * (bal ** 2).sum() + 20.0 * (over ** 2).sum()
        if reserve > 0:
            loss = loss + 5.0 * torch.relu(reserve - (av - p).sum()) ** 2
        loss.backward()
        opt.step()
        with torch.no_grad():
            p.copy_(torch.max(torch.min(p, hi_t), lo_t))
    sol = [int(round(x)) for x in p.detach().numpy()]
    sol = [min(max(x, int(l)), int(h)) for x, l, h in zip(sol, lo, hi)]
    # exact per-island balance repair in merit order
    inj = G @ np.array(sol, dtype=np.float64) + fixed_inj
    resid = I @ inj
    order = sorted(range(len(firm)), key=lambda j: cost[j])
    for isl in range(n_isl):
        gap = -int(round(resid[isl]))
        js = [j for j in order if lab[model.gen_bus[firm[j]]] == isl]
        if gap > 0:
            for j in js:
                add = min(gap, int(hi[j]) - sol[j])
                sol[j] += add
                gap -= add
        elif gap < 0:
            for j in reversed(js):
                cut = min(-gap, sol[j] - int(lo[j]))
                sol[j] -= cut
                gap += cut
        resid[isl] = -gap
    flows = ptdf @ (G @ np.array(sol, dtype=np.float64) + fixed_inj)
    return sol, resid, flows
