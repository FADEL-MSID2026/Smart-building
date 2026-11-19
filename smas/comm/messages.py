"""Message envelope, topic scheme, deduplication and neighbour table (MQTT spec, sections 2-6).

These classes were first written and tested in the design validation script (design dossier)
(design stage); this is their production version, with the same tests.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import resources
from typing import Any

import jsonschema

# --------------------------------------------------------------------------- topics (EBNF -> regex)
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


class TopicScheme:
    @staticmethod
    def status(agent_id: str) -> str:
        return f"sma/agent/{agent_id}/statut"

    @staticmethod
    def consensus(cycle: int, agent_id: str) -> str:
        return f"sma/consensus/{cycle}/lambda/{agent_id}"

    @staticmethod
    def restart(cycle: int) -> str:
        return f"sma/consensus/{cycle}/restart"

    @staticmethod
    def stop(cycle: int) -> str:
        return f"sma/consensus/{cycle}/stop"

    @staticmethod
    def decision(cycle: int, agent_id: str) -> str:
        return f"sma/consensus/{cycle}/decision/{agent_id}"

    @staticmethod
    def validate(topic: str) -> bool:
        return TOPIC_RE.match(topic) is not None


# --------------------------------------------------------------------------- envelope
_SCHEMA = json.loads(resources.files("smas.comm").joinpath("message.schema.json").read_text())
_VALIDATOR = jsonschema.Draft202012Validator(_SCHEMA, format_checker=jsonschema.FormatChecker())


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def make_message(source: str, mtype: str, valeur: Any, run_id: str, **extra: Any) -> dict:
    m = {"@context": "context.jsonld", "msg_id": str(uuid.uuid4()), "ts": now_iso(),
         "source": source, "run_id": run_id, "type": mtype, "valeur": valeur}
    m.update(extra)
    return m


def validate_message(m: dict) -> list[str]:
    return [e.message for e in _VALIDATOR.iter_errors(m)]


def encode(m: dict, validate: bool = True) -> str:
    if validate:
        errs = validate_message(m)
        if errs:
            raise ValueError(f"invalid message: {errs[0]}")
    return json.dumps(m)          # repr of floats round-trips exactly (bit-identical decode)


# --------------------------------------------------------------------------- dedup & neighbours
class Deduplicator:
    """Drop QoS 1 duplicates and messages of another cycle or run."""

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


@dataclass
class NeighborStatus:
    ts: str
    etat: str
    degre: int | None
    voisins: tuple[str, ...]


class NeighborTable:
    """Only the most recent status of the CURRENT run counts (guide, section 14)."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.last: dict[str, NeighborStatus] = {}

    def on_status(self, m: dict) -> bool:
        if m.get("run_id") != self.run_id:
            return False
        prev = self.last.get(m["source"])
        if prev is not None and m["ts"] <= prev.ts:
            return False
        v = m["valeur"]
        self.last[m["source"]] = NeighborStatus(m["ts"], v["etat"], v.get("degre"), tuple(v.get("voisins", ())))
        return True

    def alive(self) -> set[str]:
        return {s for s, st in self.last.items() if st.etat != "offline"}
