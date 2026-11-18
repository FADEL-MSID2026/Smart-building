"""Figures of the article, from results/*.csv|json only (never from hand-typed numbers).

Static figures for an IEEE two-column paper: one column = 3.5 in. Palette = validated
categorical slots 1-3 (blue, orange, aqua; dataviz validator: CVD/normal-vision PASS,
contrast WARN -> every series is ALSO identified by marker / hatch and a direct label,
so the figures survive grayscale printing).

    python experiments/figures.py      -> figures/fig_*.pdf and .png
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RES, FIG = ROOT / "results", ROOT / "figures"
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e4e4e2"
COL_W = 3.5

plt.rcParams.update({
    "font.family": "serif", "font.size": 8, "axes.titlesize": 8, "axes.labelsize": 8,
    "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
    "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED,
    "text.color": INK, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True,
    "lines.linewidth": 1.4, "savefig.dpi": 300, "savefig.bbox": "tight", "pdf.fonttype": 42,
})
TOPO = {"ring": (BLUE, "o", "Ring"), "mesh": (ORANGE, "s", "Mesh"), "complete": (AQUA, "^", "Complete")}


def save(fig, name: str) -> None:
    FIG.mkdir(exist_ok=True)
    fig.savefig(FIG / f"{name}.pdf", metadata={"CreationDate": None})  # reproducible bytes
    fig.savefig(FIG / f"{name}.png")
    plt.close(fig)


def fig_h1() -> None:
    """Normalised loss of the worst and best equilibrium on every peak slot (log scale)."""
    rows = [r for r in csv.DictReader(open(RES / "e1_slots.csv")) if r["peak"] == "1"]
    w1 = np.array([float(r["W1"]) for r in rows])
    w4 = np.array([float(r["W4"]) for r in rows])
    worst = (w4 - np.array([float(r["W2_worst"]) for r in rows])) / (w4 - w1)
    best = (w4 - np.array([float(r["W2_best"]) for r in rows])) / (w4 - w1)
    order = np.argsort(worst)
    x = np.arange(len(rows))
    fig, ax = plt.subplots(figsize=(COL_W, 2.2))
    floor = 1e-3
    for i, j in enumerate(order):                                   # one stalk per slot: best -> worst
        ax.plot([i, i], [max(best[j], floor), max(worst[j], floor)], color=GRID, lw=1.0, zorder=1)
    ax.scatter(x, np.maximum(worst[order], floor), s=16, color=ORANGE, marker="v", zorder=3,
               edgecolor="white", linewidth=0.6, label="Worst equilibrium (20 play orders)")
    ax.scatter(x, np.maximum(best[order], floor), s=16, color=BLUE, marker="o", zorder=3,
               edgecolor="white", linewidth=0.6, label="Best equilibrium")
    clipped = np.flatnonzero(np.minimum(best[order], worst[order]) <= floor)
    if clipped.size:
        ax.scatter(clipped, np.full(clipped.size, floor), s=22, facecolor="white", edgecolor=BLUE, zorder=4)
        ax.annotate("open marker: loss <= 1e-3\n(S2 best = S4)", (clipped[-1], floor), xytext=(10, 4),
                    textcoords="offset points", fontsize=6, color=MUTED, va="bottom")
    ax.axhline(1.0, color=MUTED, lw=0.8, ls="--")
    ax.text(len(rows) - 0.5, 1.15, "S2 = S1 (selfish + breaker)", ha="right", va="bottom", color=MUTED, fontsize=6.5)
    ax.axhline(0.10, color=MUTED, lw=0.6, ls=":")
    ax.text(len(rows) - 0.5, 0.115, "H1' threshold 0.10", ha="right", va="bottom", color=MUTED, fontsize=6.5)
    ax.set_yscale("log")
    ax.set_xlabel("Peak slots (sorted by worst-equilibrium loss)")
    ax.set_ylabel("Normalised loss\n[W(S4)-W(S2)] / [W(S4)-W(S1)]")
    ax.set_xticks([])
    ax.legend(loc="upper left", frameon=False)
    save(fig, "fig_h1_equilibrium_selection")


def fig_h2a() -> None:
    s = json.load(open(RES / "summary.json"))["E2"]
    ns = [12, 24, 48]
    fig, ax = plt.subplots(figsize=(COL_W, 2.2))
    for kind, (col, mk, lab) in TOPO.items():
        y = [s[f"N{n}_{kind}"]["median_censored"] for n in ns]
        capped = [s[f"N{n}_{kind}"]["capped"] for n in ns]
        ax.plot(ns, y, color=col, marker=mk, ms=5, mec="white", mew=0.6)
        ax.annotate(lab, (ns[-1], y[-1]), xytext=(6, 0), textcoords="offset points", va="center", color=INK, fontsize=7)
        for n, yy, c in zip(ns, y, capped):
            if c:
                ax.annotate(f"{c}/192 slots capped\nat K = 3000 (censored)", (n, yy), xytext=(8, -12),
                            textcoords="offset points", ha="left", va="top", fontsize=6, color=MUTED)
    ax.set_xscale("log", base=2)
    ax.set_yscale("log")
    ax.set_xticks(ns, [str(n) for n in ns])
    ax.set_xlim(10, 110)
    ax.set_xlabel("Number of nodes N (consumers + EnergyAgent)")
    ax.set_ylabel("Median iterations to\ndurable convergence")
    save(fig, "fig_h2a_topology_scaling")


def fig_h2b() -> None:
    s = json.load(open(RES / "summary.json"))["E3"]
    conds = [("durable_share_lossless", "No loss", BLUE, None),
             ("durable_share_stale10", "10 % loss, stale values", ORANGE, "////"),
             ("wait_durable_share", "10 % loss, wait (QoS 1)", AQUA, "...")]
    kinds = list(TOPO)
    fig, ax = plt.subplots(figsize=(COL_W, 2.1))
    width = 0.26
    for c, (key, lab, col, hatch) in enumerate(conds):
        vals = [100 * s[k][key] for k in kinds]
        xs = np.arange(len(kinds)) + (c - 1) * (width + 0.02)
        ax.bar(xs, vals, width, color=col, hatch=hatch, edgecolor="white", linewidth=0.8, label=lab)
        for x, v in zip(xs, vals):
            ax.text(x, v + 1.5, f"{v:.0f}", ha="center", va="bottom", fontsize=6.5, color=INK)
    ax.set_xticks(np.arange(len(kinds)), [TOPO[k][2] for k in kinds])
    ax.set_ylim(0, 118)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_ylabel("Slots converging durably (%)")
    ax.legend(loc="upper center", ncol=3, frameon=False, bbox_to_anchor=(0.5, 1.13), fontsize=6.3,
              handlelength=1.4, columnspacing=0.8)
    ax.grid(axis="x", visible=False)
    save(fig, "fig_h2b_message_loss")


def fig_h3() -> None:
    s = json.load(open(RES / "summary.json"))["E4"]
    ph = json.load(open(RES / "posthoc.json"))["B_E4"]
    variants = ["none", "occupation_only", "tariff_only", "full"]
    labels = ["No\nknowledge", "Occupancy\nonly", "Tariff\nonly", "Full\nKB"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(COL_W * 2, 2.1), gridspec_kw={"wspace": 0.32})
    # (a) energy imported (same peak 15 kW everywhere: the cap binds at 07:00 in every variant)
    e = [s[v]["energy_import_kwh_mean"] for v in variants]
    a1.bar(range(4), e, 0.6, color=BLUE, edgecolor="white")
    for i, v in enumerate(e):
        a1.text(i, v + 4, f"{v:.0f}", ha="center", fontsize=6.5)
    a1.set_xticks(range(4), labels)
    a1.set_ylabel("Grid energy imported\n(kWh/day, mean of 2 days)")
    a1.set_title("(a) Energy", loc="left")
    a1.grid(axis="x", visible=False)
    # (b) real discomfort, split first hour of true occupancy vs rest (exploratory split for none/full)
    dh = [s[v]["discomfort_dh_mean"] for v in variants]
    sd = [s[v]["discomfort_dh_sd"] for v in variants]
    a2.bar(range(4), dh, 0.6, color=ORANGE, edgecolor="white", yerr=sd, error_kw={"elinewidth": 0.8,
                                                                                   "ecolor": MUTED, "capsize": 2})
    for i, v in enumerate(dh):
        a2.text(i + 0.33, v + 0.5, f"{v:.1f}", ha="left", fontsize=6.5)
    for i, v in ((0, "none"), (3, "full")):
        first = ph[v]["dh_first_hour_mean"]
        a2.bar(i, first, 0.6, color="none", edgecolor=INK, hatch="////", linewidth=0)
    from matplotlib.patches import Patch
    a2.legend(handles=[Patch(facecolor=ORANGE, edgecolor="white", label="whole day"),
                       Patch(facecolor="white", edgecolor=INK, hatch="////",
                             label="of which: first hour of true\noccupancy (exploratory split)")],
              loc="upper center", frameon=False, fontsize=6.3, ncol=2, bbox_to_anchor=(0.5, 1.0))
    a2.set_ylim(0, 47)
    a2.set_xticks(range(4), labels)
    a2.set_ylabel("Real discomfort\n(degree-hours/day, mean ± sd)")
    a2.set_title("(b) Comfort (10 occupancy seeds × 2 days)", loc="left")
    a2.grid(axis="x", visible=False)
    save(fig, "fig_h3_knowledge_ablation")


if __name__ == "__main__":
    fig_h1(); fig_h2a(); fig_h2b(); fig_h3()
    print(sorted(p.name for p in FIG.glob("*.png")))
