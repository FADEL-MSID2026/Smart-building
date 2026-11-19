"""Demo de soutenance : UN creneau de 15 min, de la base de connaissances au broker MQTT.

1. La base de connaissances explique l'etat d'une salle (regle SWRL qui s'est declenchee).
2. Les quatre mecanismes sont compares sur ce meme creneau (S1, S2, S3 en memoire, S4).
3. Le consensus S3 est rejoue sur le vrai broker Mosquitto (un thread et un client par agent).
4. Option --panne : un agent se tait en pleine negociation ; le moniteur l'exclut et relance.

Usage (broker lance par scripts/broker_dev.sh <mdp> <port>) :
    python scripts/demo_un_creneau.py --heure 09:45 --port 18883 --password <mdp>
    python scripts/demo_un_creneau.py --heure 09:45 --port 18883 --password <mdp> --panne hvac-b201
Sans --port, seules les etapes 1 et 2 sont jouees (pas besoin de broker).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kb.knowledge_base import KnowledgeBase                       # noqa: E402
from smas.consensus import make_graph, run_consensus, SUPPLIER     # noqa: E402
from smas.solvers import solve_nash_orders, solve_optimum, solve_selfish  # noqa: E402
from smas.simulation import simulate_day                           # noqa: E402


def titre(t: str) -> None:
    print(f"\n\033[1m=== {t} ===\033[0m")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jour", default="Mon")
    ap.add_argument("--heure", default="09:45", help="debut du creneau, HH:MM, par pas de 15 min")
    ap.add_argument("--salle", default=None, help="salle expliquee par la base (defaut : la premiere)")
    ap.add_argument("--topologie", default="mesh", choices=["ring", "mesh", "complete"])
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--password", default=None)
    ap.add_argument("--panne", default=None, help="identifiant d'agent qui se tait (ex. hvac-b201)")
    ap.add_argument("--iteration-panne", type=int, default=20)
    a = ap.parse_args()

    h, m = (int(x) for x in a.heure.split(":"))
    minute = 60 * h + m
    kb = KnowledgeBase()
    slot = kb.slot_of(minute) // kb.slot_minutes

    titre(f"1. Base de connaissances ({a.jour} {a.heure})")
    salle = a.salle or next((r for r in kb.rooms() if kb.explain(r, a.jour, minute)["state"] != "unoccupied"),
                            kb.rooms()[0])
    e = kb.explain(salle, a.jour, minute)
    print(f"salle {e['room']} : etat '{e['state']}' -> regle {e['rule']}")
    print(f"  parametres : poids w = {e['parameters']['weight']}, consigne = {e['parameters']['setpoint_c']} C")
    print(f"  tarif : periode {e['tariff']['period']} (regle {e['tariff']['rule']}), pointe = {e['tariff']['peak_slot']}")
    for ev in e["supporting_events"][:2]:
        print(f"  evenement de l'emploi du temps : {ev}")

    titre("2. Les quatre mecanismes sur ce creneau (etat thermique de la trajectoire S4)")
    r = simulate_day(kb, "S4", a.jour, record_problems=True)
    pb = r.problems[slot]
    p1, info1 = solve_selfish(pb)
    opt = solve_optimum(pb)
    nash = solve_nash_orders(pb, n_orders=20)
    worst = min(nash, key=lambda x: pb.welfare(x.p))
    best = max(nash, key=lambda x: pb.welfare(x.p))
    graph = make_graph(a.topologie, pb.n + 1)
    s3 = run_consensus(pb, graph, opt.price, p_star=opt.p)
    print(f"{pb.n} agents consommateurs + {SUPPLIER} ; plafond P_max = {pb.cost.p_max} kW ; tarif {pb.tariff} MAD/kWh")
    print(f"{'mecanisme':<34}{'puissance (kW)':>15}{'import (kW)':>13}{'bien-etre W':>14}")
    rows = [("S1 egoiste + disjoncteur", p1), ("S2 Nash, pire de 20 ordres", worst.p),
            ("S2 Nash, meilleur de 20 ordres", best.p),
            (f"S3 consensus ({a.topologie}, {s3.iterations} it.)", s3.p), ("S4 optimum centralise", opt.p)]
    for name, p in rows:
        print(f"{name:<34}{p.sum():>15.2f}{pb.grid_import(p):>13.2f}{pb.welfare(p):>14.2f}")
    print(f"S2 certifie : gain de deviation max = {max(x.max_gain for x in nash):.1e} ; "
          f"equilibres differents trouves : {len({tuple(np.round(x.p, 4)) for x in nash})}")
    print(f"prix de consensus = {s3.pi[-1]:.4f}, prix optimal = {opt.price:.4f} ; "
          f"convergence durable a l'iteration {s3.durable_at}")

    if a.port is None:
        print("\n(pas de --port : negociation sur le broker non jouee)")
        return
    from smas.comm.runtime import BrokerConfig, run_cycle_mqtt
    titre(f"3. La meme negociation sur le broker MQTT ({a.host}:{a.port})")
    fail = (a.panne, a.iteration_panne) if a.panne else None
    if fail:
        print(f"panne injectee : {a.panne} se tait a l'iteration {a.iteration_panne} (processus fige, socket ouvert)")
    t0 = time.time()
    out = run_cycle_mqtt(pb, graph, cycle=slot, broker=BrokerConfig(a.host, a.port, a.password), fail=fail)
    p_mqtt = np.array([out.p[i] for i in pb.ids if i in out.p])
    its = sorted(set(out.iterations.values()))
    print(f"{len(out.iterations)} agents, arret par le moniteur : {out.stopped_by_monitor}, "
          f"iterations {its[0]}..{its[-1]}, duree {time.time() - t0:.2f} s")
    print(f"prix final (energy-agent) = {out.pi[SUPPLIER]:.4f} ; doublons QoS 1 ignores : {out.duplicates_dropped}")
    if not fail:
        print(f"ecart max |p_MQTT - p_memoire| = {np.abs(p_mqtt - s3.p).max():.2e} kW : meme algorithme ; "
              f"le moniteur MQTT arrete a l'iteration {its[-1]}, le moteur memoire a {s3.iterations}")
        print(f"bien-etre MQTT = {pb.welfare(p_mqtt):.2f} (optimum {pb.welfare(opt.p):.2f})")
    for rs in out.restarts:
        print(f"\033[1mrelance\033[0m : agent(s) exclu(s) {rs['exclus']}, les survivants repartent "
              f"a l'iteration {rs['iter0']} avec leurs nouveaux degres (z_i := l_i, invariant restaure)")
    if fail:
        print(f"puissance des survivants = {p_mqtt.sum():.2f} kW ; la consommation figee de l'agent en panne "
              f"est comptee comme charge exogene")


if __name__ == "__main__":
    main()
