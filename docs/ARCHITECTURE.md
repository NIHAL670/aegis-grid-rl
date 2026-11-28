# Architecture

```
 Browser (React/TS)                     FastAPI backend (single API process)
 ┌──────────────────────┐   REST /api/v1  ┌───────────────────────────────────────────────┐
 │ 8 pages, TanStack Q  │ ──────────────▶ │ routes ─ security (JWT, roles, sim-scoped)    │
 │ Zustand auth store   │                 │   │                                           │
 │ useSimulationStream  │ ◀── WebSocket ─ │ SimulationManager ── Session{GridEnv, Agent}  │
 │ (reconnect + resume) │   frames        │   │ step → frame(obs+info only) → EventBus    │
 └──────────────────────┘                 │ ExperimentManager ── ProcessPool workers      │
                                          │   │   run_headless → oracle verify → persist  │
                                          │ Verification service ── core.verifier/oracle  │
                                          │ Analytics (verified scores only)              │
                                          └──────┬──────────────────────┬─────────────────┘
                                                 │ SQLAlchemy           │ pub/sub
                                          SQLite / PostgreSQL      Memory / Redis
```

## Packages (backend/aegis)

| module | role |
|---|---|
| `core/spec.py` | public constants, loss bound, termination penalty |
| `core/rng.py` | isolated counter-based random streams |
| `core/scenario.py` | seed → public topology + hidden parameters; families, 33 adversarial scenarios, HMAC hidden seeds, commitments |
| `core/powerflow.py` | exact integer DC power flow (Bareiss), islands, largest-remainder allocation |
| `core/env.py` | `GridEnv(gymnasium.Env)`: stateful simulator, observation construction |
| `core/oracle.py` | independent functional re-implementation plus invariant ledgers |
| `core/verifier.py` | strict submission verification (canonical actions, trace comparison, claims) |
| `core/canon.py` | canonical JSON, hash chaining, action wire encoding |
| `agents/*` | baselines behind one interface; `gridmodel.py` holds the PyTorch SCED solver |
| `services/simulations.py` | session lifecycle, autoplay, completion, persistence and verification |
| `services/experiments.py` | batch runs in spawn-based worker processes |
| `services/episodes.py` | frame builder (observation-only), seed resolution, persistence |
| `services/analytics.py` | IQM, bootstrap CIs, Wilson intervals, paired comparisons |
| `services/bus.py` | `MemoryBus` / `RedisBus` |
| `api/app.py` | versioned REST and WebSocket routes |
| `security.py` | API key → JWT, roles, agent tokens scoped to one simulation |
| `db.py` | models: Experiment, Episode, VerificationReport, ConfigEntry |

## Trust boundaries

1. **Agents see only observations and public static data.** Frames streamed
   to the UI are built from the observation plus step alarms (`make_frame`),
   never from env internals, so unmetered lines have no flow anywhere in the
   UI. A key-level scan for hidden-state names over all API payloads is part
   of the test suite.
2. **Scores come only from the oracle.**
   - Every finished episode is replayed by `core.oracle` before it is stored.
   - Analytics aggregate `verified_score` only.
   - Rewards reported by the env or a client are stored as "untrusted" and
     compared against the oracle.
3. **Roles are separated.**
   - Agents (sim-scoped tokens) can only read their simulation's observation
     and submit actions.
   - Verifiers can verify but not run simulations.
   - Researchers can only see their own sessions, episodes and experiments.
   - Only admins can change runtime configuration.
4. **Hidden seeds stay on the server.** They are derived per request from
   `AEGIS_EVAL_KEY` with HMAC. Only `(hidden_set, hidden_index)` is stored;
   seeds never appear in any response or export.
5. **Sessions are isolated.** Each session owns its own env and agent
   objects. The only process-global cache memoizes pure functions of *public*
   topology (power-flow matrices). Tests interleave sessions and compare the
   results with solo runs.

## Determinism

- **Simulator:** integer arithmetic and counter-based RNG make it
  bit-identical across platforms and Python versions.
- **Agents:** run single-threaded. PyTorch SCED uses float64 with
  `torch.set_num_threads(1)`.
- **Verification** depends only on the logged canonical action text, so
  agent nondeterminism cannot affect it.

## Live streaming protocol

1. The client opens `ws /api/v1/ws/simulations/{id}?token=…&since=N`.
2. The server subscribes to the bus *first*, then sends `hello` and the
   backlog `frames[N:]`, then forwards live messages, dropping any frame with
   `t ≤ last sent`.
3. The client reconnects with exponential backoff and `since = frames
   received`. No frame is duplicated or lost; this is covered by
   `test_websocket_stream_and_resume`.
4. Heartbeat pings are sent every 15 s.
