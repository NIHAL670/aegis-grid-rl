"""Benchmark analytics computed from VERIFIED episode records only.

Scores used here are the oracle-recomputed `verified_score`; the env-reported
score is never aggregated. Rejected episodes are counted separately.
"""

import math
import random

from ..db import Episode


def _iqm(xs):
    v = sorted(xs)
    n = len(v)
    if not n:
        return None
    lo, hi = int(math.floor(0.25 * n)), int(math.ceil(0.75 * n))
    mid = v[lo:hi] or v
    return sum(mid) / len(mid)


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _boot(xs, stat, n=1000, seed=0):
    if len(xs) < 2:
        return [None, None]
    r = random.Random(seed)
    vals = sorted(stat([xs[r.randrange(len(xs))] for _ in xs]) for _ in range(n))
    return [vals[int(0.025 * n)], vals[int(0.975 * n) - 1]]


def _wilson(k, n, z=1.96):
    if n == 0:
        return [None, None]
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [max(0.0, (c - h) / d), min(1.0, (c + h) / d)]


def _rows(db, experiment_id=None, family_prefix=None):
    with db.Session() as s:
        q = s.query(Episode.agent, Episode.family, Episode.verified_score, Episode.verified_cost,
                    Episode.verdict, Episode.collapsed, Episode.unserved_mwh, Episode.shed_mwh,
                    Episode.demand_mwh, Episode.cascade_steps, Episode.lines_tripped,
                    Episode.invalid_steps, Episode.steps, Episode.seed, Episode.hidden_index,
                    Episode.experiment_id)
        if experiment_id:
            q = q.filter(Episode.experiment_id == experiment_id)
        rows = q.all()
    if family_prefix:
        rows = [r for r in rows if r.family.startswith(family_prefix)]
    return rows


def aggregate(rows):
    ok = [r for r in rows if r.verdict == "accepted" and r.verified_score is not None]
    sc = [int(r.verified_score) for r in ok]
    cost = [int(r.verified_cost) for r in ok if r.verified_cost is not None]
    col = sum(1 for r in ok if r.collapsed)
    dem = sum(r.demand_mwh for r in ok)
    return dict(
        n=len(ok), rejected=len(rows) - len(ok),
        mean_score=_mean(sc), iqm_score=_iqm(sc), iqm_ci=_boot(sc, _iqm),
        median_score=sorted(sc)[len(sc) // 2] if sc else None,
        mean_cost=_mean(cost), collapse_rate=col / len(ok) if ok else None,
        collapse_ci=_wilson(col, len(ok)),
        unserved_mwh=_mean([r.unserved_mwh for r in ok]),
        unserved_pct=(100.0 * sum(r.unserved_mwh for r in ok) / dem) if dem else None,
        shed_mwh=_mean([r.shed_mwh for r in ok]),
        cascade_steps=_mean([r.cascade_steps for r in ok]),
        lines_tripped=_mean([r.lines_tripped for r in ok]),
        invalid_rate=(sum(r.invalid_steps for r in ok) / max(1, sum(r.steps for r in ok))) if ok else None,
    )


def summary(db, experiment_id=None, group="family"):
    rows = _rows(db, experiment_id)
    groups = {}
    for r in rows:
        fam = r.family if group == "family" else ("adversarial" if r.family.startswith("adv:") else r.family)
        groups.setdefault((r.agent, fam), []).append(r)
    out = []
    for (agent, fam), rs in sorted(groups.items()):
        a = aggregate(rs)
        a.update(agent=agent, family=fam)
        out.append(a)
    return out


def scenario_matrix(db, experiment_id=None):
    rows = [r for r in _rows(db, experiment_id) if r.family.startswith("adv:")]
    cells = {}
    for r in rows:
        cells.setdefault((r.family[4:], r.agent), []).append(r)
    out = []
    for (scn, agent), rs in sorted(cells.items()):
        a = aggregate(rs)
        out.append(dict(scenario=scn, agent=agent, n=a["n"], iqm_score=a["iqm_score"],
                        collapse_rate=a["collapse_rate"], unserved_pct=a["unserved_pct"],
                        mean_cost=a["mean_cost"]))
    return out


def leaderboard(db, family_prefix=None):
    rows = _rows(db, family_prefix=family_prefix)
    by = {}
    for r in rows:
        by.setdefault(r.agent, []).append(r)
    board = []
    for agent, rs in by.items():
        a = aggregate(rs)
        a["agent"] = agent
        board.append(a)
    board.sort(key=lambda x: (x["iqm_score"] is None, -(x["iqm_score"] or 0)))
    for k, b in enumerate(board):
        b["rank"] = k + 1
    return board


def paired(db, a, b, experiment_id=None):
    """Seed-paired comparison of two agents (only public-seed or hidden-index pairs)."""
    rows = [r for r in _rows(db, experiment_id) if r.verdict == "accepted"]
    key = lambda r: (r.family, r.seed, r.hidden_index)
    A = {key(r): int(r.verified_score) for r in rows if r.agent == a}
    B = {key(r): int(r.verified_score) for r in rows if r.agent == b}
    common = sorted(set(A) & set(B), key=str)
    if not common:
        return dict(n=0, win_rate=None, mean_diff=None)
    diffs = [A[k] - B[k] for k in common]
    wins = sum(1.0 if d > 0 else 0.5 if d == 0 else 0.0 for d in diffs)
    return dict(n=len(common), win_rate=wins / len(common), mean_diff=_mean(diffs),
                diff_ci=_boot(diffs, _mean))
