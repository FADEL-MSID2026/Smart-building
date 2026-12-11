"""Run the Pellet reasoner once and cache the inferred facts as JSON.

Usage (from the repository root):
    python -m kb.materialize                 # needs Java (Pellet ships with Owlready2)
    python -m kb.materialize --check         # exit code 1 if the cache is stale

Why materialise?
----------------
The SWRL rules only depend on the schedule, the tariff periods and the slot
grid, not on the simulation state. Running Pellet (a JVM start-up plus
reasoning, about a few seconds) at each 15-minute step of each scenario and
seed would dominate the run time. We therefore run the reasoner once
("compile time"), store every inferred assertion in ``materialized.json``, and
let :class:`kb.knowledge_base.KnowledgeBase` answer queries in O(1) at run
time. The cache records the SHA-256 of the OWL file it was computed from; a
stale cache is detected and refused.

Only *inferred* facts that the asserted ABox did not already contain are
exported, together with the rule that produced them, so the article can report
how much knowledge the rules add.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from owlready2 import World, sync_reasoner_pellet

KB_DIR = Path(__file__).resolve().parent
DEFAULT_OWL = KB_DIR / "ontology" / "smart_building.owl"
DEFAULT_CACHE = KB_DIR / "ontology" / "materialized.json"

# inferred relation -> rule that derives it (documentation + traceability)
INFERRED_RELATIONS = {
    "occupiedDuring": "R1_occupancy",
    "preconditioningDuring": "R2_preconditioning",
    "criticalOccupancyDuring": "R6_critical_occupancy",
    "evPresentDuring": "R5_ev_presence",
    "inTariffPeriod": "R3_tariff_period",
}


def sha256_of(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _slot_key(slot) -> str:
    return f"{slot.slotDay}@{slot.slotStart}"


def materialize(owl_path: Path = DEFAULT_OWL, cache_path: Path = DEFAULT_CACHE) -> dict:
    owl_path = Path(owl_path)
    world = World()
    onto = world.get_ontology(owl_path.resolve().as_uri()).load()

    t0 = time.perf_counter()
    with onto:
        sync_reasoner_pellet(world, infer_property_values=True,
                             infer_data_property_values=False, debug=0)
    elapsed = time.perf_counter() - t0

    def by_subject(prop_name: str) -> dict[str, list[str]]:
        prop = onto[prop_name]
        out: dict[str, list[str]] = {}
        for subj, obj in prop.get_relations():
            out.setdefault(subj.identifier, []).append(_slot_key(obj))
        return {k: sorted(set(v), key=_sort_key) for k, v in sorted(out.items())}

    slot_tariff = {
        _slot_key(s): s.inTariffPeriod.identifier
        for s in onto.TimeSlot.instances() if s.inTariffPeriod is not None
    }
    peak_slots = sorted({_slot_key(s) for s in onto.PeakSlot.instances()}, key=_sort_key)

    result = {
        "owl_sha256": sha256_of(owl_path),
        "reasoner": "Pellet (via Owlready2)",
        "reasoning_seconds": round(elapsed, 2),
        "rules": INFERRED_RELATIONS | {"PeakSlot": "R4_peak_slot"},
        "occupiedDuring": by_subject("occupiedDuring"),
        "preconditioningDuring": by_subject("preconditioningDuring"),
        "criticalOccupancyDuring": by_subject("criticalOccupancyDuring"),
        "evPresentDuring": by_subject("evPresentDuring"),
        "inTariffPeriod": dict(sorted(slot_tariff.items(), key=lambda kv: _sort_key(kv[0]))),
        "PeakSlot": peak_slots,
    }
    counts = {k: sum(len(v) for v in result[k].values())
              for k in ["occupiedDuring", "preconditioningDuring",
                        "criticalOccupancyDuring", "evPresentDuring"]}
    counts["inTariffPeriod"] = len(slot_tariff)
    counts["PeakSlot"] = len(peak_slots)
    result["counts"] = counts
    Path(cache_path).write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return result


_DAY_ORDER = {d: i for i, d in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])}


def _sort_key(slot_key: str):
    day, minute = slot_key.split("@")
    return (_DAY_ORDER.get(day, 99), int(minute))


def is_stale(owl_path: Path = DEFAULT_OWL, cache_path: Path = DEFAULT_CACHE) -> bool:
    cache_path = Path(cache_path)
    if not cache_path.exists():
        return True
    cached = json.loads(cache_path.read_text(encoding="utf-8"))
    return cached.get("owl_sha256") != sha256_of(owl_path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--owl", type=Path, default=DEFAULT_OWL)
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--check", action="store_true", help="only check whether the cache is stale")
    args = ap.parse_args()
    if args.check:
        stale = is_stale(args.owl, args.cache)
        print("stale" if stale else "up to date")
        sys.exit(1 if stale else 0)
    res = materialize(args.owl, args.cache)
    print(f"Pellet finished in {res['reasoning_seconds']} s")
    for k, v in res["counts"].items():
        print(f"  {k:<26} {v:>5} inferred assertions")
    print(f"Cache written to {args.cache}")


if __name__ == "__main__":
    main()
