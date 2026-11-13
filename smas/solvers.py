"""Scenarios S1, S2 and S4 on one SlotProblem (S3 lives in ``consensus``).

S1  selfish, uncoordinated: p_i = BR_i(c); a breaker scales every load by the
    same factor if the import cap is exceeded.
S2  generalized Nash equilibrium of the bill-sharing game (decision A1):
        u_i(p_i, p_-i) = comfort_i(p_i) - p_i * [Bill(P) - Bill(0)] / P,     sum p <= P_max + L
    Consumers share, pro rata, the INCREMENTAL cost they cause. Bill(0) is the cost
    the building pays with no consumption at all (battery charging at night): it
    belongs to the EnergyAgent, not to whoever consumes first. (Revision of
    2026-11-13, found by the deviation test: with the plain average cost, the
    first watt inherited the whole battery bill and the payoff was discontinuous.)
    solved by sequential best responses (Gauss-Seidel) over several play
    orders, and CERTIFIED by an exact unilateral-deviation test.
S4  social optimum max W s.t. coupling cap, from the KKT conditions by
    bisection on the internal price; validated against SciPy SLSQP in tests.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .problem import SlotProblem

_BISECT = 200


# ---------------------------------------------------------------------- S1
def solve_selfish(pb: SlotProblem) -> tuple[np.ndarray, dict]:
    p = pb.demand(pb.tariff)
    total, cap = float(p.sum()), pb.load_cap
    breaker = total > cap + 1e-12
    if breaker:
        p_min = pb.p_min()
        flex = p - p_min
        f = (cap - p_min.sum()) / max(flex.sum(), 1e-12)          # scale the flexible part only
        p = p_min + f * flex
    return p, {"breaker_tripped": breaker}


# ---------------------------------------------------------------------- S4
@dataclass
class OptimumResult:
    p: np.ndarray
    price: float               # pi* = marginal real cost + cap multiplier
    cap_multiplier: float
    supply: float              # grid import s


def solve_optimum(pb: SlotProblem) -> OptimumResult:
    """KKT: every consumer at BR(pi*); supply s*(pi*); sum p = L + s*(pi*) (excess = 0)."""
    cm, c, L = pb.cost, pb.tariff, pb.local_supply

    def excess(pi: float) -> float:
        return float(pb.demand(pi).sum()) - L - cm.supply_response(pi, c)

    if excess(0.0) <= 0.0:                     # local supply covers the unpriced demand
        p = pb.demand(0.0)
        return OptimumResult(p, 0.0, 0.0, pb.grid_import(p))
    lo, hi = 0.0, max(1.0, c)
    while excess(hi) > 0.0:
        hi *= 2.0
        if hi > 1e9:
            raise RuntimeError("no finite clearing price (infeasible slot?)")
    for _ in range(_BISECT):
        mid = 0.5 * (lo + hi)
        if excess(mid) > 0.0:
            lo = mid
        else:
            hi = mid
    pi = hi
    p = pb.demand(pi)
    s = pb.grid_import(p)
    mu = max(0.0, pi - cm.marginal_cost(s, c)) if s >= cm.p_max - 1e-6 else 0.0
    return OptimumResult(p, pi, mu, s)


# ---------------------------------------------------------------------- S2
def _incremental_bill(pb: SlotProblem, P: float) -> float:
    cm, L, c = pb.cost, pb.local_supply, pb.tariff
    return cm.bill_rate(P, L, c) - cm.bill_rate(0.0, L, c)


def bill_share(pb: SlotProblem, p_i: float, rest: float) -> float:
    P = p_i + rest
    if P <= 1e-12:
        return 0.0
    return p_i * _incremental_bill(pb, P) / P


def payoff(pb: SlotProblem, i: int, p_i: float, rest: float) -> float:
    return pb.utilities[i].comfort_value(p_i) - bill_share(pb, p_i, rest)


def _payoff_derivative(pb: SlotProblem, i: int, p_i: float, rest: float) -> float:
    P = max(p_i + rest, 1e-12)
    bill = _incremental_bill(pb, P)
    dbill = pb.cost.bill_marginal(P, pb.local_supply, pb.tariff)
    d_share = bill / P + p_i * (dbill * P - bill) / (P * P)
    return pb.utilities[i].marginal_comfort(p_i) - d_share


def best_response_nash(pb: SlotProblem, i: int, rest: float, grid: int = 64) -> float:
    """GLOBAL argmax of u_i on [p_min, min(p_max, cap - rest)].

    Concavity is not assumed (the bill share p_i * G(P)/P need not be concave in p_i
    when local supply is present): a coarse grid locates the best region, then a
    bisection on the derivative refines inside the bracket around it. The deviation
    test (``max_deviation_gain``) then certifies the result on a denser grid.
    """
    u = pb.utilities[i]
    lo, hi = u.p_min, max(u.p_min, min(u.p_max, pb.load_cap - rest))
    if hi - lo <= 1e-12:
        return lo
    xs = [lo + (hi - lo) * k / grid for k in range(grid + 1)]
    vals = [payoff(pb, i, x, rest) for x in xs]
    k = max(range(len(xs)), key=vals.__getitem__)
    a, b = xs[max(k - 1, 0)], xs[min(k + 1, grid)]
    best_x, best_v = xs[k], vals[k]
    # refine: bisection on the derivative inside [a, b] (the payoff is smooth there)
    if _payoff_derivative(pb, i, a, rest) > 0.0 > _payoff_derivative(pb, i, b, rest):
        for _ in range(80):
            m = 0.5 * (a + b)
            if _payoff_derivative(pb, i, m, rest) > 0.0:
                a = m
            else:
                b = m
        x = 0.5 * (a + b)
        v = payoff(pb, i, x, rest)
        if v >= best_v:
            best_x, best_v = x, v
    return best_x


def max_deviation_gain(pb: SlotProblem, p: np.ndarray, grid: int = 401) -> np.ndarray:
    """Exact-enough best unilateral deviation gain of every player (dense grid + local BR)."""
    total = float(p.sum())
    gains = np.zeros(pb.n)
    for i, u in enumerate(pb.utilities):
        rest = total - p[i]
        hi = max(u.p_min, min(u.p_max, pb.load_cap - rest))
        cands = np.linspace(u.p_min, hi, grid) if hi > u.p_min else np.array([u.p_min])
        cands = np.append(cands, best_response_nash(pb, i, rest))
        base = payoff(pb, i, p[i], rest)
        gains[i] = max(0.0, max(payoff(pb, i, x, rest) for x in cands) - base)
    return gains


@dataclass
class NashResult:
    p: np.ndarray
    sweeps: int
    converged: bool
    max_gain: float
    order: list[int]


def solve_nash(pb: SlotProblem, order: list[int] | None = None, start: np.ndarray | None = None,
               tol: float = 1e-10, max_sweeps: int = 2000) -> NashResult:
    order = list(range(pb.n)) if order is None else list(order)
    p = pb.p_min().astype(float) if start is None else np.array(start, dtype=float)
    converged = False
    sweeps = 0
    for sweeps in range(1, max_sweeps + 1):
        delta = 0.0
        for i in order:
            rest = float(p.sum() - p[i])
            new = best_response_nash(pb, i, rest)
            delta = max(delta, abs(new - p[i]))
            p[i] = new
        if delta < tol:
            converged = True
            break
    gain = float(max_deviation_gain(pb, p).max()) if pb.n else 0.0
    return NashResult(p, sweeps, converged, gain, order)


def solve_nash_orders(pb: SlotProblem, n_orders: int = 20, seed: int = 0) -> list[NashResult]:
    """GNE are generally not unique: explore several play orders (worst one is reported)."""
    rng = np.random.default_rng(seed)
    out = []
    for k in range(n_orders):
        order = list(range(pb.n)) if k == 0 else list(rng.permutation(pb.n))
        out.append(solve_nash(pb, order=order))
    return out
