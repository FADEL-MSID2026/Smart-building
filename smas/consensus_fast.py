"""Vectorised S3 engine for the experiments (numpy, same semantics as ``consensus.run_consensus``).

Validation chain (tests/test_consensus_fast.py):
    MQTT runtime  ==(bit-identical)==  consensus.run_consensus  ==(<= 1e-9)==  this engine
including the "stale" loss model, whose random draws are taken in the same order
(one draw per directed edge, rows in node order). Failures are not supported here
(the reference engine and the MQTT runtime cover them).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .consensus import ConsensusRun, kkt_converged, local_weights
from .problem import SlotProblem


@dataclass
class _Vectors:
    a0: np.ndarray
    beta: np.ndarray
    ref: np.ndarray
    w: np.ndarray
    pmin: np.ndarray
    pmax: np.ndarray


def _vectors(pb: SlotProblem) -> _Vectors:
    u = pb.utilities
    return _Vectors(*(np.array([getattr(x, f) for x in u], dtype=float)
                      for f in ("a0", "beta", "ref", "weight", "p_min", "p_max")))


def _weight_matrix(adjacency: np.ndarray) -> np.ndarray:
    m = len(adjacency)
    deg = adjacency.sum(axis=1)
    W = np.zeros((m, m))
    for i in range(m):
        nb = np.flatnonzero(adjacency[i])
        lw = local_weights(str(i), len(nb), {f"{j:06d}": int(deg[j]) for j in nb})
        for j in nb:
            W[i, j] = lw[f"{j:06d}"]
        W[i, i] = lw[str(i)]
    return W


def run_consensus_fast(pb: SlotProblem, adjacency: np.ndarray, pi_star: float, p_star: np.ndarray, *,
                       gamma0: float = 0.1, k_max: int = 3000, tol_price: float = 0.01,
                       tol_excess: float | None = None, durable_window: int = 50, loss: float = 0.0,
                       loss_mode: str = "stale", seed: int = 0, stop_when_durable: bool = True) -> ConsensusRun:
    v = _vectors(pb)
    n = pb.n
    m = n + 1
    if adjacency.shape != (m, m):
        raise ValueError("adjacency must be (consumers + supplier) square")
    cm, c, L = pb.cost, pb.tariff, pb.local_supply
    lip = np.where(v.pmax - v.pmin <= 1e-12, 0.0, 1.0 / (2.0 * v.w * v.beta ** 2))
    eps = np.append(gamma0 / (1.0 + lip), gamma0 / (1.0 + cm.supply_lipschitz()))

    def responses(pi: np.ndarray) -> np.ndarray:
        p = np.clip((v.ref - v.a0) / v.beta - pi[:n] / (2.0 * v.w * v.beta ** 2), v.pmin, np.maximum(v.pmax, v.pmin))
        return np.append(p, -(L + cm.supply_response(float(pi[n]), c)))

    W = _weight_matrix(adjacency)
    diag = np.diag(W).copy()
    off = W - np.diag(diag)
    rows, cols = np.nonzero(adjacency)            # row-major: same order as the reference engine's draws
    rng = np.random.default_rng(seed)
    tol_excess = 0.01 * cm.p_max if tol_excess is None else tol_excess
    tol_alloc = tol_price * max(float(np.sum(p_star)), 1.0)
    scale = max(pi_star, 1.0)

    pi = np.full(m, c)
    l = responses(pi)
    z = l.copy()
    seen_pi = np.where(adjacency, pi[None, :], 0.0)
    seen_z = np.where(adjacency, z[None, :], 0.0)
    in_tol_since = first_entry = durable_at = None
    rounds = 0
    k = 0
    for k in range(1, k_max + 1):
        extra = 0
        if loss > 0.0 and loss_mode == "stale":
            lost = rng.random(len(rows)) < loss
            recv_pi, recv_z = seen_pi.copy(), seen_z.copy()
            ok_r, ok_c = rows[~lost], cols[~lost]
            recv_pi[ok_r, ok_c] = pi[ok_c]
            recv_z[ok_r, ok_c] = z[ok_c]
            seen_pi, seen_z = recv_pi, recv_z
            mix_pi = diag * pi + (off * recv_pi).sum(axis=1)
            mix_z = diag * z + (off * recv_z).sum(axis=1)
        else:
            if loss > 0.0:                         # "wait": retransmit until received, never stale
                lost = rng.random(len(rows)) < loss
                if lost.any():
                    tries = rng.geometric(1.0 - loss, size=int(lost.sum()))
                    extra = int(tries.max())
            mix_pi = W @ pi
            mix_z = W @ z
        pi_new = np.maximum(0.0, mix_pi + eps * z)
        l_new = responses(pi_new)
        z = mix_z + (l_new - l)
        pi, l = pi_new, l_new
        rounds += 1 + extra
        signed = float(l.sum())
        ok = kkt_converged(l[:n], p_star, signed, float(pi.max()), tol_alloc=tol_alloc, tol_excess=tol_excess)
        if ok:
            if first_entry is None:
                first_entry = k
            if in_tol_since is None:
                in_tol_since = k
            if durable_at is None and k - in_tol_since + 1 >= durable_window:
                durable_at = in_tol_since
                if stop_when_durable:
                    break
        else:
            in_tol_since = None
            if not stop_when_durable:
                durable_at = None
    return ConsensusRun(pi=pi.copy(), p=l[:n].copy(), iterations=k, rounds=rounds, durable_at=durable_at,
                        first_entry=first_entry, price_error=float(np.abs(pi - pi_star).max() / scale),
                        excess=float(l.sum()))
