"""Real grid cost and supply response (modelling doc, sections 2.4 and 3).

Grid import s = max(0, P - L), where P is the total consumption and
L = PV + b the free local supply (b > 0 battery discharge, b < 0 charge).
The transformer / subscription caps the import: s <= P_max.

    C_grid(s) = c * s + gamma/2 * s^2 + kappa * max(0, s - P_sub)^2     (REAL cost)

Agents perceive the period tariff c only (decision A1); gamma and kappa are
physical costs of the building. Local surplus (P < L) is not sold back.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CostModel:
    p_max: float      # import cap, kW
    p_sub: float      # subscribed power, kW
    kappa: float      # overrun penalty, MAD/kW^2h
    gamma: float      # curvature, MAD/kW^2h
    dt_h: float = 0.25

    def __post_init__(self) -> None:
        if self.gamma <= 0:
            raise ValueError("gamma must be > 0 (strictly convex cost, unique supply response)")
        if not 0 < self.p_sub <= self.p_max:
            raise ValueError("need 0 < p_sub <= p_max")

    # ---- cost per hour (MAD/h); multiply by dt_h for one period -----------------
    def grid_cost_rate(self, s: float, c: float) -> float:
        s = max(s, 0.0)
        over = max(0.0, s - self.p_sub)
        return c * s + 0.5 * self.gamma * s * s + self.kappa * over * over

    def marginal_cost(self, s: float, c: float) -> float:
        s = max(s, 0.0)
        return c + self.gamma * s + 2.0 * self.kappa * max(0.0, s - self.p_sub)

    def import_of(self, total_load: float, local_supply: float) -> float:
        return max(0.0, total_load - local_supply)

    def bill_rate(self, total_load: float, local_supply: float, c: float) -> float:
        return self.grid_cost_rate(self.import_of(total_load, local_supply), c)

    def bill_marginal(self, total_load: float, local_supply: float, c: float) -> float:
        """d bill / dP (0 while the load is covered by local supply)."""
        if total_load <= local_supply:
            return 0.0
        return self.marginal_cost(total_load - local_supply, c)

    def supply_response(self, price: float, c: float) -> float:
        """Grid import offered at internal price `price`: argmax_s price*s - C_grid(s), s in [0, P_max]."""
        if price <= c:
            return 0.0
        s = (price - c) / self.gamma
        if s > self.p_sub:
            s = (price - c + 2.0 * self.kappa * self.p_sub) / (self.gamma + 2.0 * self.kappa)
        return min(s, self.p_max)

    def supply_lipschitz(self) -> float:
        return 1.0 / self.gamma
