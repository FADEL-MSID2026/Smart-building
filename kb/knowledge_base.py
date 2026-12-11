"""Knowledge-base facade queried by the agents.

Two providers implement the same :class:`ParameterProvider` interface
(Strategy pattern), so the simulator can switch between them for RQ3:

* :class:`KnowledgeBase` - schedule-aware parameters. Static facts are read
  from the OWL ontology; time-dependent facts come from the rules inferred
  by Pellet and cached by :mod:`kb.materialize`.
* :class:`FixedParameterProvider` - the RQ3 baseline: the same static facts,
  tariff and EV sessions, but comfort weights and set-points that ignore the
  schedule.

Comfort policy (numeric values live in the ontology's ComfortProfile
individuals; the precedence order below is the only logic coded here):

    critical (R6, exam)    w = weightOccupied * examWeightFactor, T = setpointOccupied
    occupied (R1)          w = weightOccupied,                    T = setpointOccupied
    preconditioning (R2)   w = weightPreconditioning,             T = setpointOccupied
    unoccupied (default)   w = weightUnoccupied,                  T = setpointUnoccupied

Lighting only has a lux target when the room is occupied (or critical).
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from owlready2 import World

from .build_ontology import S4BLDG_IRI
from .materialize import DEFAULT_CACHE, DEFAULT_OWL, sha256_of

STATES = ("critical", "occupied", "preconditioning", "unoccupied")


class StaleCacheError(RuntimeError):
    """The materialised inferences do not match the current OWL file."""


# --------------------------------------------------------------------------
# Value objects returned to the agents
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ComfortParams:
    state: str               # one of STATES
    weight: float            # w_i(t) in U_i = 100 - w_i D_i - c(t) p_i
    setpoint_c: float        # T_i^set(t)
    lux_target: float        # 0 when the room is empty


@dataclass(frozen=True)
class Tariff:
    period_id: str
    period_kind: str         # OffPeakPeriod | StandardPeriod | PeakPeriod | Flat (ablation)
    price: float             # c(t), MAD/kWh, perceived by the agents (illustrative)


@dataclass(frozen=True)
class RoomPhysics:
    room_id: str
    bloc: str
    room_type: str
    area_m2: float
    r_c_per_kw: float
    c_kwh_per_c: float
    hvac_eta: float
    hvac_p_max_kw: float
    lighting_p_max_kw: float


@dataclass(frozen=True)
class EVDemand:
    session_id: str
    charger_id: str
    arrival: int             # minutes since midnight
    departure: int
    energy_needed_kwh: float
    p_max_kw: float


@dataclass(frozen=True)
class BuildingLimits:
    p_max_kw: float              # hard cap (transformer / breaker)
    p_sub_kw: float              # subscribed power; overrun is penalised in the REAL cost
    kappa: float                 # overrun penalty, MAD/kW^2h
    gamma: float                 # curvature of the purchase cost, MAD/kW^2h
    pv_peak_kw: float
    battery_capacity_kwh: float
    battery_power_kw: float
    soc_min: float
    soc_max: float
    soc_initial: float


@dataclass(frozen=True)
class BatteryDecision:
    power_kw: float              # > 0 discharge, < 0 charge (kW, before SOC clipping)
    rule: str                    # rule id, for the trace


@dataclass(frozen=True)
class AgentInfo:
    agent_id: str
    agent_type: str
    priority: int
    controls: str
    room_id: str | None
    actuator_topic: str | None


# --------------------------------------------------------------------------
# Strategy interface
# --------------------------------------------------------------------------
class ParameterProvider(ABC):
    """What an agent may ask the knowledge layer."""

    slot_minutes: int

    @abstractmethod
    def comfort(self, room_id: str, day: str, minute: int) -> ComfortParams: ...

    @abstractmethod
    def tariff(self, day: str, minute: int) -> Tariff: ...

    @abstractmethod
    def ev_demand(self, charger_id: str, day: str, minute: int) -> EVDemand | None: ...

    @abstractmethod
    def room_physics(self, room_id: str) -> RoomPhysics: ...

    @abstractmethod
    def building_limits(self) -> BuildingLimits: ...

    @abstractmethod
    def agents(self) -> dict[str, AgentInfo]: ...

    # Battery policy (decision A3): rule-based, identical in S1-S4, reads tariff knowledge only.
    def battery_rule(self, day: str, minute: int, soc: float) -> BatteryDecision:
        lim = self.building_limits()
        kind = self.tariff(day, minute).period_kind
        if kind == "PeakPeriod" and soc > lim.soc_min + 1e-9:
            return BatteryDecision(lim.battery_power_kw, "R7_battery_discharge_peak")
        if kind == "OffPeakPeriod":
            # Night: charge up to soc_max. Late evening: recharge only up to the initial SOC,
            # so that SOC(end of day) = SOC(start of day) (no fictitious stock value, guide 21.1).
            target = lim.soc_max if minute < 12 * 60 else lim.soc_initial
            if soc < target - 1e-9:
                return BatteryDecision(-lim.battery_power_kw, "R8_battery_charge_offpeak")
        return BatteryDecision(0.0, "R9_battery_idle")

    # EV urgency rule (R10): the comfort weight grows with the share of the remaining
    # time that full-power charging would need (u = 1: must charge at full power now).
    EV_WEIGHT_BASE = 0.5
    EV_WEIGHT_URGENCY = 9.5

    def ev_weight(self, urgency: float) -> tuple[float, str]:
        u = min(max(urgency, 0.0), 1.0)
        return self.EV_WEIGHT_BASE + self.EV_WEIGHT_URGENCY * u * u, "R10_ev_urgency"

    def snapshot(self, day: str, minute: int) -> dict[str, Any]:
        """All time-dependent parameters at one slot (JSON-serialisable).

        Used by the KB publisher to broadcast ``sma/kb/...`` messages (step 3)
        and by the experiment logger.
        """
        rooms = {rid: asdict(self.comfort(rid, day, minute)) for rid in self.rooms()}
        chargers = {}
        for info in self.agents().values():
            if info.agent_type == "EVChargerAgent":
                d = self.ev_demand(info.controls, day, minute)
                chargers[info.controls] = asdict(d) if d else None
        return {"day": day, "minute": self.slot_of(minute), "tariff": asdict(self.tariff(day, minute)),
                "rooms": rooms, "ev": chargers}

    def rooms(self) -> list[str]:
        return sorted({a.room_id for a in self.agents().values() if a.room_id})

    def slot_of(self, minute: int) -> int:
        if not 0 <= minute < 1440:
            raise ValueError(f"minute must be in [0, 1440), got {minute}")
        return (minute // self.slot_minutes) * self.slot_minutes


# --------------------------------------------------------------------------
# Schedule-aware provider (ontology + Pellet inferences)
# --------------------------------------------------------------------------
class KnowledgeBase(ParameterProvider):
    def __init__(self, owl_path: Path | str = DEFAULT_OWL, cache_path: Path | str = DEFAULT_CACHE,
                 auto_materialize: bool = False):
        self.owl_path = Path(owl_path)
        self.cache_path = Path(cache_path)
        self._ensure_cache(auto_materialize)
        self._inferred = json.loads(self.cache_path.read_text(encoding="utf-8"))

        self.world = World()
        self.onto = self.world.get_ontology(self.owl_path.resolve().as_uri()).load()
        self._load_static_facts()
        self._index_inferences()

    # ---- construction --------------------------------------------------
    def _ensure_cache(self, auto_materialize: bool) -> None:
        fresh = self.cache_path.exists() and json.loads(
            self.cache_path.read_text(encoding="utf-8")).get("owl_sha256") == sha256_of(self.owl_path)
        if fresh:
            return
        if auto_materialize:
            from .materialize import materialize
            materialize(self.owl_path, self.cache_path)
            return
        raise StaleCacheError(
            f"{self.cache_path} is missing or was computed from another version of "
            f"{self.owl_path.name}. Run: python -m kb.materialize")

    def _load_static_facts(self) -> None:
        o = self.onto
        slots = list(o.TimeSlot.instances())
        starts = sorted({s.slotStart for s in slots})
        self.slot_minutes = starts[1] - starts[0]
        self.days = sorted({s.slotDay for s in slots})

        building_cls = self.world[S4BLDG_IRI + "Building"]
        building = o.search_one(type=building_cls) if building_cls is not None else None
        pv = o.search_one(type=o.PVArray)
        bat = o.search_one(type=o.Battery)
        self._limits = BuildingLimits(
            p_max_kw=building.powerCapKw, p_sub_kw=building.subscribedPowerKw,
            kappa=building.overrunPenalty, gamma=building.gridCurvature,
            pv_peak_kw=pv.ratedPowerKw if pv is not None else 0.0,
            battery_capacity_kwh=bat.batteryCapacityKwh if bat is not None else 0.0,
            battery_power_kw=bat.ratedPowerKw if bat is not None else 0.0,
            soc_min=bat.socMin if bat is not None else 0.0,
            soc_max=bat.socMax if bat is not None else 0.0,
            soc_initial=bat.socInitial if bat is not None else 0.0,
        )

        self._rooms: dict[str, RoomPhysics] = {}
        self._profiles: dict[str, Any] = {}
        self._precond: dict[str, int] = {}
        for room in o.Room.instances():
            rid = room.identifier
            devices = {type(d).__name__: d for d in o.search(locatedIn=room)}
            room_type = next(c.name for c in room.is_a if c in o.Room.descendants() and c is not o.Room)
            self._rooms[rid] = RoomPhysics(
                room_id=rid, bloc=room.blocId, room_type=room_type, area_m2=room.areaM2,
                r_c_per_kw=room.thermalResistance, c_kwh_per_c=room.thermalCapacitance,
                hvac_eta=devices["HVACUnit"].hvacEfficiency,
                hvac_p_max_kw=devices["HVACUnit"].ratedPowerKw,
                lighting_p_max_kw=devices["LightingFixture"].ratedPowerKw,
            )
            self._profiles[rid] = room.hasComfortProfile
            self._precond[rid] = room.preconditioningMinutes

        self._agents: dict[str, AgentInfo] = {}
        for ag in o.SoftwareAgent.instances():
            dev = ag.controls
            self._agents[ag.identifier] = AgentInfo(
                agent_id=ag.identifier, agent_type=type(ag).__name__, priority=ag.hasPriority,
                controls=dev.identifier if dev else None,
                room_id=ag.managesRoom.identifier if ag.managesRoom else None,
                actuator_topic=getattr(dev, "mqttTopic", None) if dev else None,
            )

        self._tariffs: dict[str, Tariff] = {
            t.identifier: Tariff(t.identifier, type(t).__name__, t.basePrice)
            for t in o.TariffPeriod.instances()
        }
        self._chargers = {c.identifier: c for c in o.EVCharger.instances()}
        self._ev_sessions = [
            EVDemand(s.identifier, s.usesCharger.identifier, s.startsAt, s.endsAt,
                     s.energyNeededKwh, s.usesCharger.ratedPowerKw)
            for s in o.EVSession.instances()
        ]
        self._ev_session_days = {s.identifier: s.onDay for s in o.EVSession.instances()}
        self._events = [
            {"id": e.identifier, "kind": type(e).__name__, "label": e.label,
             "room": e.takesPlaceIn.identifier, "day": e.onDay, "start": e.startsAt, "end": e.endsAt}
            for e in o.ScheduledEvent.instances()
        ]

    def _index_inferences(self) -> None:
        inf = self._inferred
        self._state_sets = {
            name: {(room, key) for room, keys in inf[rel].items() for key in keys}
            for name, rel in [("critical", "criticalOccupancyDuring"),
                              ("occupied", "occupiedDuring"),
                              ("preconditioning", "preconditioningDuring")]
        }
        self._ev_present = {(c, key) for c, keys in inf["evPresentDuring"].items() for key in keys}
        self._slot_tariff = inf["inTariffPeriod"]

    def _key(self, day: str, minute: int) -> str:
        if day not in self.days:
            raise KeyError(f"day {day!r} is not in the knowledge base (available: {self.days})")
        return f"{day}@{self.slot_of(minute)}"

    # ---- ParameterProvider ----------------------------------------------
    def occupancy_state(self, room_id: str, day: str, minute: int) -> str:
        if room_id not in self._rooms:
            raise KeyError(f"unknown room {room_id!r}")
        key = self._key(day, minute)
        for state in ("critical", "occupied", "preconditioning"):
            if (room_id, key) in self._state_sets[state]:
                return state
        return "unoccupied"

    def comfort(self, room_id: str, day: str, minute: int) -> ComfortParams:
        state = self.occupancy_state(room_id, day, minute)
        p = self._profiles[room_id]
        if state == "critical":
            return ComfortParams(state, p.weightOccupied * p.examWeightFactor,
                                 p.setpointOccupied, p.luxTargetOccupied)
        if state == "occupied":
            return ComfortParams(state, p.weightOccupied, p.setpointOccupied, p.luxTargetOccupied)
        if state == "preconditioning":
            return ComfortParams(state, p.weightPreconditioning, p.setpointOccupied, 0.0)
        return ComfortParams(state, p.weightUnoccupied, p.setpointUnoccupied, 0.0)

    def tariff(self, day: str, minute: int) -> Tariff:
        return self._tariffs[self._slot_tariff[self._key(day, minute)]]

    def ev_demand(self, charger_id: str, day: str, minute: int) -> EVDemand | None:
        key = self._key(day, minute)
        if (charger_id, key) not in self._ev_present:
            return None
        m = self.slot_of(minute)
        for s in self._ev_sessions:
            if (s.charger_id == charger_id and self._ev_session_days[s.session_id] == day
                    and s.arrival <= m < s.departure):
                return s
        raise RuntimeError(f"inference/ABox mismatch for {charger_id} at {key}")

    def room_physics(self, room_id: str) -> RoomPhysics:
        return self._rooms[room_id]

    def preconditioning_minutes(self, room_id: str) -> int:
        return self._precond[room_id]

    def building_limits(self) -> BuildingLimits:
        return self._limits

    def agents(self) -> dict[str, AgentInfo]:
        return dict(self._agents)

    # ---- explainability & ad-hoc queries --------------------------------
    def explain(self, room_id: str, day: str, minute: int) -> dict[str, Any]:
        """Why does the room have these parameters at this slot?"""
        m = self.slot_of(minute)
        params = self.comfort(room_id, day, minute)
        rule = {"critical": "R6_critical_occupancy", "occupied": "R1_occupancy",
                "preconditioning": "R2_preconditioning", "unoccupied": "default (no rule fired)"}
        horizon = self.preconditioning_minutes(room_id) if params.state == "preconditioning" else 0
        support = [e for e in self._events
                   if e["room"] == room_id and e["day"] == day and e["start"] < m + self.slot_minutes + horizon
                   and e["end"] > m]
        tariff = self.tariff(day, minute)
        return {"room": room_id, "day": day, "slot": f"{m // 60:02d}:{m % 60:02d}",
                "state": params.state, "rule": rule[params.state], "supporting_events": support,
                "parameters": asdict(params), "comfort_profile": self._profiles[room_id].identifier,
                "tariff": {"period": tariff.period_id, "rule": "R3_tariff_period",
                           "peak_slot": tariff.period_kind == "PeakPeriod"}}

    def sparql(self, query: str) -> list[list[Any]]:
        """Run a SPARQL query on the asserted ontology (no inferences)."""
        prefixes = f"PREFIX sb: <{self.onto.base_iri}>\n"
        return list(self.world.sparql(prefixes + query))

    def events(self, day: str | None = None) -> list[dict[str, Any]]:
        return [e for e in self._events if day is None or e["day"] == day]


# --------------------------------------------------------------------------
# RQ3 baseline: same facts, schedule-blind comfort parameters
# --------------------------------------------------------------------------
class FixedParameterProvider(ParameterProvider):
    """Fixed comfort weights and set-points, independent of the schedule.

    policy="always_occupied" (default) mimics a building run on fixed
    comfort settings all day: every room always gets its occupied weight,
    set-point and lux target. policy="mean" uses the time-average of the
    schedule-aware weight over the day, so both providers spend the same
    total "comfort budget" (a fairer but less common baseline).
    Tariff, EV sessions and physics are delegated to the knowledge base,
    so only the comfort parameterisation differs between the two providers.
    """

    def __init__(self, kb: KnowledgeBase, policy: str = "always_occupied", day: str | None = None):
        if policy not in ("always_occupied", "mean"):
            raise ValueError("policy must be 'always_occupied' or 'mean'")
        self.kb, self.policy = kb, policy
        self.slot_minutes = kb.slot_minutes
        self._fixed: dict[str, ComfortParams] = {}
        for rid in kb.rooms():
            p = kb._profiles[rid]
            if policy == "always_occupied":
                self._fixed[rid] = ComfortParams("fixed", p.weightOccupied, p.setpointOccupied,
                                                 p.luxTargetOccupied)
            else:
                d = day or kb.days[0]
                ws = [kb.comfort(rid, d, m).weight for m in range(0, 1440, kb.slot_minutes)]
                occ = [kb.comfort(rid, d, m).lux_target for m in range(0, 1440, kb.slot_minutes)]
                self._fixed[rid] = ComfortParams("fixed", sum(ws) / len(ws), p.setpointOccupied,
                                                 sum(occ) / len(occ))

    def comfort(self, room_id: str, day: str, minute: int) -> ComfortParams:
        self.slot_of(minute)
        return self._fixed[room_id]

    def tariff(self, day: str, minute: int) -> Tariff:
        return self.kb.tariff(day, minute)

    def ev_demand(self, charger_id: str, day: str, minute: int) -> EVDemand | None:
        return self.kb.ev_demand(charger_id, day, minute)

    def room_physics(self, room_id: str) -> RoomPhysics:
        return self.kb.room_physics(room_id)

    def building_limits(self) -> BuildingLimits:
        return self.kb.building_limits()

    def agents(self) -> dict[str, AgentInfo]:
        return self.kb.agents()


# --------------------------------------------------------------------------
# RQ3 ablation: remove a group of knowledge, keep everything else
# --------------------------------------------------------------------------
class AblatedProvider(ParameterProvider):
    """Decorator of the knowledge base for the ablation of RQ3.

    Two knowledge groups can be removed independently:

    * ``occupation`` (rules R1, R2, R6): without it, comfort parameters are
      schedule-blind (``FixedParameterProvider``, policy ``always_occupied``);
    * ``tariff`` (rules R3, R4, and the battery rules R7-R8 that read the
      tariff period): without it, every slot gets the same flat price (the
      time average of the period prices) and the battery stays idle.

    Physics, EV sessions and the contract are always delegated to the
    knowledge base, so the four variants differ only by the removed knowledge.
    """

    def __init__(self, kb: KnowledgeBase, occupation: bool = True, tariff: bool = True):
        self.kb, self.use_occupation, self.use_tariff = kb, occupation, tariff
        self.slot_minutes = kb.slot_minutes
        self._fixed = None if occupation else FixedParameterProvider(kb, "always_occupied")
        day = kb.days[0]
        prices = [kb.tariff(day, m).price for m in range(0, 1440, kb.slot_minutes)]
        self._flat = Tariff("tariff-flat", "Flat", sum(prices) / len(prices))

    @property
    def label(self) -> str:
        return {(False, False): "none", (True, False): "occupation_only",
                (False, True): "tariff_only", (True, True): "full"}[(self.use_occupation, self.use_tariff)]

    def comfort(self, room_id: str, day: str, minute: int) -> ComfortParams:
        return (self.kb if self.use_occupation else self._fixed).comfort(room_id, day, minute)

    def tariff(self, day: str, minute: int) -> Tariff:
        self.slot_of(minute)
        return self.kb.tariff(day, minute) if self.use_tariff else self._flat

    def ev_demand(self, charger_id: str, day: str, minute: int) -> EVDemand | None:
        return self.kb.ev_demand(charger_id, day, minute)

    def room_physics(self, room_id: str) -> RoomPhysics:
        return self.kb.room_physics(room_id)

    def building_limits(self) -> BuildingLimits:
        return self.kb.building_limits()

    def agents(self) -> dict[str, AgentInfo]:
        return self.kb.agents()
