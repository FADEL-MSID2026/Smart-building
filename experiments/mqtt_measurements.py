"""Measurements of the MQTT layer quoted in the paper (saved, not typed by hand).

    python experiments/mqtt_measurements.py     -> results/mqtt_measurements.json

(a) LWT detection delay after a SILENT failure, for keepalive 2 s and 10 s (3 repetitions);
(b) S3 iteration latency on the broker (18 nodes, ring), as the slope between K = 20 and K = 220;
(c) summary of the full-day demonstration (results/demo/*.json).
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from smas.comm.runtime import BrokerConfig, run_cycle_mqtt  # noqa: E402
from smas.consensus import make_graph  # noqa: E402
from tests.test_core import random_problem  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_broker() -> tuple[subprocess.Popen, int]:
    d, port = Path(tempfile.mkdtemp()), free_port()
    (d / "m.conf").write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n"
                              "set_tcp_nodelay true\n")
    p = subprocess.Popen(["mosquitto", "-c", str(d / "m.conf")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    return p, port


def lwt_delay(port: int, keepalive: int) -> float:
    got = []
    obs = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"obs-{uuid.uuid4().hex[:6]}")
    obs.on_message = lambda c, u, m: got.append(time.time())
    obs.connect("127.0.0.1", port)
    obs.loop_start()
    obs.subscribe("sma/agent/victim/statut", qos=1)
    time.sleep(0.3)
    v = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"victim-{uuid.uuid4().hex[:6]}")
    v.will_set("sma/agent/victim/statut", "offline", qos=1, retain=False)
    v.connect("127.0.0.1", port, keepalive=keepalive)
    v.loop_start()
    time.sleep(0.5)
    v.loop_stop()                      # silent failure: socket open, no more packets
    t0 = time.time()
    while not got and time.time() - t0 < 4 * keepalive + 10:
        time.sleep(0.02)
    obs.loop_stop()
    obs.disconnect()
    return (got[0] - t0) if got else float("nan")


def main() -> None:
    broker, port = start_broker()
    out: dict = {}
    try:
        for ka in (2, 10):
            d = [lwt_delay(port, ka) for _ in range(3)]
            out[f"lwt_keepalive_{ka}"] = {"delays_s": d, "min_s": min(d), "max_s": max(d), "theory_s": 1.5 * ka}
        pb = random_problem(2, n=17)
        g = make_graph("ring", 18)
        t = {}
        for k in (20, 220):
            t0 = time.time()
            run_cycle_mqtt(pb, g, broker=BrokerConfig(port=port), k_max=k, monitor=False)
            t[k] = time.time() - t0
        out["iteration_latency_ms"] = (t[220] - t[20]) / 200 * 1000
        out["cycle_overhead_s"] = t[20] - 20 * (t[220] - t[20]) / 200
    finally:
        broker.terminate()
    demo = {k: json.loads((ROOT / f"results/demo/s3_{k}_mon.json").read_text()) for k in ("mqtt", "memory")}
    out["demo_day"] = {
        "wall_time_s": demo["mqtt"]["wall_time_s"],
        "welfare_mqtt": demo["mqtt"]["welfare"], "welfare_memory": demo["memory"]["welfare"],
        "welfare_rel_diff": abs(demo["mqtt"]["welfare"] - demo["memory"]["welfare"]) / demo["memory"]["welfare"],
        "iterations_median_mqtt": demo["mqtt"]["s3_iterations_median"],
        "iterations_median_memory": demo["memory"]["s3_iterations_median"],
        "slots_converged_mqtt": demo["mqtt"]["s3_slots_stopped_by_monitor"],
        "slots_converged_memory": demo["memory"]["s3_slots_durable"]}
    (ROOT / "results/mqtt_measurements.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
