"""The vectorised engine reproduces the reference engine (itself bit-identical to the MQTT runtime)."""
from __future__ import annotations

import numpy as np
import pytest

from smas.consensus import make_graph, run_consensus
from smas.consensus_fast import run_consensus_fast
from smas.solvers import solve_optimum
from tests.test_core import random_problem


@pytest.mark.parametrize("seed,kind", [(s, k) for s in range(4) for k in ("ring", "mesh", "complete")])
def test_fast_equals_reference_without_losses(seed, kind):
    pb = random_problem(seed, n=12)
    o = solve_optimum(pb)
    g = make_graph(kind, pb.n + 1)
    ref = run_consensus(pb, g, o.price, p_star=o.p, k_max=800, stop_when_durable=False)
    fast = run_consensus_fast(pb, g, o.price, o.p, k_max=800, stop_when_durable=False)
    assert np.allclose(fast.pi, ref.pi, rtol=0, atol=1e-9)
    assert np.allclose(fast.p, ref.p, rtol=0, atol=1e-9)


@pytest.mark.parametrize("kind", ["ring", "mesh", "complete"])
def test_fast_equals_reference_durability(kind):
    pb = random_problem(7, n=17)
    o = solve_optimum(pb)
    g = make_graph(kind, pb.n + 1)
    ref = run_consensus(pb, g, o.price, p_star=o.p)
    fast = run_consensus_fast(pb, g, o.price, o.p)
    assert (ref.durable_at, ref.first_entry, ref.iterations) == (fast.durable_at, fast.first_entry, fast.iterations)


@pytest.mark.parametrize("seed", range(3))
def test_fast_equals_reference_with_stale_losses(seed):
    """Same random draws, in the same order: the lossy trajectories coincide too."""
    pb = random_problem(seed, n=10)
    o = solve_optimum(pb)
    g = make_graph("mesh", pb.n + 1)
    ref = run_consensus(pb, g, o.price, p_star=o.p, loss=0.1, loss_mode="stale", seed=seed, k_max=600,
                        stop_when_durable=False)
    fast = run_consensus_fast(pb, g, o.price, o.p, loss=0.1, loss_mode="stale", seed=seed, k_max=600,
                              stop_when_durable=False)
    assert np.allclose(fast.pi, ref.pi, rtol=0, atol=1e-9)


def test_fast_wait_mode_has_lossless_trajectory_and_more_rounds():
    pb = random_problem(3, n=10)
    o = solve_optimum(pb)
    g = make_graph("ring", pb.n + 1)
    clean = run_consensus_fast(pb, g, o.price, o.p, k_max=500, stop_when_durable=False)
    wait = run_consensus_fast(pb, g, o.price, o.p, loss=0.1, loss_mode="wait", seed=2, k_max=500,
                              stop_when_durable=False)
    assert np.array_equal(clean.pi, wait.pi) and wait.rounds > clean.rounds
