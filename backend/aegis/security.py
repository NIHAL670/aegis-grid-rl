"""Authentication (API key -> JWT) and role-based authorization.

Roles and what they may do:
  admin       everything, including runtime system configuration
  researcher  simulations, experiments, episodes, analytics (own sessions only)
  verifier    verification endpoints, read episode logs; cannot run or step sims
  agent       scoped to ONE simulation: read its observation, submit actions
Agent tokens are minted per simulation and carry a `sim` claim.
"""

import hmac
import time
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, WebSocket, status


ROLES = ("admin", "researcher", "verifier", "agent")
ALGO = "HS256"


@dataclass(frozen=True)
class Principal:
    name: str
    role: str
    sim: str | None = None

    @property
    def is_admin(self):
        return self.role == "admin"


def parse_keys(spec):
    out = []
    for item in (spec or "").split(","):
        item = item.strip()
        if not item:
            continue
        name, role, key = item.split(":", 2)
        if role not in ROLES or role == "agent":
            raise ValueError("invalid role for static API key: %s" % role)
        out.append((name, role, key))
    return out


def authenticate_key(api_key, settings):
    found = None
    for name, role, key in parse_keys(settings.api_keys):
        # constant-time comparison over every configured key
        if hmac.compare_digest(api_key.encode(), key.encode()):
            found = Principal(name=name, role=role)
    return found


def issue_token(principal, settings, ttl_minutes=None):
    s = settings
    now = int(time.time())
    claims = {"sub": principal.name, "role": principal.role, "iat": now,
              "exp": now + 60 * (ttl_minutes or s.jwt_ttl_minutes)}
    if principal.sim:
        claims["sim"] = principal.sim
    return jwt.encode(claims, s.jwt_secret, algorithm=ALGO)


def decode_token(token, settings):
    s = settings
    try:
        c = jwt.decode(token, s.jwt_secret, algorithms=[ALGO], options={"require": ["exp", "sub", "role"]})
    except jwt.PyJWTError:
        return None
    if c.get("role") not in ROLES:
        return None
    return Principal(name=c["sub"], role=c["role"], sim=c.get("sim"))


def _unauthorized(msg="authentication required"):
    return HTTPException(status.HTTP_401_UNAUTHORIZED, msg, headers={"WWW-Authenticate": "Bearer"})


def current_principal(request: Request):
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise _unauthorized()
    # settings come from the app instance (never a process-global default)
    p = decode_token(auth[7:].strip(), request.app.state.settings)
    if p is None:
        raise _unauthorized("invalid or expired token")
    return p


def require(*roles):
    def dep(p: Principal = Depends(current_principal)):
        if p.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "role '%s' not permitted" % p.role)
        return p
    return dep


def ws_principal(ws: WebSocket):
    token = ws.query_params.get("token") or ""
    return decode_token(token, ws.app.state.settings)
