"""Unit tests of the mathematical core (utility, cost, S1, S2, S4, S3).

Random problems are drawn in the parameter ranges of the building, so that
the solvers are checked beyond the hand-picked cases.
"""
from __future__ import annotations

import numpy as np
import pytest
from scipy.optimize import minimize

from smas.consensus import (algebraic_connectivity, complete, is_connected, make_graph,
                            metropolis_weights, ring, run_consensus)
from smas.cost import CostModel
from smas.metrics import jain, normalised_loss, price_of_anarchy
from smas.problem import SlotProblem
from smas.solvers import (max_deviation_gain, solve_nash, solve_nash_orders, solve_optimum,
                          solve_selfish)
from smas.utility import QuadraticComfortUtility


def random_problem(seed: int, n: int = 10, tight: bool = True) -> SlotProblem:
    rng = np.random.default_rng(seed)
    utils = []
    for _ in range(n):
        beta = rng.uniform(0.3, 1.5)
        a0 = rng.uniform(14, 19)
        utils.append(QuadraticComfortUtility(weight=rng.uniform(0.5, 12), a0=a0, beta=beta,
                                             ref=rng.uniform(19, 22), p_min=0.0, p_max=rng.uniform(2, 6)))
    demand0 = sum(u.best_response(0.0) for u in utils)
    p_max = demand0 * (0.6 if tight else 2.0)
    cm = CostModel(p_max=p_max, p_sub=0.6 * p_max, kappa=rng.uniform(0.2, 2), gamma=rng.uniform(0.02, 0.2))
    return SlotProblem([f"a{i}" for i in range(n)], utils, cm, tariff=rng.uniform(0.9, 1.7),
                       local_supply=rng.uniform(0, 3))


# ------------------------------------------------------------------ utility & cost
def test_best_response_is_argmax():
    u = QuadraticComfortUtility(weight=3.0, a0=17.0, beta=0.8, ref=21.0, p_min=0.0, p_max=4.0)
    for price in (0.0, 1.0, 5.0, 50.0):
        grid = np.linspace(0, 4, 40001)
        best = grid[np.argmax([u.value(x, price) for x in grid])]
        assert u.best_response(price) == pytest.approx(best, abs=2e-4)


def test_utility_rejects_degenerate_parameters():
    with pytest.raises(ValueError):
        QuadraticComfortUtility(weight=0.0, a0=0, beta=1, ref=0, p_min=0, p_max=1)


def test_supply_response_inverts_marginal_cost():
    cm = CostModel(p_max=20, p_sub=12, kappa=0.8, gamma=0.05)
    for s in (0.5, 5.0, 11.9, 12.1, 15.0, 19.9):
        assert cm.supply_response(cm.marginal_cost(s, 1.5), 1.5) == pytest.approx(s, abs=1e-9)
    assert cm.supply_response(1.0, 1.5) == 0.0
    assert cm.supply_response(1e6, 1.5) == 20.0


# ------------------------------------------------------------------ S4
@pytest.mark.parametrize("seed", range(25))
def test_optimum_matches_slsqp(seed):
    pb = random_problem(seed)
    opt = solve_optimum(pb)
    assert pb.feasible(opt.p)
    x0 = np.clip(opt.p * 0.5, pb.p_min(), pb.p_max())
    res = minimize(lambda x: -pb.welfare(x), x0, method="SLSQP",
                   bounds=list(zip(pb.p_min(), pb.p_max())),
                   constraints=[{"type": "ineq", "fun": lambda x: pb.load_cap - x.sum()}],
                   options={"ftol": 1e-12, "maxiter": 1000})
    assert pb.welfare(opt.p) >= -res.fun - 1e-6, "bisection optimum beaten by SLSQP"


# ------------------------------------------------------------------ S1
def test_selfish_breaker_respects_cap():
    pb = random_problem(3, tight=True)
    p, info = solve_selfish(pb)
    assert pb.feasible(p)
    assert info["breaker_tripped"] == (pb.demand(pb.tariff).sum() > pb.load_cap)


# ------------------------------------------------------------------ S2
@pytest.mark.parametrize("seed", range(15))
def test_nash_is_certified_equilibrium_and_bounded_by_optimum(seed):
    pb = random_problem(seed)
    res = solve_nash(pb)
    assert res.converged
    assert pb.feasible(res.p)
    assert res.max_gain <= 1e-6, f"not an equilibrium: deviation gain {res.max_gain}"
    assert pb.welfare(solve_optimum(pb).p) >= pb.welfare(res.p) - 1e-6


def test_deviation_test_detects_a_non_equilibrium():
    pb = random_problem(1)
    eq = solve_nash(pb).p
    perturbed = eq.copy()
    perturbed[0] = pb.p_max()[0] if eq[0] < 0.5 * pb.p_max()[0] else 0.0
    assert max_deviation_gain(pb, perturbed).max() > 1e-3


def test_nash_orders_all_certified():
    pb = random_problem(5)
    runs = solve_nash_orders(pb, n_orders=6)
    assert all(r.max_gain <= 1e-6 for r in runs)


def test_bill_sharing_creates_inefficiency_on_a_congested_slot():
    """Decision A1: with a convex real cost and average-cost sharing, PoA > 1 when P_sub is exceeded."""
    pb = random_problem(11)
    w4 = pb.welfare(solve_optimum(pb).p)
    w2 = pb.welfare(solve_nash(pb).p)
    w1 = pb.welfare(solve_selfish(pb)[0])
    assert price_of_anarchy(w4, w2) >= 1.0
    assert w4 >= w1 - 1e-9
    loss = normalised_loss(w4, w2, w1)
    # No upper bound: average-cost sharing (S2) can do WORSE than ignoring prices and
    # letting the breaker clip (S1). A loss > 1 is a finding, not an error.
    assert loss is None or loss >= 0.0


# ------------------------------------------------------------------ S3
def test_graphs():
    assert is_connected(ring(12)) and is_connected(complete(5))
    for kind in ("ring", "mesh", "complete"):
        w = metropolis_weights(make_graph(kind, 13))
        assert np.allclose(w.sum(axis=0), 1) and np.allclose(w.sum(axis=1), 1)
    assert algebraic_connectivity(ring(13)) < algebraic_connectivity(make_graph("mesh", 13)) \
        < algebraic_connectivity(complete(13))


@pytest.mark.parametrize("kind", ["ring", "mesh", "complete"])
def test_consensus_converges_to_optimum_without_losses(kind):
    pb = random_problem(2)
    opt = solve_optimum(pb)
    run = run_consensus(pb, make_graph(kind, pb.n + 1), opt.price, gamma0=0.1)
    assert run.durable_at is not None, f"no durable convergence on {kind}"
    assert run.price_error <= 0.01
    assert pb.welfare(np.clip(run.p, pb.p_min(), pb.p_max())) >= pb.welfare(opt.p) - 0.05 * abs(pb.welfare(opt.p))


def test_wait_mode_reaches_same_point_as_lossless_but_takes_more_rounds():
    pb = random_problem(4)
    opt = solve_optimum(pb)
    g = make_graph("mesh", pb.n + 1)
    clean = run_consensus(pb, g, opt.price, stop_when_durable=False, k_max=1500)
    waited = run_consensus(pb, g, opt.price, loss=0.1, loss_mode="wait", seed=1, stop_when_durable=False,
                           k_max=1500)
    assert np.allclose(clean.pi, waited.pi, atol=1e-12)          # no stale value ever used
    assert waited.rounds > clean.rounds


def test_stale_mode_biases_the_price():
    pb = random_problem(4)
    opt = solve_optimum(pb)
    g = make_graph("mesh", pb.n + 1)
    stale = run_consensus(pb, g, opt.price, loss=0.1, loss_mode="stale", seed=1, stop_when_durable=False,
                          k_max=1500)
    assert abs(stale.excess) > 1e-3 or stale.price_error > 1e-3      # invariant broken -> biased point


def test_failure_restart_restores_balance():
    pb = random_problem(6)
    opt = solve_optimum(pb)
    g = make_graph("complete", pb.n + 1)
    run = run_consensus(pb, g, opt.price, failure=(0, 40), stop_when_durable=False, k_max=3000)
    assert abs(run.excess) < 1e-3, "survivors + frozen load must balance the supply after restart"


def test_jain_bounds():
    assert jain(np.ones(5)) == pytest.approx(1.0)
    assert jain(np.array([1, 0, 0, 0])) == pytest.approx(0.25)


def test_nash_certified_when_battery_charges_at_night():
    """Regression (journal, signal 1): negative local supply and zero demand must not break S2."""
    utils = [QuadraticComfortUtility(weight=1.0, a0=17.5, beta=0.12, ref=16.0, p_min=0.0, p_max=5.0),
             QuadraticComfortUtility(weight=0.5, a0=15.0, beta=0.10, ref=16.0, p_min=0.0, p_max=4.0)]
    pb = SlotProblem(["a", "b"], utils, CostModel(p_max=15, p_sub=12, kappa=0.8, gamma=0.05),
                     tariff=0.9, local_supply=-2.0)
    res = solve_nash(pb)
    assert res.max_gain <= 1e-6


def test_consensus_price_stays_non_negative_with_local_surplus():
    utils = [QuadraticComfortUtility(weight=2.0, a0=20.5, beta=0.5, ref=21.0, p_min=0.0, p_max=3.0)
             for _ in range(4)]
    pb = SlotProblem(list("abcd"), utils, CostModel(p_max=15, p_sub=12, kappa=0.8, gamma=0.05),
                     tariff=1.2, local_supply=9.0)
    opt = solve_optimum(pb)
    run = run_consensus(pb, make_graph("ring", 5), opt.price, p_star=opt.p)
    assert run.pi.min() >= 0.0 and run.durable_at is not None
