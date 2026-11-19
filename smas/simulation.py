"""Closed-loop simulation of one day (in-memory engine).

At each period: agents build their utilities from the knowledge base and
their state -> one SlotProblem -> the strategy decides -> the decisions are
applied to the physics (actuator feedback) -> metrics are recorded on the
TRUE occupancy (different from the timetable read by the knowledge base).

``record_problems=True`` keeps every SlotProblem, so that S1, S2 and S4 can be
compared on identical instances (protocole pré-enregistré, « instances identiques » ; voir l'article).
The MQTT runtime (``smas.comm.runtime``) executes S3 on a real broker and is
tested to produce the same decisions as this engine.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from kb.knowledge_base import ParameterProvider
from .agents import EVChargerAgent, HVACAgent, SlotContext, build_agents
from .consensus import make_graph, run_consensus
from .cost import CostModel
from .metrics import degree_hours_below
from .occupancy import OccupancyNoise, true_occupancy
from .physics import Weather
from .problem import SlotProblem
from .solvers import solve_nash_orders, solve_optimum, solve_selfish

STRATEGIES = ("S1", "S2", "S3", "S4")


@dataclass(frozen=True)
class S3Config:
    topology: str = "mesh"
    gamma0: float = 0.1
    k_max: int = 3000
    loss: float = 0.0
    loss_mode: str = "wait"
    graph_seed: int = 7
    engine: str = "memory"           # "memory" (reference), "fast" (vectorised, validated) or "mqtt" (broker)
    broker: object | None = None     # smas.comm.runtime.BrokerConfig when engine == "mqtt"


@dataclass
class DayResult:
    strategy: str
    provider: str
    day: str
    seed: int
    minutes: np.ndarray
    p: np.ndarray                    # (slots, consumers)
    ids: list[str]
    grid_import: np.ndarray
    local_supply: np.ndarray
    welfare: np.ndarray
    price: np.ndarray                # internal price (S3/S4), tariff for S1, nan for S2
    tariff: np.ndarray
    temperatures: np.ndarray         # (slots+1, rooms) start-of-slot temperatures, then final
    setpoints_occupied: dict[str, float]
    true_occupancy: dict[str, np.ndarray]
    rooms: list[str]
    breaker: np.ndarray
    s3_iterations: np.ndarray
    s3_durable: np.ndarray
    nash_max_gain: np.ndarray
    ev_unserved_kwh: float
    battery_soc: np.ndarray
    trace: dict[str, int]
    problems: list[SlotProblem] = field(default_factory=list)

    @property
    def dt_h(self) -> float:
        return float(self.minutes[1] - self.minutes[0]) / 60.0

    def peak_import(self) -> float:
        return float(self.grid_import.max())

    def discomfort_degree_hours(self) -> float:
        total = 0.0
        for k, r in enumerate(self.rooms):
            temps = self.temperatures[1:, k]          # temperature reached at the end of each slot
            total += degree_hours_below(temps, np.full(len(temps), self.setpoints_occupied[r]),
                                        self.true_occupancy[r], self.dt_h)
        return total


def decide(pb: SlotProblem, strategy: str, s3: S3Config, graph: np.ndarray | None,
           nash_orders: int = 20, seed: int = 0) -> tuple[np.ndarray, dict]:
    if strategy == "S1":
        p, info = solve_selfish(pb)
        return p, {"breaker": info["breaker_tripped"], "price": pb.tariff}
    if strategy == "S4":
        opt = solve_optimum(pb)
        return opt.p, {"breaker": False, "price": opt.price}
    if strategy == "S2":
        runs = solve_nash_orders(pb, n_orders=nash_orders, seed=seed)
        worst = min(runs, key=lambda r: pb.welfare(r.p))
        return worst.p, {"breaker": False, "price": float("nan"),
                         "nash_max_gain": max(r.max_gain for r in runs)}
    if strategy == "S3" and s3.engine == "mqtt":
        from .comm.runtime import run_cycle_mqtt
        out = run_cycle_mqtt(pb, graph, cycle=int(pb.meta.get("minute", 0)) // 15, broker=s3.broker,
                             gamma0=s3.gamma0, k_max=s3.k_max, run_id=pb.meta.get("run_id"))
        p = np.clip(np.array([out.p[i] for i in pb.ids]), pb.p_min(), pb.p_max())
        breaker = p.sum() > pb.load_cap + 1e-9
        if breaker:
            flex = p - pb.p_min()
            p = pb.p_min() + flex * (pb.load_cap - pb.p_min().sum()) / max(flex.sum(), 1e-12)
        return p, {"breaker": breaker, "price": float(np.mean(list(out.pi.values()))),
                   "iterations": max(out.iterations.values()), "durable": out.stopped_by_monitor}
    if strategy == "S3":
        opt = solve_optimum(pb)                       # measurement only (never seen by the agents)
        if s3.engine == "fast":
            from .consensus_fast import run_consensus_fast
            run = run_consensus_fast(pb, graph, opt.price, opt.p, gamma0=s3.gamma0, k_max=s3.k_max,
                                     loss=s3.loss, loss_mode=s3.loss_mode, seed=seed)
        else:
            run = run_consensus(pb, graph, opt.price, gamma0=s3.gamma0, k_max=s3.k_max, loss=s3.loss,
                                loss_mode=s3.loss_mode, seed=seed, p_star=opt.p)
        p = np.clip(run.p, pb.p_min(), pb.p_max())
        breaker = p.sum() > pb.load_cap + 1e-9
        if breaker:                                   # physical protection if the negotiation ended off-balance
            flex = p - pb.p_min()
            p = pb.p_min() + flex * (pb.load_cap - pb.p_min().sum()) / max(flex.sum(), 1e-12)
        return p, {"breaker": breaker, "price": float(np.mean(run.pi)), "iterations": run.iterations,
                   "durable": run.durable_at is not None}
    raise ValueError(f"unknown strategy {strategy!r}")


def simulate_day(provider: ParameterProvider, strategy: str, day: str = "Mon", seed: int = 0, *,
                 s3: S3Config = S3Config(), noise: OccupancyNoise = OccupancyNoise(),
                 weather: Weather = Weather(), t_init: float = 16.0, nash_orders: int = 20,
                 record_problems: bool = False, provider_label: str | None = None) -> DayResult:
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}")
    base = getattr(provider, "kb", provider)
    slot_min = provider.slot_minutes
    dt_h = slot_min / 60.0
    lim = provider.building_limits()
    cost = CostModel(lim.p_max_kw, lim.p_sub_kw, lim.kappa, lim.gamma, dt_h)
    consumers, energy = build_agents(provider, dt_h, t_init)
    ids = [a.agent_id for a in consumers]
    hvacs = [a for a in consumers if isinstance(a, HVACAgent)]
    rooms = [a.room_id for a in hvacs]
    graph = make_graph(s3.topology, len(consumers) + 1, seed=s3.graph_seed) if strategy == "S3" else None

    run_id = f"run-{day.lower()}-{strategy.lower()}-s{seed}-{np.random.default_rng().integers(1 << 30):x}"
    rng = np.random.default_rng(seed)
    room_types = {r: base.room_physics(r).room_type for r in rooms}
    occ = true_occupancy(base.events(day), room_types, day, slot_min, rng, noise)
    set_occ = {r: base._profiles[r].setpointOccupied for r in rooms}

    n = 1440 // slot_min
    P = np.zeros((n, len(consumers)))
    imp, sup, wel, price, tar = (np.zeros(n) for _ in range(5))
    brk, s3_it, s3_ok = np.zeros(n, bool), np.zeros(n, int), np.zeros(n, bool)
    gains, soc = np.full(n, np.nan), np.zeros(n + 1)
    temps = np.zeros((n + 1, len(rooms)))
    temps[0] = [a.temperature for a in hvacs]
    soc[0] = energy.battery.soc
    problems = []

    for k in range(n):
        ctx = SlotContext(day, k * slot_min, dt_h, weather)
        utils = [a.utility(provider, ctx) for a in consumers]
        L = energy.local_supply(provider, ctx)
        pb = SlotProblem(ids, utils, cost, provider.tariff(day, ctx.minute).price, L,
                         meta={"minute": ctx.minute, "temps": temps[k].copy(), "run_id": run_id})
        p, info = decide(pb, strategy, s3, graph, nash_orders, seed=seed * 1000 + k)
        for a, x in zip(consumers, p):
            a.apply(float(x), ctx)
        energy.apply_battery(ctx)
        P[k], imp[k], sup[k], wel[k] = p, pb.grid_import(p), L, pb.welfare(p)
        price[k], tar[k], brk[k] = info["price"], pb.tariff, info["breaker"]
        s3_it[k], s3_ok[k] = info.get("iterations", 0), info.get("durable", False)
        gains[k] = info.get("nash_max_gain", np.nan)
        temps[k + 1] = [a.temperature for a in hvacs]
        soc[k + 1] = energy.battery.soc
        if record_problems:
            problems.append(pb)

    ev = [a for a in consumers if isinstance(a, EVChargerAgent)]
    unserved = sum(a.unserved_kwh + a.state.energy_left_kwh for a in ev)
    trace: dict[str, int] = {}
    for a in [*consumers, energy]:
        for rule, cnt in a.trace.items():
            trace[rule] = trace.get(rule, 0) + cnt
    label = provider_label or getattr(provider, "label", type(provider).__name__)
    return DayResult(strategy, label, day, seed, np.arange(n) * slot_min, P, ids, imp, sup, wel, price, tar,
                     temps, set_occ, occ, rooms, brk, s3_it, s3_ok, gains, unserved, soc, trace, problems)
