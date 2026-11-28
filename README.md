# AEGIS — Grid RL research & verification platform

AEGIS is a full-stack research platform for reinforcement learning on a
long-horizon, partially observable, adversarial power-grid control task, with
**independent deterministic verification** of every episode.

| Layer | Stack |
|---|---|
| Simulator | Python, Gymnasium `Dict` spaces, exact integer DC power flow, counter-based RNG |
| Verifier | Independent oracle (rational-arithmetic power flow), SHA-256 hash chains, invariants |
| Agents | random · greedy · heuristic · model-based (PyTorch SCED) · planner, one interface |
| Backend | FastAPI (`/api/v1`), WebSockets, SQLAlchemy (SQLite / PostgreSQL), Redis pub/sub |
| Frontend | React + TypeScript + Vite, Tailwind + shadcn-style Radix components, Recharts, React Flow, Zustand, TanStack Query |
| Infra | Docker Compose (postgres, redis, backend, nginx frontend) |

## What's in the box

- **AegisGrid-v1**: 32 buses in 4 areas, 48 lines, 16 units (coal, gas,
  peaker, hydro, wind), 3 batteries and 3 repair crews, over a 168-hour
  horizon. It models:
  - partial observability: unmetered and stale lines, a spoofable meter,
    forecast error, and hidden equipment health;
  - fuel lead times and an emissions cap;
  - unit commitment with minimum up/down times;
  - protection-driven cascading failures and islanding with under-frequency
    load shedding;
  - a state-adaptive adversary that trips the most-loaded line.

  See [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md).
- **33 adversarial scenarios** (`adv:*`) plus `train`/`test` distributions,
  and HMAC-protected hidden evaluation seeds.
- **Deterministic verification.** `oracle.py` re-derives every state hash from
  `(seed, family, action log)` using different algorithms from the simulator.
  Client-reported rewards are never trusted.
- **Eight pages:**
  1. Overview
  2. Live Simulation (React Flow grid over WebSocket)
  3. Agent Laboratory
  4. Verification Center (including a tamper lab)
  5. Adversarial Scenario Lab
  6. Benchmark Analytics
  7. Episode Replay Studio
  8. System Configuration

## Quick start (local, no Docker)

Requires Python ≥ 3.10 and Node ≥ 20.

```bash
cd backend
pip install -r requirements.txt          # CPU torch: add --index-url https://download.pytorch.org/whl/cpu
python run_dev.py                         # http://127.0.0.1:8000 (SQLite + local hidden-eval key)

cd ../frontend
npm install
npm run dev                               # http://localhost:5173 (proxies /api to :8000)
```

Sign in with a development key:

| Key | Role |
|---|---|
| `dev-admin-key` | admin |
| `dev-researcher-key` | researcher |
| `dev-verifier-key` | verifier |

**These keys are for local development only.** The UI and `/api/v1/system/info`
warn while they are active.

## Quick start (Docker Compose)

```bash
cp .env.example .env        # set AEGIS_JWT_SECRET, AEGIS_API_KEYS, AEGIS_EVAL_KEY, POSTGRES_PASSWORD
docker compose up --build   # UI http://localhost:8080 · API http://localhost:8000/docs
docker compose --profile test run --rm tests
python scripts/compose_smoke.py --phase main   # 22 end-to-end checks through nginx (pip install httpx websockets)
```

The stack has been verified end to end: 22/22 smoke checks, 4/4 persistence
checks across a backend restart, and 214/214 tests inside the container. See
[docs/TESTING.md](docs/TESTING.md).

## Tests

```bash
cd backend && python -m pytest tests -q                         # 214 tests, ~3.5 min
HYPOTHESIS_PROFILE=thorough python -m pytest tests/test_properties.py
cd frontend && npm run typecheck && npm run build && npm test
```

The test suites, and what each one guarantees, are described in
[docs/TESTING.md](docs/TESTING.md).

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, data flow, trust
  boundaries
- [docs/API.md](docs/API.md): REST and WebSocket reference, roles, examples
- [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md): the formal MDP specification and
  scenario library
- [docs/TESTING.md](docs/TESTING.md): test strategy and the bugs it found
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md): configuration, hardening, scaling
  limits

## Author

**Nihal Yadav** · [@NIHAL670](https://github.com/NIHAL670)
