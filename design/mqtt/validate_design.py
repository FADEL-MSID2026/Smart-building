"""Validation executable de la specification MQTT sur un broker Mosquitto reel.

Lance un Mosquitto temporaire avec broker/mosquitto.conf et broker/acl (chemins reecrits),
puis verifie, chacune par un test independant :

  T1  grammaire des topics (EBNF -> expression reguliere) ;
  T2  schema JSON des messages (cas valides ET invalides) ;
  T3  ACL : un agent ne peut pas usurper le topic de prix d'un voisin ;
  T4  QoS 1 : un doublon (meme msg_id) est detecte et ignore ;
  T5  LWT : une deconnexion brutale fait publier "offline" par le broker ;
  T6  retained : un "offline" d'un ancien run est ignore, un "online" plus recent l'emporte ;
  T7  une commande n'est jamais retenue (un actionneur qui redemarre ne la rejoue pas).

Usage : python validate_design.py   (code de sortie 0 si tout passe)
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jsonschema
import paho.mqtt.client as mqtt

HERE = Path(__file__).resolve().parent
BROKER = HERE.parents[1] / "broker"   # configuration unique du broker, partagee avec le simulateur
PORT = 18830
PASSWORD = "dev-secret"
USERS = ["hvac-101", "hvac-102", "sensor-101-t", "act-101-chauffage", "energy-agent",
         "kb-service", "simulator", "coordinator", "observer"]

# ---------------------------------------------------------------------------
# T1 -- Grammaire des topics (voir mqtt_spec.md, section 2)
# ---------------------------------------------------------------------------
ID = r"[a-z0-9]+(?:-[a-z0-9]+)*"
SEG = r"[A-Za-z0-9]+"
CYCLE = r"(?:0|[1-9][0-9]*)"
TOPIC_RE = re.compile(
    "^(?:"
    rf"campus/{SEG}/{SEG}/capteur/(?:temperature|luminosite|presence|puissance)"
    rf"|campus/{SEG}/{SEG}/actionneur/(?:chauffage|eclairage|borne)/(?:cmd|etat)"
    rf"|campus/energie/(?:pv|batterie|reseau)/mesure/(?:puissance|soc)"
    rf"|sma/agent/{ID}/statut"
    rf"|sma/consensus/{CYCLE}/(?:lambda/{ID}|decision/{ID}|restart|stop)"
    rf"|sma/nash/{CYCLE}/(?:tour/{ID}|certificat)"
    rf"|sma/central/{CYCLE}/(?:demande/{ID}|allocation)"
    r"|sma/kb/(?:tarif|occupation|contrat)"
    rf"|sma/run/{ID}/controle"
    rf"|sma/metrics/{CYCLE}"
    ")$"
)


def t1_grammar() -> None:
    ok = ["campus/blocA/salle101/capteur/temperature",
          "campus/blocA/salle101/actionneur/chauffage/cmd",
          "campus/energie/batterie/mesure/soc",
          "sma/agent/hvac-101/statut", "sma/consensus/42/lambda/hvac-101",
          "sma/consensus/42/restart", "sma/nash/3/tour/ev-1", "sma/kb/tarif",
          "sma/run/run-2026-11-13a/controle"]
    ko = ["campus/blocA/salle101/capteur/Temperature",   # grandeur hors vocabulaire
          "sma/consensus/042/lambda/hvac-101",           # zero non significatif
          "sma/agent/HVAC_101/statut",                   # identifiant non conforme
          "sma/consensus/1/lambda/hvac-101/extra",       # niveau en trop
          "campus/blocA/salle101/actionneur/chauffage"]  # role manquant
    for t in ok:
        assert TOPIC_RE.match(t), f"rejete a tort : {t}"
    for t in ko:
        assert not TOPIC_RE.match(t), f"accepte a tort : {t}"
    print(f"T1 grammaire       OK  ({len(ok)} valides acceptes, {len(ko)} invalides rejetes)")


# ---------------------------------------------------------------------------
# T2 -- Schema JSON
# ---------------------------------------------------------------------------
SCHEMA = json.loads((HERE / "message.schema.json").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())


def now() -> datetime:
    return datetime.now(timezone.utc)


def msg(source: str, mtype: str, valeur, run_id: str = "run-A", **extra) -> dict:
    m = {"@context": "context.jsonld", "msg_id": str(uuid.uuid4()),
         "ts": now().isoformat(timespec="milliseconds"), "source": source,
         "run_id": run_id, "type": mtype, "valeur": valeur}
    m.update(extra)
    return m


def t2_schema() -> None:
    valid = [
        msg("sensor-101-t", "observation", 18.4, unite="unit:DEG_C"),
        msg("hvac-101", "command", 2.7, unite="unit:KiloW", cycle=8,
            valid_until=(now() + timedelta(hours=1)).isoformat()),
        msg("hvac-101", "status", {"etat": "online", "degre": 3}),
        msg("hvac-101", "consensus", {"pi": 4.31, "z": -0.02, "deg": 3}, cycle=8, iter=17),
    ]
    invalid = [
        msg("sensor-101-t", "observation", 18.4),                          # unite manquante
        msg("hvac-101", "command", -1.0, unite="unit:KiloW", cycle=8,
            valid_until=now().isoformat()),                                 # puissance negative
        msg("hvac-101", "consensus", {"pi": 4.3, "z": 0.1}, cycle=8, iter=1),  # deg manquant
        msg("hvac-101", "status", {"etat": "zombie"}),                     # etat hors enumeration
        {**msg("hvac-101", "observation", 1.0, unite="unit:KiloW"), "extra": 1},  # cle inconnue
    ]
    for m in valid:
        errs = list(VALIDATOR.iter_errors(m))
        assert not errs, f"rejete a tort : {m['type']} -> {errs[0].message}"
    for m in invalid:
        assert list(VALIDATOR.iter_errors(m)), f"accepte a tort : {m}"
    print(f"T2 schema JSON     OK  ({len(valid)} valides, {len(invalid)} invalides rejetes)")


# ---------------------------------------------------------------------------
# Elements de conception testes (seront deplaces dans le paquet a l'etape 5)
# ---------------------------------------------------------------------------
class Deduplicator:
    """Ignore les doublons QoS 1 et les messages d'un autre cycle ou d'un autre run."""

    def __init__(self, run_id: str):
        self.run_id, self.seen, self.dropped = run_id, set(), 0

    def is_new(self, m: dict, cycle: int | None = None) -> bool:
        if m.get("run_id") != self.run_id or (cycle is not None and m.get("cycle") != cycle):
            self.dropped += 1
            return False
        key = (m["source"], m.get("cycle"), m.get("iter"), m["msg_id"])
        if key in self.seen:
            self.dropped += 1
            return False
        self.seen.add(key)
        return True


class NeighborTable:
    """Statut des voisins : seul le message le plus recent du run courant compte."""

    def __init__(self, run_id: str):
        self.run_id, self.last = run_id, {}

    def on_status(self, m: dict) -> None:
        if m["run_id"] != self.run_id:
            return                                     # piege du guide : retained d'un ancien run
        prev = self.last.get(m["source"])
        if prev is None or m["ts"] > prev["ts"]:       # ISO 8601 UTC : ordre lexicographique = temporel
            self.last[m["source"]] = m

    def alive(self) -> set[str]:
        return {s for s, m in self.last.items() if m["valeur"]["etat"] != "offline"}


# ---------------------------------------------------------------------------
# Infrastructure de test
# ---------------------------------------------------------------------------
def start_broker(workdir: Path) -> subprocess.Popen:
    passwd = workdir / "passwd"
    passwd.touch(mode=0o600)
    passwd.chmod(0o600)
    for u in USERS:
        subprocess.run(["mosquitto_passwd", "-b", str(passwd), u, PASSWORD], check=True)
    passwd.chmod(0o600)
    acl = (BROKER / "acl").read_text() + "\nuser observer\ntopic read #\n"
    (workdir / "acl").write_text(acl)
    (workdir / "acl").chmod(0o600)
    conf = (BROKER / "mosquitto.conf").read_text()
    conf = conf.replace("listener 1883 127.0.0.1", f"listener {PORT} 127.0.0.1")
    conf = conf.replace("/mosquitto/config/passwd", str(passwd)).replace("/mosquitto/config/acl", str(workdir / "acl"))
    (workdir / "mosquitto.conf").write_text(conf)
    # Lance en root, Mosquitto bascule sur l'utilisateur "mosquitto" : il doit pouvoir lire
    # le dossier temporaire et posseder les fichiers sensibles (permissions 0600).
    import os, pwd, shutil
    workdir.chmod(0o755)
    try:
        ent = pwd.getpwnam("mosquitto")
        for f in ("passwd", "acl"):
            os.chown(workdir / f, ent.pw_uid, ent.pw_gid)
    except (KeyError, PermissionError):
        pass
    proc = subprocess.Popen(["mosquitto", "-c", str(workdir / "mosquitto.conf")],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            return proc
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Mosquitto n'a pas demarre")


def client(user: str, will: tuple[str, dict] | None = None, keepalive: int = 60) -> tuple[mqtt.Client, list]:
    inbox: list = []
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{user}-{uuid.uuid4().hex[:6]}")
    c.username_pw_set(user, PASSWORD)
    if will:
        c.will_set(will[0], json.dumps(will[1]), qos=1, retain=True)
    c.on_message = lambda _c, _u, m: inbox.append((m.topic, json.loads(m.payload), m.retain))
    c.connect("127.0.0.1", PORT, keepalive=keepalive)
    c.loop_start()
    return c, inbox


def wait(pred, timeout: float = 5.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.05)
    return False


def t3_acl() -> None:
    obs, inbox = client("observer")
    obs.subscribe("sma/consensus/#", qos=1)
    time.sleep(0.3)
    attacker, _ = client("hvac-101")
    attacker.publish("sma/consensus/5/lambda/hvac-102",
                     json.dumps(msg("hvac-102", "consensus", {"pi": 999.0, "z": 0.0, "deg": 2}, cycle=5, iter=0)), qos=1)
    attacker.publish("sma/consensus/5/lambda/hvac-101",
                     json.dumps(msg("hvac-101", "consensus", {"pi": 4.0, "z": 0.0, "deg": 2}, cycle=5, iter=0)), qos=1)
    wait(lambda: len(inbox) >= 1, 2.0)
    time.sleep(0.5)
    topics = [t for t, _, _ in inbox]
    assert "sma/consensus/5/lambda/hvac-101" in topics, "publication legitime perdue"
    assert "sma/consensus/5/lambda/hvac-102" not in topics, "usurpation acceptee par le broker"
    attacker.disconnect(); obs.disconnect()
    print("T3 ACL             OK  (usurpation du prix de hvac-102 bloquee, publication propre relayee)")


def t4_dedup() -> None:
    dedup = Deduplicator("run-A")
    rx, inbox = client("hvac-102")
    rx.subscribe("sma/consensus/7/lambda/hvac-101", qos=1)
    time.sleep(0.3)
    tx, _ = client("hvac-101")
    m = msg("hvac-101", "consensus", {"pi": 4.2, "z": 0.1, "deg": 2}, cycle=7, iter=3)
    for _ in range(3):                                         # retransmission simulee
        tx.publish("sma/consensus/7/lambda/hvac-101", json.dumps(m), qos=1)
    late = msg("hvac-101", "consensus", {"pi": 4.0, "z": 0.2, "deg": 2}, cycle=6, iter=99)
    tx.publish("sma/consensus/7/lambda/hvac-101", json.dumps(late), qos=1)  # message tardif d'un autre cycle
    wait(lambda: len(inbox) >= 4)
    accepted = [p for _, p, _ in inbox if dedup.is_new(p, cycle=7)]
    assert len(inbox) == 4 and len(accepted) == 1 and dedup.dropped == 3, (len(inbox), len(accepted))
    tx.disconnect(); rx.disconnect()
    print("T4 QoS 1 / dedup   OK  (4 recus : 2 doublons et 1 message d'un autre cycle ignores)")


def t5_lwt() -> None:
    obs, inbox = client("observer")
    obs.subscribe("sma/agent/+/statut", qos=1)
    time.sleep(0.3)
    will = msg("hvac-102", "status", {"etat": "offline"})
    victim, _ = client("hvac-102", will=("sma/agent/hvac-102/statut", will), keepalive=2)
    victim.publish("sma/agent/hvac-102/statut", json.dumps(msg("hvac-102", "status", {"etat": "online", "degre": 2})),
                   qos=1, retain=True)
    assert wait(lambda: any(p["valeur"]["etat"] == "online" for _, p, _ in inbox)), "online non recu"
    victim.loop_stop()                                        # (loop_stop peut bloquer ~1 s : hors chrono)
    t0 = time.time()
    victim.socket().close()                                   # panne brutale : pas de DISCONNECT
    got = wait(lambda: any(p["valeur"]["etat"] == "offline" for _, p, _ in inbox), timeout=8.0)
    dt = time.time() - t0
    assert got, "LWT non publie"
    assert dt <= 1.0, f"fermeture TCP detectee trop tard : {dt:.1f} s"
    print(f"T5a LWT (crash)    OK  (socket ferme : offline publie {dt:.1f} s apres, sans attendre le keepalive)")

    # Panne silencieuse (reseau coupe, processus fige) : le socket reste ouvert, plus aucun PINGREQ.
    inbox.clear()
    will2 = msg("hvac-101", "status", {"etat": "offline"})
    frozen, _ = client("hvac-101", will=("sma/agent/hvac-101/statut", will2), keepalive=2)
    time.sleep(0.5)
    frozen.loop_stop()                                        # plus de trafic, socket toujours ouvert
    t0 = time.time()
    got = wait(lambda: any(t.endswith("hvac-101/statut") and p["valeur"]["etat"] == "offline"
                           for t, p, _ in inbox), timeout=8.0)
    dt2 = time.time() - t0
    assert got, "LWT non publie apres panne silencieuse"
    # Mesure (mqtt_spec.md, section 5) : le broker detecte en 1,5 x keepalive APRES le dernier paquet,
    # plus la granularite de sa boucle de controle. On borne donc largement, et on rapporte la valeur.
    assert 0.5 * 2 <= dt2 <= 1.5 * 2 + 7.0, f"delai inattendu : {dt2:.1f} s"
    obs.disconnect()
    print(f"T5b LWT (silence)  OK  (offline publie {dt2:.1f} s apres le dernier trafic ; theorie 1,5 x keepalive = 3 s ; ecart = granularite du broker)")


def t6_retained_lifecycle() -> None:
    # Un ancien run a laisse un "offline" retenu pour hvac-101 (le guide decrit exactement ce piege).
    old, _ = client("hvac-101")
    old.publish("sma/agent/hvac-101/statut", json.dumps(msg("hvac-101", "status", {"etat": "offline"}, run_id="run-OLD")),
                qos=1, retain=True).wait_for_publish()
    old.disconnect()
    table = NeighborTable("run-A")
    obs, inbox = client("observer")
    obs.subscribe("sma/agent/+/statut", qos=1)
    assert wait(lambda: any(t.endswith("hvac-101/statut") for t, _, _ in inbox)), "retained non recu"
    for _, p, _ in inbox:
        table.on_status(p)
    assert "hvac-101" not in table.alive() and "hvac-101" not in table.last, "offline d'un ancien run pris en compte"
    # Run courant : online, puis offline, puis online plus recent -> vivant
    a, _ = client("hvac-101")
    seq = [{"etat": "online", "degre": 2}, {"etat": "offline"}, {"etat": "online", "degre": 2}]
    for v in seq:
        a.publish("sma/agent/hvac-101/statut", json.dumps(msg("hvac-101", "status", v)), qos=1, retain=True).wait_for_publish()
        time.sleep(0.02)
    wait(lambda: sum(1 for t, p, _ in inbox if p["run_id"] == "run-A") >= 3)
    for _, p, _ in inbox:
        table.on_status(p)
    assert "hvac-101" in table.alive(), "un online plus recent n'annule pas l'offline"
    # Un retardataire qui s'abonne recoit uniquement le dernier etat retenu
    late, linbox = client("observer")
    late.subscribe("sma/agent/hvac-101/statut", qos=1)
    wait(lambda: len(linbox) >= 1)
    time.sleep(0.3)
    assert len(linbox) == 1 and linbox[0][2] and linbox[0][1]["valeur"]["etat"] == "online"
    a.disconnect(); obs.disconnect(); late.disconnect()
    print("T6 retained        OK  (offline d'un ancien run ignore ; online recent l'emporte ; retardataire = dernier etat)")


def t7_command_not_retained() -> None:
    a, _ = client("hvac-101")
    cmd = msg("hvac-101", "command", 3.0, unite="unit:KiloW", cycle=9, valid_until=(now() + timedelta(hours=1)).isoformat())
    a.publish("campus/blocA/salle101/actionneur/chauffage/cmd", json.dumps(cmd), qos=1, retain=False).wait_for_publish()
    act, inbox = client("act-101-chauffage")                  # l'actionneur redemarre APRES la commande
    act.subscribe("campus/blocA/salle101/actionneur/chauffage/cmd", qos=1)
    time.sleep(1.0)
    assert not inbox, "commande rejouee a la reconnexion"
    a.disconnect(); act.disconnect()
    print("T7 cmd non retenue OK  (un actionneur qui redemarre ne rejoue pas une commande perimee)")


def main() -> int:
    t1_grammar()
    t2_schema()
    with tempfile.TemporaryDirectory() as d:
        broker = start_broker(Path(d))
        try:
            t3_acl(); t4_dedup(); t5_lwt(); t6_retained_lifecycle(); t7_command_not_retained()
        finally:
            broker.terminate(); broker.wait(timeout=5)
    print("Toutes les verifications passent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
