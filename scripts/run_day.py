"""Demonstration: simulate one day with a given strategy.

    python scripts/run_day.py --strategy S3 --engine mqtt --port 1883 --password <pwd>
    python scripts/run_day.py --strategy S4

With --engine mqtt, every S3 negotiation runs on the broker (one client per agent);
the broker must be running (docker compose up -d, see README).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kb.knowledge_base import KnowledgeBase  # noqa: E402
from smas.comm.runtime import BrokerConfig  # noqa: E402
from smas.simulation import S3Config, simulate_day  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", default="S3", choices=["S1", "S2", "S3", "S4"])
    ap.add_argument("--day", default="Mon")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--engine", default="memory", choices=["memory", "mqtt"])
    ap.add_argument("--topology", default="mesh", choices=["ring", "mesh", "complete"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--password", default=None)
    ap.add_argument("--out", type=Path, default=None, help="write a JSON summary")
    a = ap.parse_args()
    kb = KnowledgeBase()
    s3 = S3Config(topology=a.topology, engine=a.engine,
                  broker=BrokerConfig(a.host, a.port, a.password) if a.engine == "mqtt" else None)
    t0 = time.time()
    r = simulate_day(kb, a.strategy, a.day, a.seed, s3=s3)
    lim = kb.building_limits()
    summary = {
        "strategy": a.strategy, "engine": a.engine, "day": a.day, "seed": a.seed,
        "wall_time_s": round(time.time() - t0, 1),
        "welfare": round(float(r.welfare.sum()), 2),
        "peak_import_kw": round(r.peak_import(), 2),
        "slots_over_p_sub": int((r.grid_import > lim.p_sub_kw + 1e-9).sum()),
        "breaker_slots": int(r.breaker.sum()),
        "discomfort_degree_hours": round(r.discomfort_degree_hours(), 2),
        "ev_unserved_kwh": round(r.ev_unserved_kwh, 3),
        "battery_soc_start_end": [round(float(r.battery_soc[0]), 3), round(float(r.battery_soc[-1]), 3)],
        "rule_trace": r.trace,
    }
    if a.strategy == "S3":
        it = r.s3_iterations
        summary["s3_iterations_median"] = float(np.median(it))
        summary["s3_slots_stopped_by_monitor" if a.engine == "mqtt" else "s3_slots_durable"] = int(r.s3_durable.sum())
    if a.strategy == "S2":
        summary["nash_max_deviation_gain"] = float(np.nanmax(r.nash_max_gain))
    text = json.dumps(summary, indent=2, ensure_ascii=False)
    print(text)
    if a.out:
        a.out.write_text(text + "\n")


if __name__ == "__main__":
    main()
