"""Formatted numbers for the article (paper/numbers.tex), generated from saved results only.

Sources: results/summary.json, results/posthoc.json, results/mqtt_measurements.json,
kb/data/campus.json. No number of the paper is typed by hand.

    python experiments/paper_numbers.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = json.loads((ROOT / "results/summary.json").read_text())
P = json.loads((ROOT / "results/posthoc.json").read_text())
M = json.loads((ROOT / "results/mqtt_measurements.json").read_text())
D = json.loads((ROOT / "kb/data/campus.json").read_text())

out: dict[str, str] = {}


def put(name: str, value, fmt: str = "{}") -> None:
    assert name.isalpha(), name
    out[name] = fmt.format(value)


def pct(x: float, nd: int = 0) -> str:
    return f"{100 * x:.{nd}f}"


# ---------------------------------------------------------------- building (facts of the KB)
b = D["building"]
put("NRooms", len(D["rooms"]))
put("NHvac", sum(1 for a in D["agents"] if a["type"] == "HVACAgent"))
put("NLight", sum(1 for a in D["agents"] if a["type"] == "LightingAgent"))
put("NNodes", sum(1 for a in D["agents"] if a["type"] in ("HVACAgent", "LightingAgent", "EVChargerAgent")) + 1)
put("PMax", b["p_max_kw"], "{:g}")
put("PSub", b["p_sub_kw"], "{:g}")
put("Kappa", b["kappa"], "{:g}")
put("GammaCost", b["gamma"], "{:g}")
put("PvPeak", b["pv_peak_kw"], "{:g}")
put("BatCap", b["battery_capacity_kwh"], "{:g}")
put("BatPow", b["battery_power_kw"], "{:g}")
tp = {t["kind"] if "kind" in t else t["id"]: t["base_price"] for t in D["tariff_periods"]}
prices = sorted({t["base_price"] for t in D["tariff_periods"]})
put("TariffOff", prices[0], "{:.2f}")
put("TariffStd", prices[1], "{:.2f}")
put("TariffPeak", prices[2], "{:.2f}")
put("EvPmax", D["ev_chargers"][0]["p_max_kw"], "{:g}")
put("NEvSessions", len(D["ev_sessions"]))
put("NDays", len({e["day"] for e in D["events"]}))

# ---------------------------------------------------------------- E1 (Q1)
e1 = S["E1"]
put("NSlots", e1["n_slots"])
put("NPeak", e1["n_peak"])
put("NPeakPoa", e1["n_peak"] - e1["n_peak_poa_undefined"])
put("NPoaUndef", e1["n_peak_poa_undefined"])
put("PoaMed", e1["poa_median_peak"], "{:.2f}")
put("PoaMax", e1["poa_max_peak"], "{:.0f}")
put("NlossMed", e1["norm_loss_median_peak"], "{:.2f}")
put("NlossMin", e1["norm_loss_min_peak"], "{:.3f}")
put("NlossMax", e1["norm_loss_max_peak"], "{:.0f}")
put("ShareWorseSOne", pct(e1["share_peak_s2_worse_than_s1"]))
put("MaxDevGain", f"{e1['max_dev_gain']:.1e}".replace("e-", "\\times 10^{-") + "}")
put("BoundViol", e1["bound_violations"])
put("SlotsMultiGne", e1["slots_multiple_gne"])
cb = P["A_E1"]["cap_binding"]
put("NCapBinding", cb["n"])
put("NlossWorstCap", cb["norm_loss_worst_median"], "{:.2f}")
put("NlossBestCap", cb["norm_loss_best_median"], "{:.2f}")
put("ShareMultiGneCap", pct(cb["share_multiple_gne"]))
put("ShareWorstBelowSOneCap", pct(cb["share_s2worst_below_s1"]))
put("ShareBestBelowSOneCap", pct(cb["share_s2best_below_s1"]))

# ---------------------------------------------------------------- E2 (Q2, scaling)
words = {12: "Twelve", 24: "TwentyFour", 48: "FortyEight"}
for n, w in words.items():
    for kind in ("ring", "mesh", "complete"):
        put(f"It{kind.capitalize()}{w}", S["E2"][f"N{n}_{kind}"]["median_censored"], "{:.0f}")
put("CappedRingFortyEight", S["E2"]["N48_ring"]["capped"])

# ---------------------------------------------------------------- E3 (Q2, losses)
for kind in ("ring", "mesh", "complete"):
    k = S["E3"][kind]
    K = kind.capitalize()
    put(f"Durable{K}", pct(k["durable_share_lossless"]))
    put(f"DurableStale{K}", pct(k["durable_share_stale10"]))
    put(f"Drop{K}", k["drop_points"], "{:.0f}")
    put(f"StaleExcess{K}", k["stale_excess_abs_median"], "{:.2f}")
    put(f"WaitOverhead{K}", k["wait_round_overhead"], "{:.1f}")
    e = k["wait_price_error_median"]
    put(f"WaitPriceErr{K}", pct(e, 2) if e >= 1e-4 else "{<}\\,0.01")

# ---------------------------------------------------------------- E4/E5 (Q3, Q4)
e4 = S["E4"]
for v, w in (("none", "None"), ("occupation_only", "Occ"), ("tariff_only", "Tar"), ("full", "Full")):
    put(f"Energy{w}", e4[v]["energy_import_kwh_mean"], "{:.0f}")
    put(f"Dh{w}", e4[v]["discomfort_dh_mean"], "{:.1f}")
    put(f"DhSd{w}", e4[v]["discomfort_dh_sd"], "{:.1f}")
    put(f"Peak{w}", e4[v]["peak_import_kw_mean"], "{:.0f}")
put("EnergyReduction", pct(1 - e4["full"]["energy_import_kwh_mean"] / e4["none"]["energy_import_kwh_mean"]))
put("DhFactor", e4["full"]["discomfort_dh_mean"] / e4["none"]["discomfort_dh_mean"], "{:.1f}")
b4 = P["B_E4"]
put("DhFirstFull", b4["full"]["dh_first_hour_mean"], "{:.1f}")
put("DhFirstNone", b4["none"]["dh_first_hour_mean"], "{:.1f}")
put("DhRestFull", b4["full"]["dh_rest_mean"], "{:.1f}")
put("DhRestNone", b4["none"]["dh_rest_mean"], "{:.1f}")
put("ShareFirstHourFull", pct(b4["full"]["dh_first_hour_mean"] / e4["full"]["discomfort_dh_mean"]))
put("JainMed", S["E5"]["jain_median"], "{:.3f}")
put("JainMin", S["E5"]["jain_min"], "{:.2f}")
put("JainN", S["E5"]["n"])

# ---------------------------------------------------------------- MQTT layer
put("LwtTwoMin", M["lwt_keepalive_2"]["min_s"], "{:.1f}")
put("LwtTwoMax", M["lwt_keepalive_2"]["max_s"], "{:.1f}")
put("LwtTenMin", M["lwt_keepalive_10"]["min_s"], "{:.1f}")
put("LwtTenMax", M["lwt_keepalive_10"]["max_s"], "{:.1f}")
put("IterLatency", M["iteration_latency_ms"], "{:.0f}")
put("CycleOverhead", M["cycle_overhead_s"], "{:.2f}")
dd = M["demo_day"]
put("DemoMinutes", dd["wall_time_s"] / 60, "{:.0f}")
put("DemoWelfareDiff", pct(dd["welfare_rel_diff"], 3))
put("DemoItMqtt", dd["iterations_median_mqtt"], "{:.0f}")
put("DemoItMem", dd["iterations_median_memory"], "{:.0f}")
put("DemoConverged", dd["slots_converged_mqtt"])
put("CycleSeconds", dd["iterations_median_mqtt"] * M["iteration_latency_ms"] / 1000, "{:.1f}")

lines = ["% Generated by experiments/paper_numbers.py from saved results -- do not edit by hand"]
lines += [f"\\newcommand{{\\{k}}}{{{v}}}" for k, v in out.items()]
(ROOT / "paper").mkdir(exist_ok=True)
(ROOT / "paper/numbers.tex").write_text("\n".join(lines) + "\n")
print(len(out), "macros")
