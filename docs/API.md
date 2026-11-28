# API reference (`/api/v1`)

Interactive OpenAPI docs are served at `/docs` by the running backend.

## Authentication

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/token \
  -H 'Content-Type: application/json' -d '{"api_key":"dev-researcher-key"}' | jq -r .access_token)
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/agents
```

API keys come from `AEGIS_API_KEYS` (`name:role:key,...`) and are exchanged
for HS256 JWTs. WebSockets pass the token as `?token=`. Every endpoint except
`/health` and `/auth/token` requires a token.

**Status codes:**

- `401`: missing, invalid or expired token.
- `403`: role not permitted.
- `404`: not found, or another user's resource (existence is not revealed).
- `409`: lifecycle conflict.
- `422`: validation error.
- `429`: too many active sessions.

## Endpoints

| Method & path | Roles | Description |
|---|---|---|
| `GET /health` | public | status of database and event bus |
| `POST /auth/token` · `GET /auth/me` | public · any | exchange key / introspect |
| `GET /system/info` | admin, researcher, verifier | versions, backends, hidden-eval flag, counts |
| `GET /system/config` · `PUT /system/config` | read · admin | runtime settings (bounded, validated) |
| `GET /agents` | read | baseline catalog (description, what each exposes, params) |
| `GET /scenarios` | read | families and adversarial catalog (public descriptions only) |
| `GET /topology/{seed}` | read | public static grid for a public seed |
| `GET /spaces` | any | Gymnasium observation/action space description |
| `POST /simulations` | admin, researcher | `{agent, family, seed \| hidden_index, speed?}`; `agent` may be `external` |
| `GET /simulations` · `GET /simulations/{id}` | owner | summary + public static (no seed for hidden runs) |
| `GET /simulations/{id}/frames?since=N` | owner | observation-derived frames |
| `GET /simulations/{id}/observation` | owner, scoped agent | current observation |
| `POST /simulations/{id}/step` | owner | one step with the baseline agent |
| `POST /simulations/{id}/start` `/pause` `/stop` · `DELETE` | owner | autoplay lifecycle |
| `POST /simulations/{id}/action` | owner, scoped agent | `{action, strict=true}`; strict → 422 with error codes and no step |
| `POST /simulations/{id}/agent-token` | owner | mint a token scoped to this external simulation |
| `POST /experiments` | admin, researcher | `{name, agents[], families[], seeds[] \| hidden{n,set}}` |
| `GET /experiments` · `/experiments/{id}` · `POST /experiments/{id}/cancel` | read / owner | progress + verified summary |
| `GET /episodes?agent&family&experiment_id` · `/episodes/{id}` | read (researcher: own) | episode metadata + verified metrics |
| `GET /episodes/{id}/frames?start&end` | read | replay frames with the logged canonical action |
| `GET /episodes/{id}/export` | read | canonical episode (`aegis-episode/1`) + SHA-256 |
| `POST /verification/episodes/{id}` | admin, verifier | oracle replay vs stored env trace (claims compared) |
| `POST /verification/episodes/{id}/determinism` | admin, verifier | env re-run + oracle twice + cross-comparison |
| `POST /verification/submit` | admin, verifier | verify an arbitrary submission (public seeds only) |
| `GET /verification/reports[?episode_id]` · `/reports/{id}` | read | report history / details (per-step rewards, chains) |
| `GET /analytics/overview` `/summary` `/scenarios` `/leaderboard` `/paired` | read | aggregates over verified episodes |
| `WS /ws/simulations/{id}?token&since` | owner | `hello`, `frame`, `status`, `finished`, `ping` |
| `WS /ws/experiments/{id}?token` | read | `progress`, `finished`, `ping` |

## Driving an external agent

```python
import httpx
c = httpx.Client(base_url="http://localhost:8000/api/v1")
H = {"Authorization": "Bearer " + c.post("/auth/token", json={"api_key": "dev-researcher-key"}).json()["access_token"]}
sim = c.post("/simulations", json={"agent": "external", "family": "train", "seed": 7}, headers=H).json()
A = {"Authorization": "Bearer " + c.post(f"/simulations/{sim['id']}/agent-token", headers=H).json()["access_token"]}
while True:
    o = c.get(f"/simulations/{sim['id']}/observation", headers=A).json()
    if o["done"]:
        break
    obs = o["observation"]
    action = {"dispatch": [min(max(p, lo), hi) for p, lo, hi in zip(obs["gen_output"], obs["gen_lo"], obs["gen_hi"])]}
    r = c.post(f"/simulations/{sim['id']}/action", json={"action": action}, headers=A)
    r.raise_for_status()   # 422 lists error codes, e.g. E_DISPATCH_BOUNDS
```

When the episode ends, the server replays it with the oracle and stores the
verified result. `GET /simulations/{id}` then shows
`verification.verdict` / `verification.score`.

## Verification submission format

```json
{"env_version": "aegis-grid-1.0.0", "seed": 7, "family": "train",
 "actions": ["{\"dispatch\":[...]}", "..."],
 "commitment": "optional scenario sha256", "trace": [{"chain": "...", "reward": 0}],
 "claims": {"score": 0}}
```

**Rejection reasons:**

- `version_mismatch`
- `bad_seed_or_family`
- `action_not_text`, `action_not_canonical`, `action_too_large`
- `incomplete_episode`, `actions_after_termination`
- `commitment_mismatch`
- `trace_mismatch` (with the first diverging step)
- `oracle_invariant_failure`

A `claim_mismatch` is reported but never trusted: the oracle's score always
stands.
