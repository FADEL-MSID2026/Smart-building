"""Utility agents built from the knowledge base (class diagram, package "Agents").

Every agent, at each period, (1) updates its state from observations,
(2) queries the ParameterProvider, (3) builds its QuadraticComfortUtility.
The coordination strategy (S1-S4) then decides the power. Agents never see
the strategy's internals, and the strategy never reads the knowledge base:
both only meet through the utilities (patron Strategy, design README).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from kb.knowledge_base import ParameterProvider
from .physics import BatteryState, EVState, LuxModel, ThermalModel1R1C, Weather
from .utility import QuadraticComfortUtility


@dataclass
class SlotContext:
    day: str
    minute: int
    dt_h: float
    weather: Weather

    @property
    def hour(self) -> float:
        return self.minute / 60.0


@dataclass
class UtilityAgent:
    agent_id: str
    trace: dict[str, int] = field(default_factory=dict, init=False)

    def _fired(self, rule: str) -> None:
        self.trace[rule] = self.trace.get(rule, 0) + 1

    def utility(self, kb: ParameterProvider, ctx: SlotContext) -> QuadraticComfortUtility:
        raise NotImplementedError

    def apply(self, p_kw: float, ctx: SlotContext) -> None:
        """Update the internal state with the power ACTUALLY applied (actuator feedback)."""


@dataclass
class HVACAgent(UtilityAgent):
    room_id: str = ""
    model: ThermalModel1R1C | None = None
    p_max: float = 0.0
    temperature: float = 16.0
    last_setpoint: float = field(default=16.0, init=False)

    def utility(self, kb, ctx):
        c = kb.comfort(self.room_id, ctx.day, ctx.minute)
        self._fired(f"comfort:{c.state}")
        self.last_setpoint = c.setpoint_c
        a0, beta = self.model.linearize(self.temperature, ctx.weather.t_out(ctx.hour))
        return QuadraticComfortUtility(c.weight, a0, beta, c.setpoint_c, 0.0, self.p_max)

    def apply(self, p_kw, ctx):
        self.temperature = self.model.step(self.temperature, ctx.weather.t_out(ctx.hour), p_kw)


@dataclass
class LightingAgent(UtilityAgent):
    room_id: str = ""
    model: LuxModel | None = None
    p_max: float = 0.0
    lighting_weight_factor: float = 1.0

    def utility(self, kb, ctx):
        c = kb.comfort(self.room_id, ctx.day, ctx.minute)
        a0, beta = self.model.linearize(ctx.weather.daylight_lux(ctx.hour))
        ref = c.lux_target / self.model.scale_lux
        return QuadraticComfortUtility(c.weight * self.lighting_weight_factor, a0, beta, ref, 0.0, self.p_max)


@dataclass
class EVChargerAgent(UtilityAgent):
    charger_id: str = ""
    p_max: float = 0.0
    state: EVState = field(default_factory=EVState)
    unserved_kwh: float = field(default=0.0, init=False)

    def utility(self, kb, ctx):
        demand = kb.ev_demand(self.charger_id, ctx.day, ctx.minute)
        if demand is None:
            if self.state.session_id is not None:          # departure: account for unserved energy
                self.unserved_kwh += self.state.energy_left_kwh
                self.state = EVState()
            return QuadraticComfortUtility(1.0, 0.0, 1.0, 0.0, 0.0, 0.0)   # pinned at 0
        if demand.session_id != self.state.session_id:
            self.state = EVState(demand.session_id, demand.energy_needed_kwh, demand.departure)
        slots_left = max(1, (self.state.departure - ctx.minute) // int(round(ctx.dt_h * 60)))
        e = self.state.energy_left_kwh
        slot_energy = self.p_max * ctx.dt_h
        urgency = e / (slot_energy * slots_left) if slots_left else 1.0
        w, rule = kb.ev_weight(urgency)
        self._fired(rule)
        # Hard constraint (decision A3): what cannot be delivered later must be delivered now.
        p_min = min(self.p_max, max(0.0, (e - slot_energy * (slots_left - 1)) / ctx.dt_h))
        p_cap = min(self.p_max, e / ctx.dt_h)
        p_min = min(p_min, p_cap)
        # D = (slots still needed after this period)^2, in units of full-power slots.
        return QuadraticComfortUtility(w, 0.0, 1.0 / self.p_max, e / slot_energy, p_min, p_cap)

    def apply(self, p_kw, ctx):
        if self.state.session_id is not None:
            self.state.energy_left_kwh = max(0.0, self.state.energy_left_kwh - p_kw * ctx.dt_h)


@dataclass
class EnergyAgent(UtilityAgent):
    battery: BatteryState | None = None
    pv_peak_kw: float = 0.0
    last_battery_kw: float = field(default=0.0, init=False)

    def local_supply(self, kb: ParameterProvider, ctx: SlotContext) -> float:
        """L = PV + battery power decided by the rules (R7-R9), clipped to the SOC window."""
        lim = kb.building_limits()
        decision = kb.battery_rule(ctx.day, ctx.minute, self.battery.soc)
        self._fired(decision.rule)
        soc_cap = lim.soc_max if ctx.minute < 12 * 60 else lim.soc_initial
        b = self.battery.feasible_power(decision.power_kw, ctx.dt_h, lim.soc_min, soc_cap)
        self.last_battery_kw = b
        return self.pv_peak_kw * ctx.weather.pv_fraction(ctx.hour) + b

    def apply_battery(self, ctx: SlotContext) -> None:
        self.battery.apply(self.last_battery_kw, ctx.dt_h)


def build_agents(kb: ParameterProvider, dt_h: float, t_init: float = 16.0
                 ) -> tuple[list[UtilityAgent], EnergyAgent]:
    """Consumers in a fixed, sorted order (HVAC, lighting, EV), plus the EnergyAgent."""
    consumers: list[UtilityAgent] = []
    infos = kb.agents()
    for info in sorted(infos.values(), key=lambda a: (a.agent_type, a.agent_id)):
        if info.agent_type == "HVACAgent":
            ph = kb.room_physics(info.room_id)
            consumers.append(HVACAgent(info.agent_id.lower(), room_id=info.room_id,
                                       model=ThermalModel1R1C(ph.r_c_per_kw, ph.c_kwh_per_c, ph.hvac_eta, dt_h),
                                       p_max=ph.hvac_p_max_kw, temperature=t_init))
        elif info.agent_type == "LightingAgent":
            ph = kb.room_physics(info.room_id)
            consumers.append(LightingAgent(info.agent_id.lower(), room_id=info.room_id,
                                           model=LuxModel(ph.lighting_p_max_kw), p_max=ph.lighting_p_max_kw))
        elif info.agent_type == "EVChargerAgent":
            ch = info.controls
            base = getattr(kb, "kb", kb)                    # AblatedProvider wraps the KnowledgeBase
            p_max = next(d.p_max_kw for day in base.days for m in range(0, 1440, base.slot_minutes)
                         if (d := base.ev_demand(ch, day, m)) is not None)
            consumers.append(EVChargerAgent(info.agent_id.lower(), charger_id=ch, p_max=p_max))
    lim = kb.building_limits()
    energy = EnergyAgent("energy-agent", battery=BatteryState(lim.battery_capacity_kwh, lim.soc_initial),
                         pv_peak_kw=lim.pv_peak_kw)
    order = {"HVACAgent": 0, "LightingAgent": 1, "EVChargerAgent": 2}
    consumers.sort(key=lambda a: (order[type(a).__name__], a.agent_id))
    return consumers, energy
