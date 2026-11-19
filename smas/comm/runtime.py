"""S3 executed on a REAL MQTT broker: one paho client and one thread per agent.

Protocol of one cycle (sequence diagrams of the design dossier):

1. every node connects with a Last Will (status offline, retained) and publishes
   its status online, retained, with its degree and its neighbour list;
2. every node waits for the status of all its neighbours, then computes its
   Metropolis weights from their degrees (``consensus.local_weights``);
3. iteration k: publish (pi, z) on sma/consensus/{cycle}/lambda/{id} (QoS 1),
   wait for the iteration-k message of every live neighbour (never reuse a stale
   value), then update with ``ConsensusNode.update`` -- the very same code as the
   in-memory engine, hence bit-identical trajectories (tested);
4. the EnergyAgent reads every iteration (sma/consensus/{cycle}/lambda/+). By the
   invariant sum z = sum l it knows the exact excess. It publishes
   sma/consensus/{cycle}/stop when prices agree and the balance holds for
   `durable_window` iterations, and sma/consensus/{cycle}/restart when a node is
   silent for `detect_after` iterations (failure handling, MQTT spec section 5).
"""
from __future__ import annotations

import json
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import paho.mqtt.client as mqtt

from ..consensus import SUPPLIER, ConsensusNode, build_nodes, local_weights
from ..problem import SlotProblem
from .messages import Deduplicator, NeighborTable, TopicScheme, encode, make_message


@dataclass
class BrokerConfig:
    host: str = "127.0.0.1"
    port: int = 1883
    password: str | None = None          # same password for every agent (dev broker); None = anonymous
    keepalive: int = 10


@dataclass
class CycleOutcome:
    pi: dict[str, float]
    p: dict[str, float]
    iterations: dict[str, int]
    stopped_by_monitor: bool
    restarts: list[dict] = field(default_factory=list)
    duplicates_dropped: int = 0
    wall_time_s: float = 0.0


class _Node(threading.Thread):
    def __init__(self, node: ConsensusNode, neighbors: list[str], cycle: int, run_id: str,
                 broker: BrokerConfig, k_max: int, tau_iter: float, wait_timeout: float):
        super().__init__(daemon=True, name=f"node-{node.node_id}")
        self.node, self.nbrs, self.cycle, self.run_id = node, sorted(neighbors), cycle, run_id
        self.broker, self.k_max, self.tau, self.wait_timeout = broker, k_max, tau_iter, wait_timeout
        self.cv = threading.Condition()
        self.inbox: dict[int, dict[str, tuple[float, float]]] = {}
        self.table = NeighborTable(run_id)
        self.dedup = Deduplicator(run_id)
        self.stop_at: int | None = None
        self.restart_msg: dict | None = None
        self.applied_iter0 = 0                       # a restart is applied once (own echo ignored)
        self.excluded: set[str] = set()
        self.iterations = 0
        self.silenced = threading.Event()          # failure injection (silent failure)
        self.done = threading.Event()
        self.error: BaseException | None = None
        self.client = self._make_client()

    # ---- MQTT plumbing -----------------------------------------------------------
    def _make_client(self) -> mqtt.Client:
        nid = self.node.node_id
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{nid}-{uuid.uuid4().hex[:6]}")
        if self.broker.password is not None:
            c.username_pw_set(nid, self.broker.password)
        will = make_message(nid, "status", {"etat": "offline"}, self.run_id)
        c.will_set(TopicScheme.status(nid), encode(will), qos=1, retain=True)
        c.on_message = self._on_message
        return c

    def _subscriptions(self) -> list[str]:
        subs = [TopicScheme.status(j) for j in self.nbrs]
        subs += [TopicScheme.consensus(self.cycle, j) for j in self.nbrs]
        subs += [TopicScheme.stop(self.cycle), TopicScheme.restart(self.cycle)]
        return subs

    def _on_message(self, _c, _u, msg) -> None:
        m = json.loads(msg.payload)
        with self.cv:
            if m["type"] == "status":
                self.table.on_status(m)
            elif m["type"] == "consensus":
                if self.dedup.is_new(m, cycle=self.cycle):
                    v = m["valeur"]
                    self.inbox.setdefault(m["iter"], {})[m["source"]] = (v["pi"], v["z"])
            elif m["type"] == "control" and m.get("run_id") == self.run_id:
                v = m["valeur"]
                if msg.topic.endswith("/stop"):
                    self.stop_at = v["stop_at"]
                elif msg.topic.endswith("/restart") and v["iter0"] > self.applied_iter0 \
                        and (self.restart_msg is None or v["iter0"] > self.restart_msg["iter0"]):
                    self.restart_msg = v
            self.cv.notify_all()

    def publish(self, topic: str, m: dict, retain: bool = False) -> None:
        self.client.publish(topic, encode(m, validate=False), qos=1, retain=retain)

    # ---- protocol --------------------------------------------------------------------
    def _announce(self) -> None:
        nid = self.node.node_id
        st = make_message(nid, "status", {"etat": "online", "degre": len(self.nbrs), "voisins": self.nbrs},
                          self.run_id)
        self.publish(TopicScheme.status(nid), st, retain=True)

    def _wait_neighbor_degrees(self) -> dict[str, int]:
        deadline = time.time() + self.wait_timeout
        with self.cv:
            while True:
                known = {j: s.degre for j, s in self.table.last.items() if j in self.nbrs and s.etat == "online"}
                if len(known) == len(self.nbrs):
                    return known
                if not self.cv.wait(timeout=max(0.0, deadline - time.time())):
                    raise TimeoutError(f"{self.node.node_id}: neighbour statuses missing: "
                                       f"{set(self.nbrs) - set(known)}")

    def _weights(self, degrees: dict[str, int]) -> dict[str, float]:
        live = {j: d for j, d in degrees.items() if j not in self.excluded}
        return local_weights(self.node.node_id, len(live), live)

    def run(self) -> None:
        try:
            self._run()
        except BaseException as exc:                       # surfaced by the orchestrator
            self.error = exc
        finally:
            self.done.set()

    def _run(self) -> None:
        nid = self.node.node_id
        self.client.connect(self.broker.host, self.broker.port, keepalive=self.broker.keepalive)
        # Small, latency-critical packets: disable Nagle (with delayed ACKs it adds ~40 ms per hop).
        self.client.socket().setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.client.loop_start()
        for t in self._subscriptions():
            self.client.subscribe(t, qos=1)
        time.sleep(0.2)
        self._announce()
        degrees = self._wait_neighbor_degrees()
        weights = self._weights(degrees)
        k = 1
        while k <= self.k_max:
            if self.silenced.is_set():                      # injected silent failure: stop talking
                return
            with self.cv:
                if self.stop_at is not None and k > self.stop_at:
                    break
            pi, z = self.node.outgoing()
            self.publish(TopicScheme.consensus(self.cycle, nid),
                         make_message(nid, "consensus", {"pi": pi, "z": z, "deg": max(1, len(weights) - 1)},
                                      self.run_id, cycle=self.cycle, iter=k))
            values = {nid: (pi, z)}
            with self.cv:
                deadline = time.time() + self.wait_timeout
                while True:
                    if self.restart_msg is not None:
                        break
                    if self.stop_at is not None and k > self.stop_at:
                        break
                    live = [j for j in self.nbrs if j not in self.excluded]
                    got = self.inbox.get(k, {})
                    if all(j in got for j in live):
                        values.update({j: got[j] for j in live})
                        break
                    if not self.cv.wait(timeout=self.tau):
                        if time.time() > deadline:
                            raise TimeoutError(f"{nid}: stuck at iteration {k}")
                restart, self.restart_msg = self.restart_msg, None
                stop_now = self.stop_at is not None and k > self.stop_at
            if restart is not None:                          # failure handled by the EnergyAgent
                self.applied_iter0 = restart["iter0"]
                self.excluded |= set(restart["exclus"])
                if nid in self.excluded:
                    return
                if nid == SUPPLIER and getattr(self, "on_restart", None):
                    self.on_restart(restart)
                degrees = {j: restart["degres"][j] for j in self.nbrs if j in restart["degres"]}
                weights = self._weights(degrees)
                self.node.restart()
                k = restart["iter0"]
                continue
            if stop_now:
                break
            self.node.update(weights, values)
            self.iterations = k
            self.after_update(k)
            k += 1
        self.publish(TopicScheme.decision(self.cycle, nid),
                     make_message(nid, "decision", {"pi": self.node.pi, "p": self.node.l}, self.run_id,
                                  cycle=self.cycle, iter=self.iterations), retain=True)

    def after_update(self, k: int) -> None:
        """Hook for the EnergyAgent monitor."""


class _EnergyNode(_Node):
    """The EnergyAgent: supplier in the negotiation, monitor for termination and failures.

    The monitor runs in its own thread: when a node fails, the synchronous protocol
    blocks its neighbours, then theirs, so the EnergyAgent itself may be blocked.
    Failure rule: after `detect_after * tau` seconds without any consensus message,
    the node(s) with the OLDEST last iteration are the failed ones (the others are
    only waiting for them), provided that iteration is behind the most advanced node.
    """

    STOP_MARGIN = 5
    MONITOR_PERIOD_S = 0.01

    def __init__(self, *a, all_ids: list[str], durable_window: int, detect_after: int,
                 tol_dispersion: float, tol_excess: float, power_meter: Callable[[str, float], float],
                 pb_supply: Callable[[float, float], Callable[[float], float]], **kw):
        super().__init__(*a, **kw)
        self.all_ids, self.window, self.detect_after = sorted(all_ids), durable_window, detect_after
        self.tol_disp, self.tol_exc = tol_dispersion, tol_excess
        self.power_meter, self.pb_supply = power_meter, pb_supply
        self.global_values: dict[int, dict[str, tuple[float, float]]] = {}
        self.last_iter: dict[str, int] = {}
        self.last_time: dict[str, float] = {}
        self.last_pi: dict[str, float] = {}
        self.ok_streak = 0
        self.monitored_k = 0
        self.epoch_start = 1
        self.frozen_load = 0.0
        self.restarts: list[dict] = []
        self.stopped_by_monitor = False
        self.on_restart = self._apply_restart_locally
        self.statuses: dict[str, tuple[str, ...]] = {}

    def _subscriptions(self) -> list[str]:
        return super()._subscriptions() + [f"sma/consensus/{self.cycle}/lambda/+", "sma/agent/+/statut"]

    def _on_message(self, c, u, msg) -> None:
        m = json.loads(msg.payload)
        if m["type"] == "consensus" and m.get("run_id") == self.run_id and m.get("cycle") == self.cycle:
            with self.cv:
                src = m["source"]
                self.global_values.setdefault(m["iter"], {})[src] = (m["valeur"]["pi"], m["valeur"]["z"])
                self.last_iter[src] = max(self.last_iter.get(src, 0), m["iter"])
                self.last_time[src] = time.time()
                self.last_pi[src] = m["valeur"]["pi"]
        if m["type"] == "status" and m.get("run_id") == self.run_id and m["valeur"]["etat"] == "online":
            with self.cv:
                self.statuses[m["source"]] = tuple(m["valeur"].get("voisins", ()))
        super()._on_message(c, u, msg)

    def _apply_restart_locally(self, restart: dict) -> None:
        self.node.response = self.pb_supply(self.frozen_load, 0.0)

    def _run(self) -> None:
        mon = threading.Thread(target=self._monitor, daemon=True, name="energy-monitor")
        mon.start()
        super()._run()

    def _monitor(self) -> None:
        while not self.done.is_set():
            time.sleep(self.MONITOR_PERIOD_S)
            with self.cv:
                if self.stop_at is not None:
                    return
                live = [i for i in self.all_ids if i not in self.excluded]
                self._check_termination(live)
                self._check_failures(live)

    def _check_termination(self, live: list[str]) -> None:
        kk = max(self.monitored_k + 1, self.epoch_start)
        while kk in self.global_values and all(i in self.global_values[kk] for i in live):
            vals = self.global_values[kk]
            pis = [vals[i][0] for i in live]
            excess = sum(vals[i][1] for i in live)              # = sum of l (invariant sum z = sum l)
            disp_ok = max(pis) - min(pis) <= self.tol_disp
            bal_ok = abs(excess) <= self.tol_exc or (excess < 0 and max(pis) <= 1e-3)
            self.ok_streak = self.ok_streak + 1 if (disp_ok and bal_ok) else 0
            self.monitored_k = kk
            if self.ok_streak >= self.window:
                # The common stop iteration must lie AHEAD of the most advanced node (nodes may have
                # progressed several iterations since kk); otherwise a node already past it would end
                # one update ahead of the others (race found by the integration test).
                stop_at = max(self.last_iter.values(), default=kk) + self.STOP_MARGIN
                self.stopped_by_monitor = True
                self.publish(TopicScheme.stop(self.cycle),
                             make_message(SUPPLIER, "control", {"stop_at": stop_at}, self.run_id, cycle=self.cycle))
                self.stop_at = stop_at
                self.cv.notify_all()
                return
            kk += 1

    def _check_failures(self, live: list[str]) -> None:
        if self.restart_msg is not None:
            return
        others = [i for i in live if i != SUPPLIER]
        if not others or any(i not in self.last_time for i in others):
            return
        now = time.time()
        if min(now - self.last_time[i] for i in live if i in self.last_time) < self.detect_after * self.tau:
            return                                             # someone is still progressing
        oldest = min(self.last_iter[i] for i in others)
        newest = max(self.last_iter[i] for i in live if i in self.last_iter)
        if oldest >= newest:
            return                                             # everybody waits at the same iteration
        silent = [i for i in others if self.last_iter[i] == oldest]
        self.frozen_load += sum(self.power_meter(i, self.last_pi[i]) for i in silent)
        new_excl = self.excluded | set(silent)
        deg = {i: sum(1 for j in self.statuses.get(i, ()) if j not in new_excl)
               for i in self.all_ids if i not in new_excl}
        iter0 = newest + 10
        payload = {"exclus": sorted(silent), "iter0": iter0, "degres": deg}
        self.restarts.append(payload)
        self.epoch_start, self.ok_streak = iter0, 0
        # Survivors that were blocked by the failed node have an old last message: without this
        # reset they would look silent at the next check and be excluded too (cascade of false
        # positives found by the defence demo, 3 runs out of 6 on the mesh). Each survivor gets
        # a fresh detect_after * tau window, counted from the restart.
        for i in self.all_ids:
            if i not in new_excl:
                self.last_time[i] = now
        self.publish(TopicScheme.restart(self.cycle),
                     make_message(SUPPLIER, "control", payload, self.run_id, cycle=self.cycle))
        self.restart_msg = payload                              # the local node restarts too
        self.cv.notify_all()


def run_cycle_mqtt(pb: SlotProblem, adjacency: np.ndarray, *, cycle: int = 0, run_id: str | None = None,
                   broker: BrokerConfig = BrokerConfig(), gamma0: float = 0.1, k_max: int = 3000,
                   durable_window: int = 50, monitor: bool = True, tau_iter: float = 0.5,
                   wait_timeout: float = 30.0, detect_after: int = 3,
                   fail: tuple[str, int] | None = None) -> CycleOutcome:
    """Run one S3 cycle on the broker. `fail=(node_id, iteration)` injects a silent failure."""
    run_id = run_id or f"run-{uuid.uuid4().hex[:8]}"
    nodes = build_nodes(pb, gamma0)
    ids = [n.node_id for n in nodes]
    m = len(nodes)
    if adjacency.shape != (m, m):
        raise ValueError("adjacency must be (consumers + supplier) square")
    neighbors = {ids[i]: [ids[j] for j in np.flatnonzero(adjacency[i])] for i in range(m)}
    responses = {n.node_id: n.response for n in nodes}
    cm, c, L = pb.cost, pb.tariff, pb.local_supply

    def supply_factory(frozen: float, _unused: float):
        return lambda pi: -(L - frozen + cm.supply_response(pi, c))

    workers: list[_Node] = []
    for nd in nodes:
        common = dict(node=nd, neighbors=neighbors[nd.node_id], cycle=cycle, run_id=run_id, broker=broker,
                      k_max=k_max, tau_iter=tau_iter, wait_timeout=wait_timeout)
        if nd.node_id == SUPPLIER:
            w = _EnergyNode(*common.values(), all_ids=ids,
                            durable_window=durable_window if monitor else 10 ** 9, detect_after=detect_after,
                            tol_dispersion=1e-3 * max(c, 1.0), tol_excess=0.01 * cm.p_max,
                            power_meter=lambda i, pi: responses[i](pi), pb_supply=supply_factory)
        else:
            w = _Node(*common.values())
        workers.append(w)
    t0 = time.time()
    for w in workers:
        w.start()
    if fail is not None:
        victim = next(w for w in workers if w.node.node_id == fail[0])
        while victim.iterations < fail[1] and not victim.done.is_set():
            time.sleep(0.005)
        victim.silenced.set()
    for w in workers:
        w.done.wait(timeout=wait_timeout * 10)
    errors = [w.error for w in workers if w.error is not None]
    for w in workers:                       # disconnect first: it wakes the network loop, so that
        w.client.disconnect()               # loop_stop() returns at once instead of after its select timeout
    for w in workers:
        w.client.loop_stop()
    if errors:
        raise RuntimeError(f"{len(errors)} node(s) failed: {errors[0]!r}") from errors[0]
    energy = next(w for w in workers if isinstance(w, _EnergyNode))
    survivors = [w for w in workers if w.node.node_id not in energy.excluded]
    return CycleOutcome(
        pi={w.node.node_id: w.node.pi for w in survivors},
        p={w.node.node_id: w.node.l for w in survivors if w.node.node_id != SUPPLIER},
        iterations={w.node.node_id: w.iterations for w in survivors},
        stopped_by_monitor=energy.stopped_by_monitor, restarts=energy.restarts,
        duplicates_dropped=sum(w.dedup.dropped for w in workers), wall_time_s=time.time() - t0)
