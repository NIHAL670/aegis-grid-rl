"""Exact integer DC power flow (env implementation).

For a connected island with buses V and lines E (integer susceptances b_l),
the reduced Laplacian B_r (slack = lowest-index bus) is inverted exactly with
fraction-free (Bareiss) Gauss-Jordan elimination: B_r^-1 = adj(B_r) / det(B_r)
with integer adj and det. For balanced integer injections P the line flows are
    f_l = b_l * (theta_i - theta_j),  theta = adj(B_r) P / det
computed as an exact rational and rounded half-to-even to integer MW.
No floating point is involved anywhere.
"""


def round_half_even(num, den):
    """Exact round(num/den) with ties to even; den > 0."""
    q, r = divmod(num, den)
    twice = 2 * r
    if twice > den or (twice == den and q % 2 == 1):
        q += 1
    return q


def islands(n_bus, lines_in):
    """Connected components. lines_in: iterable of (lid, fr, to).
    Returns list of (buses_sorted_tuple, lines_sorted_tuple), ordered by
    smallest bus id."""
    adj = [[] for _ in range(n_bus)]
    for lid, u, v in lines_in:
        adj[u].append((v, lid))
        adj[v].append((u, lid))
    seen = [False] * n_bus
    out = []
    for s in range(n_bus):
        if seen[s]:
            continue
        stack, comp, lids = [s], [], set()
        seen[s] = True
        while stack:
            u = stack.pop()
            comp.append(u)
            for v, lid in adj[u]:
                lids.add(lid)
                if not seen[v]:
                    seen[v] = True
                    stack.append(v)
        out.append((tuple(sorted(comp)), tuple(sorted(lids))))
    return out


def bareiss_inverse(A):
    """Fraction-free Gauss-Jordan on [A | I]. Returns (det, adj) with
    A @ adj == det * I. A must have nonzero leading principal minors
    (true for the SPD reduced Laplacian of a connected island)."""
    n = len(A)
    M = [list(A[i]) + [1 if i == j else 0 for j in range(n)] for i in range(n)]
    prev = 1
    w = 2 * n
    for k in range(n):
        rk = M[k]
        p = rk[k]
        if p == 0:
            raise ZeroDivisionError("singular pivot")
        for i in range(n):
            if i == k:
                continue
            ri = M[i]
            f = ri[k]
            if f == 0:
                if p != prev:
                    for j in range(w):
                        ri[j] = ri[j] * p // prev
                continue
            for j in range(w):
                ri[j] = (p * ri[j] - f * rk[j]) // prev
        prev = p
    det = M[n - 1][n - 1]
    adj = [row[n:] for row in M]
    return det, adj


class IslandSolver:
    """Precomputed exact flow coefficients for one island topology."""

    __slots__ = ("buses", "lines", "den", "coef", "index")

    def __init__(self, buses, line_ids, line_tab):
        self.buses = buses
        self.lines = line_ids
        if len(buses) == 1:
            self.den, self.coef, self.index = 1, {}, {}
            return
        slack = buses[0]
        red = buses[1:]
        index = {b: k for k, b in enumerate(red)}
        n = len(red)
        B = [[0] * n for _ in range(n)]
        for lid in line_ids:
            u, v, b = line_tab[lid]
            iu, iv = index.get(u), index.get(v)
            if iu is not None:
                B[iu][iu] += b
            if iv is not None:
                B[iv][iv] += b
            if iu is not None and iv is not None:
                B[iu][iv] -= b
                B[iv][iu] -= b
        det, adj = bareiss_inverse(B)
        zero = [0] * n
        coef = {}
        for lid in line_ids:
            u, v, b = line_tab[lid]
            ru = adj[index[u]] if u != slack else zero
            rv = adj[index[v]] if v != slack else zero
            coef[lid] = [b * (ru[k] - rv[k]) for k in range(n)]
        self.den, self.coef, self.index = det, coef, index

    def flows(self, inj):
        """inj: dict bus->MW (balanced within the island)."""
        if not self.coef:
            return {}
        p = [inj.get(b, 0) for b in self.buses[1:]]
        out = {}
        for lid, c in self.coef.items():
            num = 0
            for ck, pk in zip(c, p):
                if pk:
                    num += ck * pk
            out[lid] = round_half_even(num, self.den)
        return out


_CACHE = {}
_CACHE_MAX = 4096


def solver_for(topo_key, buses, line_ids, line_tab):
    key = (topo_key, buses, line_ids)
    s = _CACHE.get(key)
    if s is None:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        s = IslandSolver(buses, line_ids, line_tab)
        _CACHE[key] = s
    return s


def alloc(total, weights):
    """Largest-remainder proportional allocation of `total` over `weights`
    (non-negative ints, total <= sum). Ties -> lower index. Exact."""
    W = sum(weights)
    if total <= 0 or W <= 0:
        return [0] * len(weights)
    shares = [total * w // W for w in weights]
    rem = total - sum(shares)
    if rem:
        order = sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % W), i))
        for i in order[:rem]:
            shares[i] += 1
    return shares
