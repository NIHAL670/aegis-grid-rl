"""Shared test helpers: random valid / malformed action generators."""

import copy
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aegis.core import spec as S  # noqa: E402
from aegis.core.env import GridEnv  # noqa: E402


def random_action(obs, r, p_shed=0.2, p_switch=0.01, p_crew=0.3, p_fuel=0.05):
    """A random action that is VALID by construction (uses advertised masks)."""
    a = {"dispatch": [r.randint(lo, hi) for lo, hi in zip(obs["gen_lo"], obs["gen_hi"])]}
    commit = [0] * S.N_GEN
    for g in range(S.N_GEN):
        if obs["gen_can_start"][g] and r.random() < 0.08:
            commit[g] = S.START
        elif obs["gen_can_stop"][g] and r.random() < 0.03:
            commit[g] = S.STOP
            a["dispatch"][g] = 0
    a["commit"] = commit
    a["storage"] = [r.randint(lo, hi) for lo, hi in zip(obs["bat_lo"], obs["bat_hi"])]
    if r.random() < p_shed:
        a["shed"] = [r.randint(0, x // 4) for x in obs["bus_load"]]
    sw = [0] * S.N_LINE
    for l in range(S.N_LINE):
        if r.random() < p_switch:
            st = obs["line_status"][l]
            sw[l] = S.SW_OPEN if st == S.LINE_IN else (S.SW_CLOSE if st == S.LINE_OPEN else 0)
    a["switch"] = sw
    crew = []
    for _ in range(obs["crews_available"]):
        if r.random() < p_crew:
            dmg = [l for l in range(S.N_LINE) if obs["line_status"][l] == S.LINE_DAMAGED
                   and obs["line_repair"][l] == 0]
            off = [g for g in range(S.N_GEN) if obs["gen_status"][g] == S.OFF and commit[g] == 0]
            ch = r.random()
            if ch < 0.5 and dmg:
                item = [1, r.choice(dmg)]
            elif ch < 0.7 and off:
                item = [2, r.choice(off)]
            else:
                item = [3, r.randrange(S.N_LINE)]
            if item not in crew:
                crew.append(item)
    a["crew"] = crew
    fuel = [0] * S.N_GEN
    if r.random() < p_fuel:
        fueled = [g for g in range(S.N_GEN) if obs["gen_fuel"][g] >= 0
                  and obs["gen_status"][g] is not None]
        g = r.choice(fueled)
        fuel[g] = r.randint(1, 300)
    a["fuel"] = fuel
    return a


def corrupt(a, r):
    """Turn an action into one of many malformed variants."""
    b = copy.deepcopy(a)
    k = r.randrange(9)
    if k == 0:
        b["dispatch"][r.randrange(S.N_GEN)] = 1.5
    elif k == 1:
        b["bogus"] = 1
    elif k == 2:
        b["commit"] = [3] * S.N_GEN
    elif k == 3:
        b["dispatch"] = b["dispatch"][:-1]
    elif k == 4:
        b["storage"] = [10 ** 9] * S.N_BAT
    elif k == 5:
        b["crew"] = [[9, 0]]
    elif k == 6:
        b["dispatch"][0] = True
    elif k == 7:
        b = None
    else:
        b["shed"] = [-1] * S.N_BUS
    return b


def play(seed, family="train", rng_seed=0, bad=0.0, policy=None, max_steps=None, scenario=None):
    r = random.Random(rng_seed)
    env = GridEnv()
    opts = {"family": family}
    if scenario is not None:
        opts["scenario"] = scenario
    obs, info = env.reset(seed=seed, options=opts)
    infos = []
    done = False
    while not done:
        a = policy(obs, r) if policy else random_action(obs, r)
        if bad and r.random() < bad:
            a = corrupt(a, r)
        obs, rew, te, tr, inf = env.step(a)
        inf["obs"], inf["reward"] = obs, rew
        infos.append(inf)
        done = te or tr
        if max_steps and len(infos) >= max_steps:
            break
    return env, infos
