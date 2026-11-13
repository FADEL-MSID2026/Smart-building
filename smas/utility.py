"""Quadratic comfort utility (modelling doc, section 2).

    D(p) = (a0 + beta * p - ref)^2                 discomfort after one period
    U(p) = constant - w * D(p) - price * p          utility seen by the agent

``a0`` is the value reached without power (free evolution), ``beta`` the
effect of one kW over the period, ``ref`` the reference (set-point, lux target,
energy still due). With w > 0 and beta != 0, U is strictly concave and the best
response to a price is unique and explicit (clipped first-order condition).
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class QuadraticComfortUtility:
    weight: float
    a0: float
    beta: float
    ref: float
    p_min: float
    p_max: float
    constant: float = 100.0

    def __post_init__(self) -> None:
        if self.weight <= 0 or self.beta == 0:
            raise ValueError("weight must be > 0 and beta != 0 (strict concavity)")
        if not (0.0 <= self.p_min <= self.p_max + 1e-12):
            raise ValueError(f"invalid bounds [{self.p_min}, {self.p_max}]")

    # ---- values ----------------------------------------------------------
    def discomfort(self, p: float) -> float:
        d = self.a0 + self.beta * p - self.ref
        return d * d

    def comfort_value(self, p: float) -> float:
        """Part of U that enters social welfare (prices are transfers)."""
        return self.constant - self.weight * self.discomfort(p)

    def value(self, p: float, price: float) -> float:
        return self.comfort_value(p) - price * p

    def marginal_comfort(self, p: float) -> float:
        """d/dp of comfort_value."""
        return -2.0 * self.weight * self.beta * (self.a0 + self.beta * p - self.ref)

    # ---- decision ----------------------------------------------------------
    def unconstrained_argmax(self, price: float) -> float:
        return (self.ref - self.a0) / self.beta - price / (2.0 * self.weight * self.beta ** 2)

    def best_response(self, price: float, upper: float | None = None) -> float:
        """argmax_p U(p) on [p_min, min(p_max, upper)]."""
        hi = self.p_max if upper is None else min(self.p_max, upper)
        hi = max(hi, self.p_min)
        return min(max(self.unconstrained_argmax(price), self.p_min), hi)

    def lipschitz(self) -> float:
        """Maximal slope |dp*/dprice| of the best response (0 if the agent is pinned)."""
        if self.p_max - self.p_min <= 1e-12:
            return 0.0
        return 1.0 / (2.0 * self.weight * self.beta ** 2)

    def demand_at_zero_price(self) -> float:
        return self.best_response(0.0)

    def is_pinned(self) -> bool:
        return math.isclose(self.p_min, self.p_max, abs_tol=1e-12)
