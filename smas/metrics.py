"""Metrics of the pre-registered protocol (defined before any result; see the article)."""
from __future__ import annotations

import numpy as np


def price_of_anarchy(w_opt: float, w_nash: float) -> float:
    """W(S4) / W(S2). Diluted by the constant 100 of the utilities: report with normalised_loss."""
    if w_nash <= 0:
        raise ValueError("PoA ratio undefined for non-positive equilibrium welfare")
    return w_opt / w_nash


def normalised_loss(w_opt: float, w_nash: float, w_selfish: float, eps: float = 1e-6) -> float | None:
    """[W(S4) - W(S2)] / [W(S4) - W(S1)]; invariant to additive constants. None if undefined."""
    gap = w_opt - w_selfish
    if gap <= eps:
        return None
    return (w_opt - w_nash) / gap


def jain(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=float)
    if x.size == 0:
        raise ValueError("Jain index of an empty set")
    s2 = float(np.sum(x * x))
    return float(np.sum(x) ** 2 / (x.size * s2)) if s2 > 0 else 1.0


def satisfaction_ratios(served: np.ndarray, demanded: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    """r_i = served / demanded for agents with a positive demand (others excluded, as declared)."""
    served, demanded = np.asarray(served, float), np.asarray(demanded, float)
    mask = demanded > eps
    return np.clip(served[mask] / demanded[mask], 0.0, None)


def degree_hours_below(temps: np.ndarray, setpoints: np.ndarray, occupied: np.ndarray, dt_h: float) -> float:
    """Real discomfort: sum over truly occupied slots of max(0, T_set - T) * dt."""
    gap = np.clip(np.asarray(setpoints) - np.asarray(temps), 0.0, None)
    return float(np.sum(gap * np.asarray(occupied, dtype=bool)) * dt_h)
