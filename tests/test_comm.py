"""Communication layer: unit tests, then integration tests on a REAL Mosquitto broker.

Integration tests start a private broker with the production configuration
(broker/mosquitto.conf: authentication + ACL) and are skipped if the
`mosquitto` executable is not installed.
"""
from __future__ import annotations

import os
import pwd
import shutil
import socket
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from kb.knowledge_base import KnowledgeBase
from smas.comm.messages import (Deduplicator, NeighborTable, TopicScheme, make_message, validate_message)
from smas.comm.runtime import BrokerConfig, run_cycle_mqtt
from smas.consensus import SUPPLIER, make_graph, run_consensus
from smas.simulation import simulate_day
from smas.solvers import solve_optimum

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "test-secret"


# ------------------------------------------------------------------ unit
def test_topics_follow_grammar():
    for t in (TopicScheme.status("hvac-a101"), TopicScheme.consensus(12, "ev-1"), TopicScheme.restart(3),
              TopicScheme.stop(3), TopicScheme.decision(0, SUPPLIER)):
        assert TopicScheme.validate(t), t
    assert not TopicScheme.validate("sma/consensus/012/lambda/hvac-a101")
    assert not TopicScheme.validate("sma/agent/HVAC_A101/statut")


def test_message_schema():
    ok = make_message("hvac-a101", "consensus", {"pi": 1.0, "z": 0.0, "deg": 2}, "run-x", cycle=1, iter=3)
    assert validate_message(ok) == []
    bad = make_message("hvac-a101", "consensus", {"pi": 1.0, "z": 0.0}, "run-x", cycle=1, iter=3)
    assert validate_message(bad)
    st = make_message("hvac-a101", "status", {"etat": "online", "degre": 2, "voisins": ["a", "b"]}, "run-x")
    assert validate_message(st) == []


def test_dedup_and_neighbor_table():
    d = Deduplicator("r1")
    m = make_message("a", "consensus", {"pi": 1.0, "z": 0.0, "deg": 1}, "r1", cycle=2, iter=1)
    assert d.is_new(m, cycle=2) and not d.is_new(m, cycle=2)
    assert not d.is_new({**m, "msg_id": "other", "cycle": 1}, cycle=2)
    t = NeighborTable("r1")
    old = make_message("a", "status", {"etat": "offline"}, "r0")
    on = make_message("a", "status", {"etat": "online", "degre": 1}, "r1")
    off = make_message("a", "status", {"etat": "offline"}, "r1")
    on2 = make_message("a", "status", {"etat": "online", "degre": 1}, "r1")
    for msg in (old, on, off, on2):
        t.on_status(msg)
    assert t.alive() == {"a"}


# ------------------------------------------------------------------ integration (real broker)
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase()


@pytest.fixture(scope="module")
def broker(tmp_path_factory, kb):
    if shutil.which("mosquitto") is None or shutil.which("mosquitto_passwd") is None:
        pytest.skip("mosquitto not installed")
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="smas-broker-"))   # pytest's tmp root is 0700: unreadable by
    d.chmod(0o755)                                      # the unprivileged "mosquitto" user
    port = _free_port()
    users = [a.agent_id.lower() for a in kb.agents().values() if a.agent_type != "EnergyAgent"]
    users += ["ev-1", SUPPLIER] + [f"n{i}" for i in range(40)]
    passwd = d / "passwd"
    passwd.touch(mode=0o600)
    for u in sorted(set(users)):
        subprocess.run(["mosquitto_passwd", "-b", str(passwd), u, PASSWORD], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    acl = d / "acl"
    acl.write_text((ROOT / "broker/acl").read_text())
    conf = (ROOT / "broker/mosquitto.conf").read_text()
    conf = (conf.replace("listener 1883 127.0.0.1", f"listener {port} 127.0.0.1")
            .replace("/mosquitto/config/passwd", str(passwd)).replace("/mosquitto/config/acl", str(acl)))
    (d / "mosquitto.conf").write_text(conf)
    for f in (passwd, acl):
        f.chmod(0o600)
        try:
            ent = pwd.getpwnam("mosquitto")
            os.chown(f, ent.pw_uid, ent.pw_gid)
        except (KeyError, PermissionError):
            pass
    proc = subprocess.Popen(["mosquitto", "-c", str(d / "mosquitto.conf")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if proc.poll() is not None:
            pytest.fail("mosquitto exited at start-up (check permissions of passwd/acl)")
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield BrokerConfig(port=port, password=PASSWORD)
    proc.terminate()
    proc.wait(timeout=5)


@pytest.fixture(scope="module")
def building_slot(kb):
    """A real slot of the building where the subscribed power is exceeded (S4 trajectory, Monday)."""
    day = simulate_day(kb, "S4", "Mon", seed=0, record_problems=True)
    k = int(np.argmax([pb.grid_import(solve_optimum(pb).p) for pb in day.problems[34:60]])) + 34
    return day.problems[k]


@pytest.mark.parametrize("kind", ["ring", "complete"])
def test_mqtt_runtime_is_bit_identical_to_in_memory(broker, building_slot, kind):
    pb = building_slot
    g = make_graph(kind, pb.n + 1)
    K = 120
    ref = run_consensus(pb, g, solve_optimum(pb).price, k_max=K, stop_when_durable=False)
    out = run_cycle_mqtt(pb, g, cycle=7, broker=broker, k_max=K, monitor=False)
    ids = pb.ids + [SUPPLIER]
    mqtt_pi = np.array([out.pi[i] for i in ids])
    assert set(out.iterations.values()) == {K}
    assert np.array_equal(mqtt_pi, ref.pi), f"max diff {np.abs(mqtt_pi - ref.pi).max()}"


def test_mqtt_runtime_stops_on_monitor_and_matches_optimum(broker, building_slot):
    pb = building_slot
    opt = solve_optimum(pb)
    out = run_cycle_mqtt(pb, make_graph("mesh", pb.n + 1), cycle=8, broker=broker, k_max=3000)
    assert out.stopped_by_monitor
    assert len(set(out.iterations.values())) == 1, "all nodes must stop at the same iteration"
    p = np.array([out.p[i] for i in pb.ids])
    assert np.abs(p - opt.p).sum() <= 0.01 * max(opt.p.sum(), 1.0)


@pytest.mark.parametrize("topology", ["complete", "mesh"])
def test_mqtt_runtime_survives_silent_failure(broker, building_slot, topology):
    """Exactly ONE restart, excluding only the victim. On the mesh, the victim's neighbours stay
    blocked while it is silent: before the fix they were excluded too at the next check."""
    pb = building_slot
    victim = pb.ids[0]
    cycle = 9 if topology == "complete" else 19
    out = run_cycle_mqtt(pb, make_graph(topology, pb.n + 1), cycle=cycle, broker=broker, k_max=3000,
                         fail=(victim, 20), tau_iter=0.2)
    assert [r["exclus"] for r in out.restarts] == [[victim]]
    assert victim not in out.pi
    assert out.stopped_by_monitor
    pis = np.array(list(out.pi.values()))
    assert pis.max() - pis.min() <= 1e-2 * max(pb.tariff, 1.0)
