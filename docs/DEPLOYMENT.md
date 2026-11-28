# Deployment

## Configuration (environment variables)

| variable | default | notes |
|---|---|---|
| `AEGIS_DATABASE_URL` | `sqlite:///./aegis.db` | Compose: `postgresql+psycopg://aegis:…@postgres:5432/aegis` |
| `AEGIS_REDIS_URL` | unset (in-process bus) | Compose: `redis://redis:6379/0` |
| `AEGIS_JWT_SECRET` | dev value | **must** be changed; tokens are HS256 |
| `AEGIS_JWT_TTL_MINUTES` | 480 | |
| `AEGIS_API_KEYS` | dev keys | `name:role:key,...`; roles `admin`, `researcher`, `verifier` |
| `AEGIS_EVAL_KEY` | unset | enables hidden evaluation (HMAC-derived seeds); keep it secret |
| `AEGIS_EXPERIMENT_WORKERS` | 2 | spawn-based worker processes; 0 = inline (tests) |
| `AEGIS_CORS_ORIGINS` | localhost dev origins | not needed behind the bundled nginx (same origin) |

Runtime settings (session limit, autoplay speeds, maximum experiment size) are
stored in the database and can be edited by admins in the System
Configuration page or with `PUT /system/config`.

## Docker Compose

```bash
cp .env.example .env   # replace every value
docker compose up --build -d
docker compose logs -f backend
docker compose --profile test run --rm tests
```

Services:

- `postgres` and `redis`, both with health checks.
- `backend`: uvicorn, a non-root user, and a health check.
- `frontend`: nginx serving the built SPA, proxying `/api` (including
  WebSocket upgrade) to the backend.

Ports are bound to 127.0.0.1. Put a TLS-terminating reverse proxy in front for
remote access.

### Verifying a running stack

```bash
pip install httpx websockets
python scripts/compose_smoke.py --phase main      # 22 checks through nginx on :8080
docker compose restart backend
python scripts/compose_smoke.py --phase persist   # 4 checks: data survived in PostgreSQL
```

The main phase checks:

- that PostgreSQL and Redis are the active backends;
- role enforcement;
- WebSocket backlog and resume through nginx's upgrade proxy;
- that a full simulation is oracle-verified;
- a determinism check inside the container;
- tamper rejection at the exact step;
- that hidden seeds are never exposed;
- an experiment run in container worker processes.

### Troubleshooting

`error getting credentials … "docker-credential-desktop": executable file not
found in %PATH%`

This happens on Windows when Docker is invoked from a shell (for example Git
Bash) whose child processes don't inherit Docker Desktop's `resources\bin`
directory. Run Compose from PowerShell, or prepend that directory to `Path` in
the PowerShell session first:

```powershell
$env:Path = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin;" + $env:Path
```

## Hugging Face Spaces (free, single container)

`deploy/huggingface/Dockerfile` builds one image in which FastAPI serves both
`/api` and the built React app on port 7860 (`AEGIS_STATIC_DIR`). Hashed
assets are served from `/assets`, other paths fall back to `index.html`, and
unknown `/api` paths still return JSON 404s.

```powershell
pip install huggingface_hub
hf auth login                          # paste a WRITE token yourself
python scripts/deploy_hf_space.py      # creates <you>/aegis-grid-rl and uploads
```

On first run the script does three things:

1. Generates strong production secrets into `.env.space`. The file is
   gitignored and never uploaded. Sign in to the UI with the key after
   `admin:admin:` in that file.
2. Stores the secrets as encrypted Space secrets.
3. Uploads a clean build context.

Hugging Face then builds the image, which takes about 5–10 minutes the first
time. Re-running redeploys with the same secrets; `--rotate-secrets` issues
new ones.

Verify the live Space:

```powershell
python scripts/compose_smoke.py --base https://<you>-aegis-grid-rl.hf.space --env-file .env.space --expect-db sqlite --expect-bus memory
```

**Limits of the free tier:**

- The disk is ephemeral, so episodes reset when the Space restarts or sleeps
  (after about 48 h without visitors).
- There is no PostgreSQL or Redis; use Compose for persistent deployments.

## Hardening checklist

- Replace `AEGIS_JWT_SECRET`, `AEGIS_API_KEYS` and `POSTGRES_PASSWORD`. The
  UI shows a warning banner while defaults are active.
- Keep `AEGIS_EVAL_KEY` out of the repository. Rotating it changes every
  hidden seed, which is intentional for a new evaluation round.
- Serve over TLS: tokens travel in the `Authorization` header and in the
  WebSocket query string.
- Give external agents only `POST /simulations/{id}/agent-token` tokens,
  which are scoped to one simulation and expire after 2 h.

## Scaling notes (current limits)

- **One API process.** Simulation sessions are in-process objects, so run a
  single uvicorn worker. Horizontal scaling would need sticky routing by
  session ID. The Redis bus already supports fan-out across processes.
- **Experiments** run in a process pool inside the API container. For larger
  sweeps, raise `AEGIS_EXPERIMENT_WORKERS` or move `_run_task` to a dedicated
  queue worker; the task is a pure function of `(agent, seed, family)`.
- **Episode storage.** Frames are stored as JSON, about 0.3–0.6 MB per
  168-step episode.
