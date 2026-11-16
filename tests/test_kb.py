"""Tests for the knowledge base.

The core check is *differential*: every Pellet inference cached in
materialized.json is compared, for every room and every 15-minute slot,
against an oracle computed directly from campus.json in plain Python. If a
SWRL rule is wrong (off-by-one on a boundary, wrong join variable, missing
day condition) the two disagree.

Run from the repository root:  python -m pytest -q
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kb.build_ontology import DEFAULT_DATA, build
from kb.knowledge_base import (FixedParameterProvider, KnowledgeBase, StaleCacheError)
from kb.materialize import DEFAULT_CACHE, DEFAULT_OWL, is_stale

DATA = json.loads(Path(DEFAULT_DATA).read_text(encoding="utf-8"))
STEP = DATA["slot_minutes"]
SLOTS = [(d, m) for d in DATA["days"] for m in range(0, 1440, STEP)]
# Pre-conditioning horizons computed BY HAND from the RC formula (kb/README.md, section 3),
# independently of the code under test.
HORIZON_SLOTS = {"A101": 4, "A102": 4, "A103": 4, "A104": 3, "B201": 4, "B202": 4, "B203": 4, "B204": 6}


@pytest.fixture(scope="module")
def kb() -> KnowledgeBase:
    return KnowledgeBase()


# ---------------------------------------------------------------- oracle ---
def oracle_state(room: str, day: str, m: int) -> str:
    def active(e, minute):
        return e["room"] == room and e["day"] == day and e["start"] <= minute < e["end"]
    events = DATA["events"]
    if any(active(e, m) and e["kind"] == "Exam" for e in events):
        return "critical"
    if any(active(e, m) for e in events):
        return "occupied"
    # R2: one of the next h_r slots is occupied (same day, no wrap past midnight)
    for k in range(1, HORIZON_SLOTS[room] + 1):
        nxt = m + k * STEP
        if nxt < 1440 and any(active(e, nxt) for e in events):
            return "preconditioning"
    return "unoccupied"


def oracle_tariff(m: int) -> str:
    (tp,) = [t for t in DATA["tariff_periods"] if t["start"] <= m < t["end"]]
    return tp["id"]


def oracle_ev(day: str, m: int):
    hits = [s for s in DATA["ev_sessions"] if s["day"] == day and s["arrival"] <= m < s["departure"]]
    return hits[0]["id"] if hits else None


# ----------------------------------------------------------- reproducibility ---
def test_cache_is_up_to_date():
    assert not is_stale(), "run: python -m kb.build_ontology && python -m kb.materialize"


def test_build_is_deterministic(tmp_path):
    a, b = tmp_path / "a.owl", tmp_path / "b.owl"
    build(DEFAULT_DATA, a)
    build(DEFAULT_DATA, b)
    assert a.read_bytes() == b.read_bytes()
    assert a.read_bytes() == Path(DEFAULT_OWL).read_bytes(), "committed OWL differs from campus.json"


def test_stale_cache_is_refused(tmp_path):
    owl = tmp_path / "kb.owl"
    shutil.copy(DEFAULT_OWL, owl)
    cache = tmp_path / "materialized.json"
    shutil.copy(DEFAULT_CACHE, cache)
    owl.write_bytes(owl.read_bytes() + b"\n<!-- edited -->\n")
    with pytest.raises(StaleCacheError):
        KnowledgeBase(owl, cache)


# ------------------------------------------------- differential rule checks ---
@pytest.mark.parametrize("room", [r["id"] for r in DATA["rooms"]])
def test_occupancy_rules_match_oracle(kb, room):
    mismatches = [(d, m, kb.occupancy_state(room, d, m), oracle_state(room, d, m))
                  for d, m in SLOTS if kb.occupancy_state(room, d, m) != oracle_state(room, d, m)]
    assert not mismatches, mismatches[:5]


def test_tariff_rule_matches_oracle(kb):
    for d, m in SLOTS:
        assert kb.tariff(d, m).period_id == oracle_tariff(m), (d, m)


def test_peak_slots(kb):
    inferred = set(kb._inferred["PeakSlot"])
    expected = {f"{d}@{m}" for d, m in SLOTS
                if any(t["kind"] == "PeakPeriod" and t["start"] <= m < t["end"]
                       for t in DATA["tariff_periods"])}
    assert inferred == expected


def test_ev_rule_matches_oracle(kb):
    for d, m in SLOTS:
        got = kb.ev_demand("ev-charger-1", d, m)
        assert (got.session_id if got else None) == oracle_ev(d, m), (d, m)


# -------------------------------------------------------- facade behaviour ---
def test_comfort_values_come_from_profiles(kb):
    exam = kb.comfort("B202", "Mon", 660)
    assert (exam.state, exam.weight, exam.setpoint_c) == ("critical", 20.0, 21.0)
    pre = kb.comfort("B202", "Mon", 630)
    assert (pre.state, pre.weight, pre.lux_target) == ("preconditioning", 4.0, 0.0)
    empty = kb.comfort("B202", "Mon", 120)
    assert (empty.state, empty.weight, empty.setpoint_c) == ("unoccupied", 0.5, 16.0)


def test_preconditioning_horizons(kb):
    for room, h in HORIZON_SLOTS.items():
        assert kb.preconditioning_minutes(room) == h * STEP


def test_minute_is_floored_to_slot(kb):
    assert kb.comfort("A101", "Mon", 510) == kb.comfort("A101", "Mon", 524)


def test_invalid_queries(kb):
    with pytest.raises(KeyError):
        kb.comfort("Z999", "Mon", 600)
    with pytest.raises(KeyError):
        kb.comfort("A101", "Sun", 600)
    with pytest.raises(ValueError):
        kb.comfort("A101", "Mon", 1440)


def test_static_facts(kb):
    assert kb.building_limits().p_max_kw == DATA["building"]["p_max_kw"]
    assert len(kb.agents()) == len(DATA["agents"])
    assert kb.agents()["hvac-B204"].actuator_topic == "campus/blocB/B204/actionneur/chauffage"
    assert kb.room_physics("A104").hvac_p_max_kw == 5.0
    assert kb.tariff("Mon", 1100).price == pytest.approx(1.70)
    lim = kb.building_limits()
    assert (lim.p_sub_kw, lim.kappa, lim.gamma) == (DATA["building"]["p_sub_kw"], DATA["building"]["kappa"],
                                                   DATA["building"]["gamma"])
    assert lim.p_sub_kw < lim.p_max_kw


def test_explain_cites_supporting_event(kb):
    ex = kb.explain("B204", "Mon", 615)
    assert ex["rule"] == "R6_critical_occupancy"
    assert [e["id"] for e in ex["supporting_events"]] == ["evt-mon-B204-1"]


def test_sparql_passthrough(kb):
    rows = kb.sparql("SELECT ?r WHERE { ?r sb:blocId \"blocB\" . }")
    assert len(rows) == 4


def test_fixed_provider_only_changes_comfort(kb):
    fixed = FixedParameterProvider(kb)
    for d, m in SLOTS[::7]:
        assert fixed.tariff(d, m) == kb.tariff(d, m)
        assert fixed.ev_demand("ev-charger-1", d, m) == kb.ev_demand("ev-charger-1", d, m)
        assert fixed.comfort("A101", d, m).weight == 10.0


def test_mean_policy_preserves_daily_weight_budget(kb):
    mean = FixedParameterProvider(kb, policy="mean", day="Mon")
    for room in kb.rooms():
        kb_total = sum(kb.comfort(room, "Mon", m).weight for m in range(0, 1440, STEP))
        assert mean.comfort(room, "Mon", 0).weight * (1440 // STEP) == pytest.approx(kb_total)


# ---------------------------------------------------------------- adaptations of 2026-11-13
from kb.knowledge_base import AblatedProvider  # noqa: E402


def test_battery_rules_follow_tariff_and_soc(kb):
    lim = kb.building_limits()
    assert kb.battery_rule("Mon", 19 * 60, 0.8).rule == "R7_battery_discharge_peak"
    assert kb.battery_rule("Mon", 19 * 60, lim.soc_min).rule == "R9_battery_idle"
    assert kb.battery_rule("Mon", 2 * 60, 0.5).power_kw < 0              # night charge
    assert kb.battery_rule("Mon", 2 * 60, lim.soc_max).rule == "R9_battery_idle"
    assert kb.battery_rule("Mon", 23 * 60, lim.soc_initial).rule == "R9_battery_idle"  # back to SOC_0 only
    assert kb.battery_rule("Mon", 10 * 60, 0.5).rule == "R9_battery_idle"


@pytest.mark.parametrize("occ,tar,label", [(False, False, "none"), (True, False, "occupation_only"),
                                           (False, True, "tariff_only"), (True, True, "full")])
def test_ablation_removes_only_its_group(kb, occ, tar, label):
    ab = AblatedProvider(kb, occupation=occ, tariff=tar)
    assert ab.label == label
    for m in (2 * 60, 9 * 60, 19 * 60):
        assert (ab.comfort("A101", "Mon", m) == kb.comfort("A101", "Mon", m)) == occ or \
            kb.comfort("A101", "Mon", m).state == "occupied"
        assert (ab.tariff("Mon", m).period_kind == "Flat") == (not tar)
        assert ab.ev_demand("ev-charger-1", "Mon", m) == kb.ev_demand("ev-charger-1", "Mon", m)
    flat_battery = ab.battery_rule("Mon", 19 * 60, 0.8)
    assert (flat_battery.rule == "R9_battery_idle") == (not tar)


def test_flat_tariff_preserves_daily_mean_price(kb):
    ab = AblatedProvider(kb, tariff=False)
    prices = [kb.tariff("Mon", m).price for m in range(0, 1440, kb.slot_minutes)]
    assert ab.tariff("Mon", 0).price == pytest.approx(sum(prices) / len(prices))


def test_actuator_topics_follow_mqtt_grammar(kb):
    """Every actuator topic stored in the ontology, completed with its role, is accepted by
    the MQTT grammar of the design (single source of truth for equipment names)."""
    from smas.comm.messages import TOPIC_RE
    topics = {a.actuator_topic for a in kb.agents().values() if a.actuator_topic}
    assert {t.rsplit("/", 1)[1] for t in topics} == {"chauffage", "eclairage", "borne"}
    for t in topics:
        for role in ("cmd", "etat"):
            assert TOPIC_RE.fullmatch(f"{t}/{role}"), f"{t}/{role}"
