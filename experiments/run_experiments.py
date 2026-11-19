"""Experiments E1-E5 (plan and hypotheses fixed BEFORE any comparison: first commits of this repository).

    python experiments/run_experiments.py            # all, ~15-25 min on 2 cores
    python experiments/run_experiments.py --only E1

Outputs (results/):
    e1_slots.csv  e2_scaling.csv  e3_losses.csv  e4_days.csv  e4_seeds.csv  e5_jain.csv
    summary.json  (every number quoted in the paper, with its hypothesis verdict)
    macros.tex    (generated LaTeX macros: no number is typed by hand in the article)
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kb.knowledge_base import AblatedProvider, KnowledgeBase  # noqa: E402
from smas.consensus import make_graph  # noqa: E402
from smas.consensus_fast import run_consensus_fast  # noqa: E402
from smas.cost import CostModel  # noqa: E402
from smas.metrics import jain, normalised_loss, price_of_anarchy  # noqa: E402
from smas.occupancy import OccupancyNoise, true_occupancy  # noqa: E402
from smas.problem import SlotProblem  # noqa: E402
from smas.simulation import S3Config, simulate_day  # noqa: E402
from smas.solvers import solve_nash_orders, solve_optimum, solve_selfish  # noqa: E402

RES = ROOT / "results"
SEEDS = list(range(10))
K_MAX = 3000
TOPOLOGIES = ("ring", "mesh", "complete")
_KB: KnowledgeBase | None = None


def kb() -> KnowledgeBase:
    global _KB
    if _KB is None:
        _KB = KnowledgeBase()
    return _KB


def write_csv(name: str, rows: list[dict]) -> None:
    RES.mkdir(exist_ok=True)
    with open(RES / name, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def building_problems() -> list[tuple[str, int, SlotProblem]]:
    """Identical instances for every comparison: the S4 trajectory of both days."""
    out = []
    for day in kb().days:
        r = simulate_day(kb(), "S4", day, seed=0, record_problems=True)
        out += [(day, k, pb) for k, pb in enumerate(r.problems)]
    return out


# ============================================================================ E1 (H1, H1', H1-cert)
def _e1_slot(args):
    day, k, pb = args
    p1, info = solve_selfish(pb)
    opt = solve_optimum(pb)
    runs = solve_nash_orders(pb, n_orders=20, seed=k)
    w2 = [pb.welfare(r.p) for r in runs]
    w1, w4 = pb.welfare(p1), pb.welfare(opt.p)
    worst = min(w2)
    nl = normalised_loss(w4, worst, w1)
    return {"day": day, "slot": k, "minute": pb.meta["minute"],
            "peak": int(pb.grid_import(p1) > pb.cost.p_sub + 1e-9), "breaker_s1": int(info["breaker_tripped"]),
            "W1": w1, "W2_worst": worst, "W2_best": max(w2), "W4": w4,
            "poa": price_of_anarchy(w4, worst) if worst > 0 else "",   # undefined if W(S2) <= 0
            "norm_loss": "" if nl is None else nl,
            "max_dev_gain": max(r.max_gain for r in runs), "all_converged": int(all(r.converged for r in runs)),
            "import_S1": pb.grid_import(p1), "import_S2": pb.grid_import(runs[int(np.argmin(w2))].p),
            "import_S4": pb.grid_import(opt.p)}


def e1(probs, pool) -> dict:
    rows = pool.map(_e1_slot, probs)
    write_csv("e1_slots.csv", rows)
    peak = [r for r in rows if r["peak"]]
    nl = [r["norm_loss"] for r in peak if r["norm_loss"] != ""]
    poa_def = [r["poa"] for r in peak if r["poa"] != ""]
    poa_med = float(np.median(poa_def))
    nl_med = float(np.median(nl))
    gain = max(r["max_dev_gain"] for r in rows)
    bound_viol = sum(1 for r in rows if r["W4"] < r["W2_worst"] - 1e-6)
    multi = sum(1 for r in rows if r["W2_best"] - r["W2_worst"] > 1e-6)
    return {"n_slots": len(rows), "n_peak": len(peak), "poa_median_peak": poa_med,
            "n_peak_poa_undefined": len(peak) - len(poa_def),
            "n_slots_negative_welfare_S2": sum(1 for r in rows if r["W2_worst"] <= 0),
            "poa_max_peak": max(poa_def), "n_peak_norm_loss_defined": len(nl), "norm_loss_median_peak": nl_med,
            "norm_loss_min_peak": min(nl), "norm_loss_max_peak": max(nl),
            "share_peak_s2_worse_than_s1": float(np.mean([r["W2_worst"] < r["W1"] for r in peak])),
            "max_dev_gain": gain, "bound_violations": bound_viol, "slots_multiple_gne": multi,
            "H1": "supported" if poa_med >= 1.05 else "refuted",
            "H1prime": "supported" if nl_med >= 0.10 else "refuted",
            "H1cert": "ok" if gain <= 1e-6 and bound_viol == 0 else "VIOLATED"}


# ============================================================================ E2 (H2a)
def scaled_problem(pb: SlotProblem, n_nodes: int) -> SlotProblem:
    """Replicate the building's consumers to n_nodes - 1 and scale capacities to keep congestion."""
    nc = n_nodes - 1
    utils = [pb.utilities[i % pb.n] for i in range(nc)]
    f = nc / pb.n
    cm = pb.cost
    cost = CostModel(cm.p_max * f, cm.p_sub * f, cm.kappa / f, cm.gamma / f, cm.dt_h)
    return SlotProblem([f"a{i}" for i in range(nc)], utils, cost, pb.tariff, pb.local_supply * f,
                       meta=dict(pb.meta))


def _e2_task(args):
    n_nodes, kind, gseed, idx, pb = args
    sp = scaled_problem(pb, n_nodes)
    o = solve_optimum(sp)
    g = make_graph(kind, n_nodes, seed=gseed)
    r = run_consensus_fast(sp, g, o.price, o.p, k_max=K_MAX)
    return {"N": n_nodes, "topology": kind, "graph_seed": gseed, "slot": idx,
            "durable_at": "" if r.durable_at is None else r.durable_at,
            "first_entry": "" if r.first_entry is None else r.first_entry,
            "capped": int(r.durable_at is None), "active": int(o.p.sum() > 1e-6)}


def e2(probs, pool) -> dict:
    tasks = []
    for n_nodes in (12, 24, 48):
        for kind in TOPOLOGIES:
            for gseed in (SEEDS if kind == "mesh" else [0]):
                tasks += [(n_nodes, kind, gseed, i, pb) for i, (_, _, pb) in enumerate(probs)]
    rows = pool.map(_e2_task, tasks, chunksize=64)
    write_csv("e2_scaling.csv", rows)
    out, order_ok = {}, True
    for n_nodes in (12, 24, 48):
        med = {}
        for kind in TOPOLOGIES:
            rr = [r for r in rows if r["N"] == n_nodes and r["topology"] == kind]
            it = [K_MAX if r["capped"] else r["durable_at"] for r in rr]
            act = [K_MAX if r["capped"] else r["durable_at"] for r in rr if r["active"]]
            med[kind] = float(np.median(it))
            out[f"N{n_nodes}_{kind}"] = {"median_censored": med[kind], "median_active_slots": float(np.median(act)),
                                         "capped": int(sum(r["capped"] for r in rr)), "runs": len(rr),
                                         "share_active": float(np.mean([r["active"] for r in rr]))}
        out[f"N{n_nodes}_order_ok"] = med["complete"] < med["mesh"] < med["ring"]
        order_ok &= out[f"N{n_nodes}_order_ok"]
    out["H2a"] = "supported" if order_ok else "refuted"
    return out


# ============================================================================ E3 (H2b, H2c)
def _e3_task(args):
    kind, mode, loss, lseed, idx, pb = args
    o = solve_optimum(pb)
    g = make_graph(kind, pb.n + 1, seed=7)
    r = run_consensus_fast(pb, g, o.price, o.p, k_max=K_MAX, loss=loss, loss_mode=mode, seed=lseed)
    return {"topology": kind, "mode": mode, "loss": loss, "loss_seed": lseed, "slot": idx,
            "durable": int(r.durable_at is not None), "iterations": r.iterations, "rounds": r.rounds,
            "price_error": r.price_error, "alloc_error_rel": float(np.abs(r.p - o.p).sum() / max(o.p.sum(), 1.0)),
            "excess": r.excess}


def e3(probs, pool) -> dict:
    tasks = []
    for kind in TOPOLOGIES:
        tasks += [(kind, "stale", 0.0, 0, i, pb) for i, (_, _, pb) in enumerate(probs)]
        for lseed in SEEDS:
            for mode in ("stale", "wait"):
                tasks += [(kind, mode, 0.1, lseed, i, pb) for i, (_, _, pb) in enumerate(probs)]
    rows = pool.map(_e3_task, tasks, chunksize=64)
    write_csv("e3_losses.csv", rows)
    out, b_ok = {}, True
    for kind in TOPOLOGIES:
        base = [r for r in rows if r["topology"] == kind and r["loss"] == 0.0]
        st = [r for r in rows if r["topology"] == kind and r["loss"] == 0.1 and r["mode"] == "stale"]
        wt = [r for r in rows if r["topology"] == kind and r["loss"] == 0.1 and r["mode"] == "wait"]
        s0, s1 = np.mean([r["durable"] for r in base]), np.mean([r["durable"] for r in st])
        drop = 100 * (s0 - s1)
        b_ok &= drop >= 20
        out[kind] = {"durable_share_lossless": float(s0), "durable_share_stale10": float(s1), "drop_points": float(drop),
                     "stale_alloc_error_median": float(np.median([r["alloc_error_rel"] for r in st])),
                     "stale_excess_abs_median": float(np.median([abs(r["excess"]) for r in st])),
                     "wait_price_error_median": float(np.median([r["price_error"] for r in wt])),
                     "wait_alloc_error_median": float(np.median([r["alloc_error_rel"] for r in wt])),
                     "wait_durable_share": float(np.mean([r["durable"] for r in wt])),
                     "wait_round_overhead": float(np.sum([r["rounds"] for r in wt]) / np.sum([r["iterations"] for r in wt]))}
    out["H2b"] = "supported" if b_ok else "refuted"
    worst_wait = max(out[k]["wait_price_error_median"] for k in TOPOLOGIES)
    out["H2c"] = "supported" if worst_wait <= 0.01 else "refuted"
    return out


# ============================================================================ E4 (H3, H3-abl) and E5 (H4)
VARIANTS = {"none": (False, False), "occupation_only": (True, False), "tariff_only": (False, True), "full": (True, True)}


def _e4_task(args):
    variant, day = args
    occ, tar = VARIANTS[variant]
    prov = AblatedProvider(kb(), occupation=occ, tariff=tar)
    r = simulate_day(prov, "S3", day, seed=0, s3=S3Config(topology="mesh", engine="fast"),
                     record_problems=(variant == "full"))
    # Decisions do not depend on the occupancy seed (journal): the trajectory is simulated once and the
    # TRUE-occupancy metrics are evaluated for every seed, with the simulator's own occupancy draw.
    base = kb()
    room_types = {rm: base.room_physics(rm).room_type for rm in r.rooms}
    per_seed = []
    for seed in SEEDS:
        occ_true = true_occupancy(base.events(day), room_types, day, base.slot_minutes,
                                  np.random.default_rng(seed), OccupancyNoise())
        r.true_occupancy = occ_true
        jains = []
        if variant == "full":
            hv = [i for i, a in enumerate(r.ids) if a.startswith("hvac-")]
            for k, pb in enumerate(r.problems):
                dem = np.array([pb.utilities[i].best_response(pb.tariff) for i in hv])
                occ_now = np.array([occ_true[r.rooms[j]][k] for j in range(len(hv))], dtype=bool)
                served = r.p[k, hv]
                mask = occ_now & (dem > 1e-6)
                if mask.sum() >= 2:
                    jains.append(jain(np.clip(served[mask] / dem[mask], 0, None)))
        per_seed.append({"variant": variant, "day": day, "seed": seed,
                         "discomfort_dh": r.discomfort_degree_hours(),
                         "jain_median": float(np.median(jains)) if jains else "", "jain_slots": len(jains)})
    day_row = {"variant": variant, "day": day, "peak_import_kw": r.peak_import(),
               "energy_import_kwh": float(r.grid_import.sum() * r.dt_h), "welfare": float(r.welfare.sum()),
               "slots_over_p_sub": int((r.grid_import > base.building_limits().p_sub_kw + 1e-9).sum()),
               "breaker_slots": int(r.breaker.sum()), "ev_unserved_kwh": r.ev_unserved_kwh,
               "soc_end": float(r.battery_soc[-1]), "s3_durable_share": float(r.s3_durable.mean())}
    return day_row, per_seed


def e4_e5(pool) -> tuple[dict, dict]:
    res = pool.map(_e4_task, [(v, d) for v in VARIANTS for d in kb().days])
    days = [a for a, _ in res]
    seeds = [s for _, b in res for s in b]
    write_csv("e4_days.csv", days)
    write_csv("e4_seeds.csv", [{k: v for k, v in s.items() if not k.startswith("jain")} for s in seeds])
    write_csv("e5_jain.csv", [s for s in seeds if s["variant"] == "full"])

    def mean_peak(v):
        return float(np.mean([d["peak_import_kw"] for d in days if d["variant"] == v]))

    def mean_dh(v):
        return float(np.mean([s["discomfort_dh"] for s in seeds if s["variant"] == v]))

    out = {v: {"peak_import_kw_mean": mean_peak(v), "discomfort_dh_mean": mean_dh(v),
               "discomfort_dh_sd": float(np.std([s["discomfort_dh"] for s in seeds if s["variant"] == v], ddof=1)),
               "energy_import_kwh_mean": float(np.mean([d["energy_import_kwh"] for d in days if d["variant"] == v])),
               "slots_over_p_sub": int(sum(d["slots_over_p_sub"] for d in days if d["variant"] == v))}
           for v in VARIANTS}
    peak_gain = 1 - out["full"]["peak_import_kw_mean"] / out["none"]["peak_import_kw_mean"]
    dh_gain = 1 - out["full"]["discomfort_dh_mean"] / out["none"]["discomfort_dh_mean"] \
        if out["none"]["discomfort_dh_mean"] > 0 else float("nan")
    out["peak_gain_full_vs_none"] = peak_gain
    out["discomfort_gain_full_vs_none"] = dh_gain
    out["H3"] = "supported" if peak_gain >= 0.10 and dh_gain >= 0.10 else "refuted"
    occ_gain = out["none"]["discomfort_dh_mean"] - out["occupation_only"]["discomfort_dh_mean"]
    tar_gain = out["none"]["discomfort_dh_mean"] - out["tariff_only"]["discomfort_dh_mean"]
    out["discomfort_reduction_occupation_only"] = occ_gain
    out["discomfort_reduction_tariff_only"] = tar_gain
    out["H3abl"] = "supported" if occ_gain >= tar_gain else "refuted"
    j = [s["jain_median"] for s in seeds if s["variant"] == "full" and s["jain_median"] != ""]
    h4 = {"jain_median": float(np.median(j)), "jain_min": float(np.min(j)), "jain_max": float(np.max(j)),
          "n": len(j), "H4": "supported" if np.median(j) >= 0.9 else "refuted"}
    return out, h4


# ============================================================================ main
def macros(summary: dict) -> str:
    digits = dict(zip("0123456789", ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"]))

    def name(path):  # LaTeX command names may contain letters only
        raw = "R" + "".join(w.capitalize() for w in path.replace("-", "_").replace(".", "_").split("_") if w)
        return "".join(digits.get(ch, ch) for ch in raw)

    lines = ["% Generated by experiments/run_experiments.py -- do not edit by hand"]

    def walk(prefix, obj):
        for k, v in obj.items():
            key = f"{prefix}_{k}" if prefix else k
            if isinstance(v, dict):
                walk(key, v)
            elif isinstance(v, bool):
                lines.append(f"\\newcommand{{\\{name(key)}}}{{{'yes' if v else 'no'}}}")
            elif isinstance(v, (int, float)):
                if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                    txt = "n/a"
                elif isinstance(v, int):
                    txt = str(v)
                elif abs(v) < 1e-3 and v != 0:
                    txt = f"{v:.1e}"
                else:
                    txt = f"{v:.3f}".rstrip("0").rstrip(".")
                lines.append(f"\\newcommand{{\\{name(key)}}}{{{txt}}}")
            else:
                lines.append(f"\\newcommand{{\\{name(key)}}}{{{v}}}")
    walk("", summary)
    return "\n".join(lines) + "\n"


def write_macros() -> None:
    (RES / "macros.tex").write_text(macros(json.loads((RES / "summary.json").read_text())))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=["E1", "E2", "E3", "E4"])
    a = ap.parse_args()
    RES.mkdir(exist_ok=True)
    path = RES / "summary.json"
    summary = json.loads(path.read_text()) if path.exists() else {}
    t0 = time.time()
    probs = building_problems()
    with Pool(2) as pool:
        if "E1" in a.only:
            summary["E1"] = e1(probs, pool); print("E1 done", round(time.time() - t0), "s", flush=True)
        if "E2" in a.only:
            summary["E2"] = e2(probs, pool); print("E2 done", round(time.time() - t0), "s", flush=True)
        if "E3" in a.only:
            summary["E3"] = e3(probs, pool); print("E3 done", round(time.time() - t0), "s", flush=True)
        if "E4" in a.only:
            summary["E4"], summary["E5"] = e4_e5(pool); print("E4/E5 done", round(time.time() - t0), "s", flush=True)
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    (RES / "macros.tex").write_text(macros(summary))
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk.startswith("H")} for k, v in summary.items()}, indent=1))


if __name__ == "__main__":
    main()
