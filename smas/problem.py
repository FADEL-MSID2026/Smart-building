"""One decision period, shared by every scenario (S1-S4).

All scenarios receive exactly the same SlotProblem; they differ only by the
coordination mechanism. Welfare uses comfort values and the REAL grid cost
(internal prices and bill shares are transfers and never enter W).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .cost import CostModel
from .utility import QuadraticComfortUtility


@dataclass
class SlotProblem:
    ids: list[str]
    utilities: list[QuadraticComfortUtility]
    cost: CostModel
    tariff: float                 # c(t), perceived by the agents
    local_supply: float           # L = PV + battery (kW, can be < 0 when the battery charges)
    meta: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.ids) != len(self.utilities):
            raise ValueError("ids and utilities must have the same length")
        # The hard cap must leave room for the mandatory minimum consumption.
        if sum(u.p_min for u in self.utilities) > self.load_cap + 1e-9:
            raise ValueError("infeasible slot: sum of p_min exceeds P_max + local supply")

    @property
    def n(self) -> int:
        return len(self.utilities)

    @property
    def load_cap(self) -> float:
        """Coupling constraint on consumption: sum_i p_i <= P_max + L."""
        return self.cost.p_max + self.local_supply

    def p_min(self) -> np.ndarray:
        return np.array([u.p_min for u in self.utilities])

    def p_max(self) -> np.ndarray:
        return np.array([u.p_max for u in self.utilities])

    def grid_import(self, p: np.ndarray) -> float:
        return self.cost.import_of(float(np.sum(p)), self.local_supply)

    def real_cost(self, p: np.ndarray) -> float:
        return self.cost.bill_rate(float(np.sum(p)), self.local_supply, self.tariff)

    def comfort_values(self, p: np.ndarray) -> np.ndarray:
        return np.array([u.comfort_value(x) for u, x in zip(self.utilities, p)])

    def welfare(self, p: np.ndarray) -> float:
        return float(np.sum(self.comfort_values(p)) - self.real_cost(p))

    def demand(self, price: float) -> np.ndarray:
        return np.array([u.best_response(price) for u in self.utilities])

    def feasible(self, p: np.ndarray, tol: float = 1e-7) -> bool:
        return bool(np.all(p >= self.p_min() - tol) and np.all(p <= self.p_max() + tol)
                    and np.sum(p) <= self.load_cap + tol)
