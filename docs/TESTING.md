# Testing

```bash
cd backend
python -m pytest tests -q                                   # 214 tests, ~3.5 min on a laptop
HYPOTHESIS_PROFILE=thorough python -m pytest tests/test_properties.py tests/test_core_numerics.py
cd ../frontend && npm run typecheck && npm run build && npm test
```

## Suites

| file | what it guarantees |
|---|---|
| `test_core_numerics.py` | SplitMix64 published vectors; RNG input validation; Hypothesis: Bareiss inverse exact (A·adj = det·I), half-even rounding equals `round(Fraction)`, env allocation equals the oracle's Fraction-based allocation, DFS islands equal union-find |
| `test_differential.py` | env vs oracle bit-identical (every state hash, reward and component) on **all 35 families**, malformed play, and full-horizon heuristic runs |
| `test_adversarial_scenarios.py` | each of the **33 adversarial scenarios** builds, its specific mechanism demonstrably fires (e.g. stale meters freeze, N-2 trips two lines in the same step, island split yields ≥ 2 islands), and env and oracle agree under heuristic control |
| `test_edge_cases.py` | 30+ validation and lifecycle edges: bool/float/NaN/Inf/oversize/unknown keys, ramp boundaries, min up/down, stop-with-dispatch, crew duplicates and over-subscription, fuel tank capacity, shedding bounded by *measured* (not hidden) load, NumPy actions accepted, step before reset or after end, reset determinism, observation aliasing, space containment, invalid = hold + penalty, collapse penalty dominance |
| `test_properties.py` | Hypothesis over random seeds × all families × policies × malformed rates: oracle invariants (power balance per island, cost ledger, inventories, state-of-charge bounds, unit bounds, UFLS bounds, island closure, step-loss bound), exact reward decomposition, physical bounds, **fuzzed arbitrary JSON actions never crash and env/oracle still agree**, consistent validation errors |
| `test_metamorphic.py` | exogenous series independent of actions; flows invariant to slack choice; superposition; topology shared across families; log replay reproduces the chain; disabling the adversary removes attack trips; unused battery failure has no effect; shedding moves cost from unserved to shed |
| `test_verifier.py` | honest accepted; forged claims flagged and ignored; tampered trace located to the exact step; tampered action rejected; 8 malformed-submission classes |
| `test_regression.py` | the bugs below, plus frozen golden hashes (behavioural drift fails) |
| `test_api.py` | auth (401/403, expired or forged JWT), role enforcement, **no hidden state in any payload**, cross-session isolation, concurrent sessions equal solo runs, agent-token scope, strict server-side validation (422, no step), hidden seed never exposed yet verifiable, verification + determinism + tamper via HTTP, WebSocket stream and resume, experiments + analytics, config validation |
| `test_bus.py` | in-memory bus, and the Redis bus via fakeredis |

## Bugs found during development (each has a regression test)

1. **Output-list aliasing in the power-balance ledger.** Found by the
   oracle's independent invariant, even though env and oracle agreed
   bit-for-bit. The per-step output list was stored into state and then
   mutated by start-up completion. Fixed by copying the list
   (`test_bug1_*`).
2. **Heuristic re-order point shorter than the coal lead time.** Found during
   baseline calibration: coal stocked out at t=55 although tank room existed.
   The re-order point now covers lead time plus a margin (`test_bug2_*`).
3. **Auth layer read process-global default settings.** Found by
   `test_api.py`: configured API keys and the JWT secret were silently
   ignored, so the dev keys stayed valid. Settings are now injected from the
   app instance
   (`test_regression_custom_keys_honoured_and_dev_keys_rejected`).
4. **WebSocket resume mixed frame indices and frame times.** Found in review.
   Resume now de-duplicates by `t` (`test_bug3_*`,
   `test_websocket_stream_and_resume`).

5. **Timestamps serialized without a UTC offset.** Found in browser
   verification: SQLite returns naive datetimes, so a run started minutes
   earlier showed "6h ago" in UTC+5:30. Timestamps are now always emitted
   with an offset (`test_regression_timestamps_carry_utc_offset`).
6. **Grid nodes sometimes hidden (frontend).** Found in browser verification
   on the Replay page. React Flow v12 hides nodes until they are measured,
   and keeps the measurements via `onNodesChange`; rebuilding the node array
   every frame dropped them. Nodes now keep a stable identity
   (`useNodesState`) and per-frame data flows through React context. This
   was verified manually in the browser; there is no automated browser test
   for it yet.
7. **Weak secrets accepted.** Found via PyJWT's `InsecureKeyLengthWarning`
   during the container test run. HS256 secrets under 32 bytes and
   hidden-evaluation keys under 16 bytes are now refused at startup
   (`test_weak_secrets_refused_at_startup`).

## Docker Compose verification (done)

The full stack (postgres, redis, backend, nginx frontend) was built and run
with Docker Compose:

- **`scripts/compose_smoke.py --phase main`: 22/22 checks through nginx.**
  - PostgreSQL and Redis are the live backends.
  - Roles are enforced.
  - WebSocket backlog, resume and live streaming work through the upgrade
    proxy.
  - Episodes are oracle-verified, and the determinism check passes inside
    the Linux container.
  - Tampering is rejected at the exact step.
  - Hidden seeds are never exposed.
  - Experiments run in spawned worker processes.
- **`--phase persist`: 4/4 after `docker compose restart backend`.** Data
  survived in PostgreSQL and re-verifies.
- **`docker compose --profile test run --rm tests`: 214 passed** on Linux /
  Python 3.11. The golden hash fixtures, generated on Windows / Python 3.10,
  match bit-for-bit, so cross-platform determinism is demonstrated rather
  than assumed.

## Known gaps (honest status)

- The pytest suite itself runs against SQLite and fakeredis. Real PostgreSQL
  and Redis are covered by the Compose smoke test above, not by pytest.
- Frontend tests are unit-level (`vitest`); the UI was verified manually in a
  browser against both the dev server and the nginx production build. There
  is no Playwright suite.
