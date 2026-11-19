"""S3 -- distributed consensus on the internal price (modelling doc, section 5; spec MQTT section 5).

Nodes: the consumers (utility agents) plus the EnergyAgent, which acts as the
grid supplier. Each node i keeps

    pi_i  local price estimate
    z_i   local estimate of the (average) excess demand
    l_i   local contribution: p_i*(pi_i) for a consumer, -(L + s*(pi_i)) for the supplier

and iterates with Metropolis weights A (doubly stochastic):

    pi_i <- sum_j a_ij pi_j + eps_i z_i
    z_i  <- sum_j a_ij z_j + (l_i(pi_i_new) - l_i_old)

Invariant: sum_i z_i = sum_i l_i (because A is doubly stochastic). At a fixed
point all pi_i are equal and the total excess is zero -- the KKT conditions of
S4. Steps are normalised by the MAXIMAL slope of each local response,
eps_i = gamma0 / (1 + L_i) (a slope measured at one point produced a limit
cycle in the prototype).

``ConsensusNode`` holds the per-agent logic. It is used unchanged by the
in-memory engine below and by the MQTT runtime (``smas.comm.runtime``), which
is how the two are proved equivalent.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .problem import SlotProblem

SUPPLIER = "energy-agent"


# --------------------------------------------------------------------------- graphs
def ring(n: int) -> np.ndarray:
    a = np.zeros((n, n), dtype=bool)
    for i in range(n):
        a[i, (i + 1) % n] = a[(i + 1) % n, i] = True
    return a


def complete(n: int) -> np.ndarray:
    a = np.ones((n, n), dtype=bool)
    np.fill_diagonal(a, False)
    return a


def mesh(n: int, mean_degree: int = 4, seed: int = 7) -> np.ndarray:
    """Ring plus random chords (connected by construction), mean degree ~ mean_degree."""
    rng = np.random.default_rng(seed)
    a = ring(n)
    extra = max(0, (mean_degree - 2) * n // 2)
    while extra > 0:
        i, j = rng.integers(0, n, 2)
        if i != j and not a[i, j]:
            a[i, j] = a[j, i] = True
            extra -= 1
    return a


def make_graph(kind: str, n: int, seed: int = 7) -> np.ndarray:
    return {"ring": lambda: ring(n), "mesh": lambda: mesh(n, seed=seed), "complete": lambda: complete(n)}[kind]()


def is_connected(a: np.ndarray, alive: np.ndarray | None = None) -> bool:
    idx = np.flatnonzero(alive if alive is not None else np.ones(len(a), dtype=bool))
    if len(idx) <= 1:
        return True
    seen, stack = {idx[0]}, [idx[0]]
    allowed = set(idx.tolist())
    while stack:
        i = stack.pop()
        for j in np.flatnonzero(a[i]):
            if j in allowed and j not in seen:
                seen.add(j)
                stack.append(j)
    return len(seen) == len(idx)


def metropolis_weights(a: np.ndarray, alive: np.ndarray | None = None) -> np.ndarray:
    n = len(a)
    alive = np.ones(n, dtype=bool) if alive is None else alive
    adj = a & alive[None, :] & alive[:, None]
    deg = adj.sum(axis=1)
    w = np.zeros((n, n))
    for i in range(n):
        for j in np.flatnonzero(adj[i]):
            w[i, j] = 1.0 / (1.0 + max(deg[i], deg[j]))
    for i in range(n):
        w[i, i] = 1.0 - w[i].sum() if alive[i] else 1.0
    return w


def local_weights(node_id: str, degree: int, neighbor_degrees: dict[str, int]) -> dict[str, float]:
    """Metropolis weights of ONE node from purely local information (its degree and its
    neighbours' degrees, announced in their status messages). Used by both engines, in the
    same key order, so that in-memory and MQTT executions are bit-identical."""
    w = {j: 1.0 / (1.0 + max(degree, dj)) for j, dj in sorted(neighbor_degrees.items())}
    w[node_id] = 1.0 - sum(w[j] for j in sorted(neighbor_degrees))
    return w


def algebraic_connectivity(a: np.ndarray) -> float:
    lap = np.diag(a.sum(axis=1)) - a.astype(float)
    return float(np.sort(np.linalg.eigvalsh(lap))[1])


# --------------------------------------------------------------------------- per-agent logic
@dataclass
class ConsensusNode:
    """State and update rule of ONE agent. Transport-agnostic."""

    node_id: str
    response: Callable[[float], float]      # local contribution l_i(pi)
    lipschitz: float
    gamma0: float
    pi: float
    l: float = field(init=False)
    z: float = field(init=False)

    def __post_init__(self) -> None:
        self.eps = self.gamma0 / (1.0 + self.lipschitz)
        self.l = self.response(self.pi)
        self.z = self.l

    def outgoing(self) -> tuple[float, float]:
        return self.pi, self.z

    def update(self, weights: dict[str, float], values: dict[str, tuple[float, float]]) -> None:
        """weights: a_ij for j in N(i) U {i}; values: (pi_j, z_j) for the same keys.

        The sums are taken in sorted key order so that every transport (in memory,
        MQTT) performs exactly the same floating-point operations.
        """
        keys = sorted(weights)
        # Projection on pi >= 0 (dual feasibility of the cap / balance constraint): with a local
        # surplus the optimal price is 0 and the excess stays negative (complementary slackness).
        pi_new = max(0.0, sum(weights[k] * values[k][0] for k in keys) + self.eps * self.z)
        z_mix = sum(weights[k] * values[k][1] for k in keys)
        l_new = self.response(pi_new)
        self.z = z_mix + (l_new - self.l)
        self.pi, self.l = pi_new, l_new

    def restart(self, response: Callable[[float], float] | None = None) -> None:
        """Re-initialise z := l (restores sum z = sum l after a failure)."""
        if response is not None:
            self.response = response
        self.l = self.response(self.pi)
        self.z = self.l


def build_nodes(pb: SlotProblem, gamma0: float = 0.1, pi0: float | None = None,
                exogenous_load: float = 0.0) -> list[ConsensusNode]:
    """Consumers in problem order, then the supplier (EnergyAgent) last."""
    pi0 = pb.tariff if pi0 is None else pi0
    nodes = [ConsensusNode(i_id, u.best_response, u.lipschitz(), gamma0, pi0)
             for i_id, u in zip(pb.ids, pb.utilities)]
    cm, c, L = pb.cost, pb.tariff, pb.local_supply

    def supplier(pi: float, _L=L, _x=exogenous_load) -> float:
        return -(_L - _x + cm.supply_response(pi, c))

    nodes.append(ConsensusNode(SUPPLIER, supplier, cm.supply_lipschitz(), gamma0, pi0))
    return nodes


# --------------------------------------------------------------------------- in-memory engine
@dataclass
class ConsensusRun:
    pi: np.ndarray                 # final local prices (all nodes)
    p: np.ndarray                  # final consumer powers
    iterations: int                # iterations performed (<= k_max)
    rounds: int                    # communication rounds (> iterations when losses force waiting)
    durable_at: int | None         # first iteration of a durable stay in tolerance, None if never
    first_entry: int | None        # first iteration inside tolerance (may be left again)
    price_error: float             # max_i |pi_i - pi*| / max(pi*, 1) at the end
    excess: float                  # sum_i l_i at the end (kW, signed: < 0 = unused local supply)
    history: dict = field(default_factory=dict)


def kkt_converged(p: np.ndarray, p_star: np.ndarray, excess: float, pi_max: float, *,
                  tol_alloc: float, tol_excess: float, tol_price_abs: float = 1e-3) -> bool:
    """Revised criterion (pre-registered protocol, revision R1; see the article): allocation within tolerance of S4 AND
    balance, where a negative excess is allowed only at a zero price (surplus)."""
    alloc_ok = float(np.abs(p - p_star).sum()) <= tol_alloc
    balance_ok = abs(excess) <= tol_excess or (excess < 0.0 and pi_max <= tol_price_abs)
    return alloc_ok and balance_ok


def run_consensus(pb: SlotProblem, adjacency: np.ndarray, pi_star: float, *, gamma0: float = 0.1,
                  k_max: int = 3000, tol_price: float = 0.01, tol_excess: float | None = None,
                  durable_window: int = 50, loss: float = 0.0, loss_mode: str = "stale",
                  seed: int = 0, failure: tuple[int, int] | None = None, detect_after: int = 3,
                  stop_when_durable: bool = True, record: bool = False,
                  p_star: np.ndarray | None = None) -> ConsensusRun:
    """Synchronous in-memory execution of S3.

    loss_mode = "stale": a lost message is replaced by the last value received from
                that neighbour (breaks the invariant -- the guide's trap);
    loss_mode = "wait":  the iteration waits for the retransmission (QoS 1 semantics,
                spec MQTT section 5): no stale value is ever used, but extra rounds are spent.
    failure = (node_index, iteration): that node stops answering; the supplier excludes it
                after `detect_after` silent iterations, adds its last consumption to the
                exogenous load and every survivor restarts (z := l).
    pi_star / p_star are used ONLY to measure convergence, never by the agents.
    Convergence (revision R1): sum_i |p_i - p*_i| <= 1 % of max(P*, 1 kW) and balance
    (|excess| <= 1 % of P_max, or excess < 0 at a zero price). The price error is still
    reported, but it is not a criterion: the clearing price is not unique when the demand
    is zero over a range of prices.
    """
    if p_star is None:
        from .solvers import solve_optimum
        p_star = solve_optimum(pb).p
    rng = np.random.default_rng(seed)
    nodes = build_nodes(pb, gamma0)
    m = len(nodes)
    if adjacency.shape != (m, m):
        raise ValueError(f"adjacency must be {m}x{m} (consumers + supplier)")
    tol_excess = 0.01 * pb.cost.p_max if tol_excess is None else tol_excess
    alive = np.ones(m, dtype=bool)
    excluded = np.zeros(m, dtype=bool)

    def weights_of(i: int) -> dict[str, float]:
        nbrs = [j for j in np.flatnonzero(adjacency[i]) if not excluded[j]]
        deg = {j: int(sum(1 for q in np.flatnonzero(adjacency[j]) if not excluded[q])) for j in nbrs}
        return local_weights(nodes[i].node_id, len(nbrs), {nodes[j].node_id: deg[j] for j in nbrs})

    W = [weights_of(i) for i in range(m)]
    last_seen = {(i, j): nodes[j].outgoing() for i in range(m) for j in range(m) if adjacency[i, j]}
    scale = max(pi_star, 1.0)
    tol_alloc = tol_price * max(float(np.sum(p_star)), 1.0)
    in_tol_since: int | None = None
    first_entry = durable_at = None
    rounds = 0
    hist = {"pi_min": [], "pi_max": [], "excess": []} if record else {}
    failed_at = None

    k = 0
    for k in range(1, k_max + 1):
        # ---- failure injection and detection
        if failure is not None and k == failure[1]:
            alive[failure[0]] = False
            failed_at = k
        if failed_at is not None and k == failed_at + detect_after:
            dead = failure[0]
            frozen = nodes[dead].l if dead < m - 1 else 0.0
            sup = nodes[-1]
            cm, c, L = pb.cost, pb.tariff, pb.local_supply
            sup.response = (lambda pi, _x=frozen: -(L - _x + cm.supply_response(pi, c)))
            excluded[dead] = True
            W = [weights_of(i) for i in range(m)]
            for i, nd in enumerate(nodes):
                if alive[i]:
                    nd.restart()
            failed_at = -1                       # handled
        # ---- one iteration
        iteration_extra = 0                      # synchronous: the slowest message sets the pace
        snapshot = [nd.outgoing() for nd in nodes]
        for i, nd in enumerate(nodes):
            if not alive[i]:
                continue
            weights, values = W[i], {nd.node_id: snapshot[i]}
            for j in np.flatnonzero(adjacency[i]):
                if excluded[j]:
                    continue                     # excluded after detection
                if not alive[j]:
                    values_j = last_seen[(i, j)]  # silent neighbour before detection: last value
                elif loss > 0.0 and rng.random() < loss:
                    if loss_mode == "stale":
                        values_j = last_seen[(i, j)]
                    else:                        # wait for the retransmission(s)
                        extra = 1
                        while rng.random() < loss:
                            extra += 1
                        iteration_extra = max(iteration_extra, extra)
                        values_j = snapshot[j]
                else:
                    values_j = snapshot[j]
                last_seen[(i, j)] = values_j
                values[nodes[j].node_id] = values_j
            nd.update(weights, values)
        rounds += 1 + iteration_extra
        # ---- measurement (uses pi*, never fed back to the agents)
        live = [nd for i, nd in enumerate(nodes) if alive[i]]
        signed_exc = sum(nd.l for nd in live)
        exc = abs(signed_exc)
        p_now = np.array([nd.l for nd in nodes[:-1]])
        if record:
            hist["pi_min"].append(min(nd.pi for nd in live))
            hist["pi_max"].append(max(nd.pi for nd in live))
            hist["excess"].append(signed_exc)
        ok = kkt_converged(p_now, p_star, signed_exc, max(nd.pi for nd in live),
                           tol_alloc=tol_alloc, tol_excess=tol_excess) if failure is None else \
            (exc <= tol_excess)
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
            durable_at = None if not stop_when_durable else durable_at

    live = [nd for i, nd in enumerate(nodes) if alive[i]]
    p = np.array([nd.l for nd in nodes[:-1]])
    return ConsensusRun(
        pi=np.array([nd.pi for nd in nodes]), p=p, iterations=k, rounds=rounds,
        durable_at=durable_at, first_entry=first_entry,
        price_error=max(abs(nd.pi - pi_star) for nd in live) / scale,
        excess=sum(nd.l for nd in live), history=hist)
