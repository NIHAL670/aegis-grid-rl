"""Agent registry (common interface: reset(obs, static) / act(obs) -> action)."""

from .planner import ModelBasedAgent, PlannerAgent
from .simple import GreedyAgent, HeuristicAgent, RandomAgent

AGENTS = {a.name: a for a in (RandomAgent, GreedyAgent, HeuristicAgent, ModelBasedAgent, PlannerAgent)}


def make_agent(name, seed=0, **params):
    if name not in AGENTS:
        raise KeyError("unknown agent %r" % name)
    return AGENTS[name](seed, **params)


def catalog():
    return [dict(name=a.name, description=a.description, exposes=a.exposes,
                 params=dict(a.params)) for a in AGENTS.values()]
