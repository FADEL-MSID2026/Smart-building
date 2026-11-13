"""EXPLORATORY analyses, written AFTER seeing the results of E1 and E4 (not pre-registered).

A. E1: is the inefficiency of S2 due to bill sharing or to the shared hard cap?
   Split peak slots by whether the cap binds (S1 breaker tripped), and compare the
   best and the worst equilibrium found over the 20 play orders.
B. E4: when does the knowledge-based variant lose comfort? Split real discomfort
   between the first hour after the true occupancy starts and the rest.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kb.knowledge_base import AblatedProvider, KnowledgeBase  # noqa: E402
from smas.occupancy import OccupancyNoise, true_occupancy  # noqa: E402
from smas.simulation import S3Config, simulate_day  # noqa: E402

RES = ROOT / "results"


def part_a() -> dict:
    rows = list(csv.DictReader(open(RES / "e1_slots.csv")))
    peak = [r for r in rows if r["peak"] == "1"]
    out = {}
    for label, sel in (("cap_binding", [r for r in peak if r["breaker_s1"] == "1"]),
                       ("cap_not_binding", [r for r in peak if r["breaker_s1"] == "0"])):
        if not sel:
            continue
        f = lambda k: np.array([float(r[k]) for r in sel])
        w1, w2w, w2b, w4 = f("W1"), f("W2_worst"), f("W2_best"), f("W4")
        gap = np.maximum(w4 - w1, 1e-9)
        out[label] = {"n": len(sel),
                      "norm_loss_worst_median": float(np.median((w4 - w2w) / gap)),
                      "norm_loss_best_median": float(np.median((w4 - w2b) / gap)),
                      "share_s2worst_below_s1": float(np.mean(w2w < w1)),
                      "share_s2best_below_s1": float(np.mean(w2b < w1)),
                      "share_multiple_gne": float(np.mean(w2b - w2w > 1e-6))}
    return out


def part_b() -> dict:
    kb = KnowledgeBase()
    out = {}
    for variant, (occ, tar) in {"none": (False, False), "full": (True, True)}.items():
        first, rest = [], []
        for day in kb.days:
            r = simulate_day(AblatedProvider(kb, occ, tar), "S3", day, s3=S3Config(engine="fast"))
            types = {rm: kb.room_physics(rm).room_type for rm in r.rooms}
            for seed in range(10):
                occ_true = true_occupancy(kb.events(day), types, day, kb.slot_minutes,
                                          np.random.default_rng(seed), OccupancyNoise())
                f_dh = r_dh = 0.0
                for j, rm in enumerate(r.rooms):
                    o = np.asarray(occ_true[rm], dtype=bool)
                    gap = np.clip(r.setpoints_occupied[rm] - r.temperatures[1:, j], 0, None) * o * r.dt_h
                    start = np.flatnonzero(o & ~np.r_[False, o[:-1]])      # true occupancy starts
                    near = np.zeros_like(o)
                    for s in start:
                        near[s:s + 4] = True                               # first hour (4 x 15 min)
                    f_dh += float(gap[near].sum())
                    r_dh += float(gap[~near].sum())
                first.append(f_dh)
                rest.append(r_dh)
        out[variant] = {"dh_first_hour_mean": float(np.mean(first)), "dh_rest_mean": float(np.mean(rest))}
    return out


if __name__ == "__main__":
    res = {"_note": "EXPLORATORY, post hoc (written after the E1/E4 results)", "A_E1": part_a(), "B_E4": part_b()}
    (RES / "posthoc.json").write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=1))
