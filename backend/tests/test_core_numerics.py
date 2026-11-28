"""Trusted-base and numerical-kernel tests (property-based with Hypothesis)."""

from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aegis.core import oracle
from aegis.core.powerflow import alloc, bareiss_inverse, islands, round_half_even
from aegis.core.rng import h64, noise, splitmix64_next, uniform


def test_splitmix64_published_vectors():
    s, out = 0, []
    for _ in range(3):
        s, o = splitmix64_next(s)
        out.append(o)
    assert out == [0xE220A8397B1DCDAF, 0x6E789E6AA1B965F4, 0x06C45D188009454F]


@pytest.mark.parametrize("bad", [-1, 2 ** 64, 1.5, True, "x", None])
def test_rng_rejects_bad_words(bad):
    with pytest.raises(ValueError):
        h64(bad)


@given(st.integers(-10 ** 6, 10 ** 6), st.integers(-10 ** 6, 10 ** 6), st.integers(0, 2 ** 40))
def test_uniform_within_bounds(a, b, w):
    lo, hi = min(a, b), max(a, b)
    assert lo <= uniform(lo, hi, w) <= hi


@given(st.integers(0, 1000), st.integers(0, 2 ** 40))
def test_noise_support(scale, w):
    v = noise(scale, w)
    assert -2 * scale <= v <= 2 * scale


@given(st.integers(-10 ** 12, 10 ** 12), st.integers(1, 10 ** 9))
def test_round_half_even_matches_fraction_round(num, den):
    assert round_half_even(num, den) == round(Fraction(num, den))


def _spd(draw_edges, n, extra):
    A = [[0] * n for _ in range(n)]
    for i, j, b in draw_edges:
        if i == j:
            continue
        A[i][i] += b
        A[j][j] += b
        A[i][j] -= b
        A[j][i] -= b
    for i in range(n):
        A[i][i] += extra[i]
    return A


@given(st.integers(2, 9).flatmap(lambda n: st.tuples(
    st.just(n),
    st.lists(st.tuples(st.integers(0, n - 1), st.integers(0, n - 1), st.integers(1, 40)), max_size=30),
    st.lists(st.integers(1, 30), min_size=n, max_size=n))))
def test_bareiss_inverse_is_exact(case):
    n, edges, extra = case
    A = _spd(edges, n, extra)
    det, adj = bareiss_inverse(A)
    assert det > 0
    for i in range(n):
        for j in range(n):
            assert sum(A[i][k] * adj[k][j] for k in range(n)) == (det if i == j else 0)


@given(st.integers(0, 5000), st.lists(st.integers(0, 2000), min_size=1, max_size=20))
def test_alloc_equals_independent_share(total, weights):
    if total > sum(weights):
        total = sum(weights)
    a, b = alloc(total, weights), oracle.share(total, weights)
    assert a == b
    if sum(weights):
        assert sum(a) == total
        assert all(0 <= x <= w for x, w in zip(a, weights))


@given(st.integers(2, 14).flatmap(lambda n: st.tuples(
    st.just(n), st.lists(st.tuples(st.integers(0, n - 1), st.integers(0, n - 1)), max_size=25))))
def test_islands_dfs_equals_union_find(case):
    n, pairs = case
    edges = [(k, u, v) for k, (u, v) in enumerate(pairs) if u != v]
    assert islands(n, edges) == oracle.components(n, edges)
