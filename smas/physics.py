"""Physical models, weather and PV (illustrative orders of magnitude, winter scenario).

Thermal model 1R1C, exact discretisation with inputs held over the period:

    T(t+dt) = T_inf + (T - T_inf) * a,   T_inf = T_out + eta * R * p,   a = exp(-dt / (R C))
            = a0 + beta * p,             a0 = a T + (1-a) T_out,         beta = (1-a) eta R

so the next-period temperature is affine in p, which gives the quadratic
utility of ``smas.utility``. Lighting: E = E_daylight + k p (lux), measured in
units of 100 lux in the utility so that its weight is comparable to 1 degC.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Weather:
    t_out_mean: float = 9.0          # degC, winter day
    t_out_amplitude: float = 4.0     # degC, minimum around 05:00, maximum around 15:00
    pv_clear_sky_factor: float = 0.6
    pv_start_hour: float = 7.5
    pv_end_hour: float = 17.5
    daylight_peak_lux: float = 300.0
    daylight_start_hour: float = 8.0
    daylight_end_hour: float = 17.0

    def t_out(self, hour: float) -> float:
        return self.t_out_mean + self.t_out_amplitude * math.sin(2 * math.pi * (hour - 9.0) / 24.0)

    def pv_fraction(self, hour: float) -> float:
        if not self.pv_start_hour <= hour <= self.pv_end_hour:
            return 0.0
        x = (hour - self.pv_start_hour) / (self.pv_end_hour - self.pv_start_hour)
        return self.pv_clear_sky_factor * math.sin(math.pi * x)

    def daylight_lux(self, hour: float) -> float:
        if not self.daylight_start_hour <= hour <= self.daylight_end_hour:
            return 0.0
        x = (hour - self.daylight_start_hour) / (self.daylight_end_hour - self.daylight_start_hour)
        return self.daylight_peak_lux * math.sin(math.pi * x)


@dataclass(frozen=True)
class ThermalModel1R1C:
    r_c_per_kw: float       # R, degC/kW
    c_kwh_per_c: float      # C, kWh/degC
    eta: float              # COP of the heat pump
    dt_h: float

    @property
    def a(self) -> float:
        return math.exp(-self.dt_h / (self.r_c_per_kw * self.c_kwh_per_c))

    def linearize(self, t_in: float, t_out: float) -> tuple[float, float]:
        """(a0, beta) such that T_next = a0 + beta * p."""
        a = self.a
        return a * t_in + (1 - a) * t_out, (1 - a) * self.eta * self.r_c_per_kw

    def step(self, t_in: float, t_out: float, p_kw: float) -> float:
        a0, beta = self.linearize(t_in, t_out)
        return a0 + beta * p_kw


@dataclass(frozen=True)
class LuxModel:
    p_max_kw: float
    target_lux: float = 500.0
    full_power_factor: float = 0.8      # p_max * factor reaches the target with no daylight
    scale_lux: float = 100.0

    @property
    def k_lux_per_kw(self) -> float:
        return self.target_lux / (self.full_power_factor * self.p_max_kw)

    def linearize(self, daylight_lux: float) -> tuple[float, float]:
        return daylight_lux / self.scale_lux, self.k_lux_per_kw / self.scale_lux


@dataclass
class EVState:
    session_id: str | None = None
    energy_left_kwh: float = 0.0
    departure: int = 0


@dataclass
class BatteryState:
    capacity_kwh: float
    soc: float

    def feasible_power(self, request_kw: float, dt_h: float, soc_min: float, soc_max: float) -> float:
        """Clip a power request (>0 discharge) to the SOC window over one period."""
        if request_kw > 0:
            return min(request_kw, max(0.0, (self.soc - soc_min) * self.capacity_kwh / dt_h))
        return max(request_kw, -max(0.0, (soc_max - self.soc) * self.capacity_kwh / dt_h))

    def apply(self, power_kw: float, dt_h: float) -> None:
        self.soc -= power_kw * dt_h / self.capacity_kwh
