"""Build the smart-building OWL ontology (TBox + ABox + SWRL rules).

Usage (from the repository root):
    python -m kb.build_ontology                 # writes kb/ontology/smart_building.owl
    python -m kb.build_ontology --data other.json --out other.owl

Design
------
* TBox: domain classes aligned with SAREF core and SAREF4BLDG by *IRI reuse*
  (lightweight alignment: the SAREF IRIs are declared as superclasses, the
  SAREF ontologies themselves are not imported, so the file stays small and
  loads offline).
* ABox: rooms, devices, sensors/actuators (with their MQTT topics), agents,
  schedule, EV sessions, tariff periods, comfort profiles and 15-minute
  time slots, all generated from ``kb/data/campus.json``.
* Rules: SWRL rules embedded in the ontology. They are executed by the
  Pellet reasoner in :mod:`kb.materialize`, never at simulation time.

The script is deterministic: the same JSON always yields the same OWL file,
which matters because the materialisation cache is keyed on the file's hash.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from owlready2 import (
    AllDisjoint,
    DataProperty,
    FunctionalProperty,
    Imp,
    ObjectProperty,
    Thing,
    World,
)

BASE_IRI = "http://www.semanticweb.org/msid/smart-building-energy#"
SAREF_IRI = "https://saref.etsi.org/core/"
S4BLDG_IRI = "https://saref.etsi.org/saref4bldg/"

KB_DIR = Path(__file__).resolve().parent
DEFAULT_DATA = KB_DIR / "data" / "campus.json"
DEFAULT_OUT = KB_DIR / "ontology" / "smart_building.owl"

# Order matters only for readability of the generated file.
SWRL_RULES: dict[str, str] = {
    # R1 - a room is occupied during every slot that starts inside a scheduled event.
    "R1_occupancy": (
        "ScheduledEvent(?e), takesPlaceIn(?e, ?r), onDay(?e, ?d), startsAt(?e, ?a), endsAt(?e, ?b), "
        "TimeSlot(?s), slotDay(?s, ?d), slotStart(?s, ?m), "
        "greaterThanOrEqual(?m, ?a), lessThan(?m, ?b) "
        "-> occupiedDuring(?r, ?s)"
    ),
    # R2 - pre-conditioning during the h_r minutes before an occupied slot, where the
    # horizon h_r (preconditioningMinutes) is derived a priori from the room physics
    # (time to heat from the set-back to the occupied set-point at full power,
    # design outdoor temperature). Revision of 2026-11-12: replaces a fixed 30 min.
    "R2_preconditioning": (
        "occupiedDuring(?r, ?s2), slotDay(?s2, ?d), slotStart(?s2, ?m2), preconditioningMinutes(?r, ?h), "
        "TimeSlot(?s1), slotDay(?s1, ?d), slotStart(?s1, ?m1), lessThan(?m1, ?m2), "
        "subtract(?x, ?m2, ?h), greaterThanOrEqual(?m1, ?x) "
        "-> preconditioningDuring(?r, ?s1)"
    ),
    # R3 - each slot belongs to the tariff period that contains its start time.
    "R3_tariff_period": (
        "TariffPeriod(?p), periodStart(?p, ?a), periodEnd(?p, ?b), "
        "TimeSlot(?s), slotStart(?s, ?m), greaterThanOrEqual(?m, ?a), lessThan(?m, ?b) "
        "-> inTariffPeriod(?s, ?p)"
    ),
    # R4 - a slot inside a peak period is a PeakSlot (classification).
    "R4_peak_slot": "inTariffPeriod(?s, ?p), PeakPeriod(?p) -> PeakSlot(?s)",
    # R5 - an EV is plugged into a charger during its session slots.
    "R5_ev_presence": (
        "EVSession(?v), usesCharger(?v, ?c), onDay(?v, ?d), startsAt(?v, ?a), endsAt(?v, ?b), "
        "TimeSlot(?s), slotDay(?s, ?d), slotStart(?s, ?m), "
        "greaterThanOrEqual(?m, ?a), lessThan(?m, ?b) "
        "-> evPresentDuring(?c, ?s)"
    ),
    # R6 - an exam makes the occupancy critical (higher comfort weight).
    "R6_critical_occupancy": (
        "Exam(?e), takesPlaceIn(?e, ?r), onDay(?e, ?d), startsAt(?e, ?a), endsAt(?e, ?b), "
        "TimeSlot(?s), slotDay(?s, ?d), slotStart(?s, ?m), "
        "greaterThanOrEqual(?m, ?a), lessThan(?m, ?b) "
        "-> criticalOccupancyDuring(?r, ?s)"
    ),
}

SENSOR_TYPES = {  # MQTT sub-topic -> SAREF property class name
    "temperature": "Temperature",
    "luminosite": "Light",
    "presence": "Occupancy",
    "puissance": "Power",
}
ACTUATOR_TYPES = {"hvac": "HVACUnit", "eclairage": "LightingFixture"}


def preconditioning_minutes(room: dict, profile, t_out_design: float, slot_min: int) -> int:
    """A-priori pre-heating horizon of a room, rounded up to whole slots.

    First-order RC model at full HVAC power p_max:
        T(t) = T_inf - (T_inf - T0) exp(-t / (R C)),  T_inf = T_out + eta R p_max
    Time to go from the set-back T0 to the occupied set-point T1:
        t = R C ln((T_inf - T0) / (T_inf - T1)).
    This is a LOWER bound (full power, no internal gains); it depends only on
    knowledge-base facts, not on any simulation result.
    """
    r_, c_ = room["r_c_per_kw"], room["c_kwh_per_c"]
    t_inf = t_out_design + room["hvac_eta"] * r_ * room["hvac_p_max_kw"]
    t0, t1 = profile.setpointUnoccupied, profile.setpointOccupied
    if t_inf <= t1:
        raise ValueError(f"room {room['id']}: HVAC cannot reach {t1} C at design conditions")
    hours = r_ * c_ * math.log((t_inf - t0) / (t_inf - t1))
    return max(1, math.ceil(hours * 60 / slot_min)) * slot_min


def slot_id(day: str, minute: int) -> str:
    return f"slot_{day}_{minute // 60:02d}{minute % 60:02d}"


def build(data_path: Path = DEFAULT_DATA, out_path: Path = DEFAULT_OUT) -> Path:
    data = json.loads(Path(data_path).read_text(encoding="utf-8"))
    world = World()
    onto = world.get_ontology(BASE_IRI)
    saref = onto.get_namespace(SAREF_IRI)
    s4bldg = onto.get_namespace(S4BLDG_IRI)

    with onto:
        # ------------------------------------------------------------------
        # TBox - SAREF / SAREF4BLDG anchor classes (IRI reuse, not imported)
        # ------------------------------------------------------------------
        class Device(Thing):
            namespace = saref

        class Sensor(Device):
            namespace = saref

        class Actuator(Device):
            namespace = saref

        class Property(Thing):
            namespace = saref

        for name in ("Temperature", "Light", "Occupancy", "Power"):
            type(name, (Property,), {"namespace": saref})

        class BuildingSpace(Thing):
            namespace = s4bldg

        class Building(Thing):
            namespace = s4bldg

        # ------------------------------------------------------------------
        # TBox - domain classes
        # ------------------------------------------------------------------
        class Room(BuildingSpace): pass
        class Classroom(Room): pass
        class Office(Room): pass
        class Laboratory(Room): pass
        class Amphitheatre(Room): pass
        AllDisjoint([Classroom, Office, Laboratory, Amphitheatre])

        class LoadDevice(Actuator): pass
        class HVACUnit(LoadDevice): pass
        class LightingFixture(LoadDevice): pass
        class EVCharger(LoadDevice): pass
        class EnergySource(Device): pass
        class PVArray(EnergySource): pass
        class Battery(EnergySource): pass

        class SoftwareAgent(Thing): pass
        class UtilityAgent(SoftwareAgent): pass
        class HVACAgent(UtilityAgent): pass
        class LightingAgent(UtilityAgent): pass
        class EVChargerAgent(UtilityAgent): pass
        class EnergyAgent(UtilityAgent): pass
        AllDisjoint([HVACAgent, LightingAgent, EVChargerAgent, EnergyAgent])

        class ScheduledEvent(Thing): pass
        class Lecture(ScheduledEvent): pass
        class Exam(ScheduledEvent): pass
        class LabSession(ScheduledEvent): pass
        class OfficeWork(ScheduledEvent): pass
        AllDisjoint([Lecture, Exam, LabSession, OfficeWork])

        class EVSession(Thing): pass
        class ComfortProfile(Thing): pass
        class TimeSlot(Thing): pass
        class PeakSlot(TimeSlot): pass  # inferred by R4

        class TariffPeriod(Thing): pass
        class OffPeakPeriod(TariffPeriod): pass
        class StandardPeriod(TariffPeriod): pass
        class PeakPeriod(TariffPeriod): pass
        AllDisjoint([OffPeakPeriod, StandardPeriod, PeakPeriod])

        # ------------------------------------------------------------------
        # Object properties
        # ------------------------------------------------------------------
        class locatedIn(ObjectProperty, FunctionalProperty):
            domain = [Device]; range = [BuildingSpace]
        class partOfBuilding(ObjectProperty, FunctionalProperty):
            domain = [Room]; range = [Building]
        class measuresProperty(ObjectProperty):
            namespace = saref; domain = [Sensor]; range = [Property]
        class hasComfortProfile(ObjectProperty, FunctionalProperty):
            domain = [Room]; range = [ComfortProfile]
        class controls(ObjectProperty, FunctionalProperty):
            domain = [SoftwareAgent]; range = [Device]
        class managesRoom(ObjectProperty, FunctionalProperty):
            domain = [SoftwareAgent]; range = [Room]
        class takesPlaceIn(ObjectProperty, FunctionalProperty):
            domain = [ScheduledEvent]; range = [Room]
        class usesCharger(ObjectProperty, FunctionalProperty):
            domain = [EVSession]; range = [EVCharger]
        class nextSlot(ObjectProperty, FunctionalProperty):
            domain = [TimeSlot]; range = [TimeSlot]
        # inferred properties (populated by the SWRL rules)
        class occupiedDuring(ObjectProperty):
            domain = [Room]; range = [TimeSlot]
        class preconditioningDuring(ObjectProperty):
            domain = [Room]; range = [TimeSlot]
        class criticalOccupancyDuring(ObjectProperty):
            domain = [Room]; range = [TimeSlot]
        class evPresentDuring(ObjectProperty):
            domain = [EVCharger]; range = [TimeSlot]
        class inTariffPeriod(ObjectProperty, FunctionalProperty):
            domain = [TimeSlot]; range = [TariffPeriod]

        # ------------------------------------------------------------------
        # Data properties (all functional)
        # ------------------------------------------------------------------
        def dprop(name: str, rng: type, domain=None):
            cls = type(name, (DataProperty, FunctionalProperty), {})
            cls.range = [rng]
            if domain is not None:
                cls.domain = domain
            return cls

        dprop("identifier", str)
        dprop("label", str)
        dprop("mqttTopic", str)
        dprop("onDay", str)            # events and EV sessions
        dprop("startsAt", int)         # minutes since midnight
        dprop("endsAt", int)
        dprop("expectedAttendance", int, [ScheduledEvent])
        dprop("slotDay", str, [TimeSlot])
        dprop("slotStart", int, [TimeSlot])
        dprop("periodStart", int, [TariffPeriod])
        dprop("periodEnd", int, [TariffPeriod])
        dprop("basePrice", float, [TariffPeriod])
        dprop("hasPriority", int, [SoftwareAgent])
        dprop("blocId", str, [Room])
        dprop("areaM2", float, [Room])
        dprop("thermalResistance", float, [Room])   # degC / kW
        dprop("thermalCapacitance", float, [Room])  # kWh / degC
        dprop("hvacEfficiency", float, [HVACUnit])
        dprop("ratedPowerKw", float, [Device])
        dprop("energyNeededKwh", float, [EVSession])
        dprop("setpointOccupied", float, [ComfortProfile])
        dprop("setpointUnoccupied", float, [ComfortProfile])
        dprop("weightOccupied", float, [ComfortProfile])
        dprop("weightPreconditioning", float, [ComfortProfile])
        dprop("weightUnoccupied", float, [ComfortProfile])
        dprop("examWeightFactor", float, [ComfortProfile])
        dprop("luxTargetOccupied", float, [ComfortProfile])
        dprop("powerCapKw", float, [Building])
        dprop("subscribedPowerKw", float, [Building])
        dprop("overrunPenalty", float, [Building])        # kappa, MAD/kW^2h
        dprop("gridCurvature", float, [Building])         # gamma, MAD/kW^2h
        dprop("socMin", float, [Battery])
        dprop("socMax", float, [Battery])
        dprop("socInitial", float, [Battery])
        dprop("designOutdoorTemperature", float, [Building])
        dprop("preconditioningMinutes", int, [Room])
        dprop("batteryCapacityKwh", float, [Battery])

    # ----------------------------------------------------------------------
    # ABox
    # ----------------------------------------------------------------------
    C = {c.name: c for c in onto.classes()}
    C.update({c.name: c for c in [Device, Sensor, Actuator, BuildingSpace, Building]})
    prop_cls = {n: saref[n] for n in SENSOR_TYPES.values()}

    with onto:
        b = data["building"]
        building = Building(b["id"].replace("-", "_"), namespace=onto)
        building.identifier = b["id"]
        building.powerCapKw = float(b["p_max_kw"])
        building.subscribedPowerKw = float(b["p_sub_kw"])
        building.overrunPenalty = float(b["kappa"])
        building.gridCurvature = float(b["gamma"])
        building.designOutdoorTemperature = float(b["design_t_out_c"])

        pv = PVArray("pv_array_1", namespace=onto, identifier="pv-array-1",
                     ratedPowerKw=float(b["pv_peak_kw"]))
        bat = Battery("battery_1", namespace=onto, identifier="battery-1",
                      ratedPowerKw=float(b["battery_power_kw"]),
                      batteryCapacityKwh=float(b["battery_capacity_kwh"]),
                      socMin=float(b["battery_soc_min"]), socMax=float(b["battery_soc_max"]),
                      socInitial=float(b["battery_soc_initial"]))

        properties = {}
        for prop_name, cls in prop_cls.items():
            properties[prop_name] = cls(f"property_{prop_name.lower()}", namespace=onto)

        profiles = {}
        for p in data["comfort_profiles"]:
            ind = ComfortProfile(p["id"].replace("-", "_"), namespace=onto)
            ind.identifier = p["id"]
            ind.setpointOccupied = float(p["setpoint_occupied_c"])
            ind.setpointUnoccupied = float(p["setpoint_unoccupied_c"])
            ind.weightOccupied = float(p["weight_occupied"])
            ind.weightPreconditioning = float(p["weight_preconditioning"])
            ind.weightUnoccupied = float(p["weight_unoccupied"])
            ind.examWeightFactor = float(p["exam_weight_factor"])
            ind.luxTargetOccupied = float(p["lux_target_occupied"])
            profiles[p["applies_to"]] = ind

        rooms, devices = {}, {}
        for r in data["rooms"]:
            room = C[r["type"]](f"room_{r['id']}", namespace=onto)
            room.identifier = r["id"]
            room.blocId = r["bloc"]
            room.areaM2 = float(r["area_m2"])
            room.thermalResistance = float(r["r_c_per_kw"])
            room.thermalCapacitance = float(r["c_kwh_per_c"])
            room.partOfBuilding = building
            room.hasComfortProfile = profiles[r["type"]]
            room.preconditioningMinutes = preconditioning_minutes(
                r, profiles[r["type"]], float(b["design_t_out_c"]), int(data["slot_minutes"]))
            rooms[r["id"]] = room
            base = f"campus/{r['bloc']}/{r['id']}"

            for sub, prop_name in SENSOR_TYPES.items():
                s = Sensor(f"sensor_{r['id']}_{sub}", namespace=onto)
                s.identifier = f"sensor-{r['id']}-{sub}"
                s.locatedIn = room
                s.measuresProperty = [properties[prop_name]]
                s.mqttTopic = f"{base}/capteur/{sub}"

            hvac = HVACUnit(f"hvac_unit_{r['id']}", namespace=onto)
            hvac.identifier = f"hvac-unit-{r['id']}"
            hvac.locatedIn = room
            hvac.ratedPowerKw = float(r["hvac_p_max_kw"])
            hvac.hvacEfficiency = float(r["hvac_eta"])
            hvac.mqttTopic = f"{base}/actionneur/chauffage"
            devices[hvac.identifier] = hvac

            light = LightingFixture(f"light_{r['id']}_fixture", namespace=onto)
            light.identifier = f"light-{r['id']}-fixture"
            light.locatedIn = room
            light.ratedPowerKw = float(r["lighting_p_max_kw"])
            light.mqttTopic = f"{base}/actionneur/eclairage"
            devices[light.identifier] = light

        devices["pv-array-1"] = pv
        for ch in data["ev_chargers"]:
            evc = EVCharger(ch["id"].replace("-", "_"), namespace=onto)
            evc.identifier = ch["id"]
            evc.ratedPowerKw = float(ch["p_max_kw"])
            # MQTT segments are alphanumeric (grammar `salle`), so "ev-charger-1" -> "evcharger1".
            evc.mqttTopic = f"campus/{ch['bloc']}/{_segment(ch['id'])}/actionneur/borne"
            devices[ch["id"]] = evc

        for a in data["agents"]:
            ag = C[a["type"]](a["id"].replace("-", "_"), namespace=onto)
            ag.identifier = a["id"]
            ag.hasPriority = int(a["priority"])
            dev = devices[a["controls"]]
            ag.controls = dev
            if dev.locatedIn is not None:
                ag.managesRoom = dev.locatedIn

        for e in data["events"]:
            ev = C[e["kind"]](e["id"].replace("-", "_"), namespace=onto)
            ev.identifier = e["id"]
            ev.label = e["label"]
            ev.takesPlaceIn = rooms[e["room"]]
            ev.onDay = e["day"]
            ev.startsAt = int(e["start"])
            ev.endsAt = int(e["end"])
            ev.expectedAttendance = int(e["attendance"])

        for s in data["ev_sessions"]:
            ses = EVSession(s["id"].replace("-", "_"), namespace=onto)
            ses.identifier = s["id"]
            ses.usesCharger = devices[s["charger"]]
            ses.onDay = s["day"]
            ses.startsAt = int(s["arrival"])
            ses.endsAt = int(s["departure"])
            ses.energyNeededKwh = float(s["energy_needed_kwh"])

        for t in data["tariff_periods"]:
            tp = C[t["kind"]](t["id"].replace("-", "_"), namespace=onto)
            tp.identifier = t["id"]
            tp.periodStart = int(t["start"])
            tp.periodEnd = int(t["end"])
            tp.basePrice = float(t["base_price"])

        step = int(data["slot_minutes"])
        for day in data["days"]:
            previous = None
            for minute in range(0, 1440, step):
                ts = TimeSlot(slot_id(day, minute), namespace=onto)
                ts.slotDay = day
                ts.slotStart = minute
                if previous is not None:
                    previous.nextSlot = ts
                previous = ts

        for name, body in SWRL_RULES.items():
            rule = Imp(name, namespace=onto)
            rule.set_as_rule(body)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    onto.save(file=str(out_path), format="rdfxml")
    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    path = build(args.data, args.out)
    print(f"Ontology written to {path}")



def _segment(identifier: str) -> str:
    """Turn an identifier into a valid MQTT `salle` segment (alphanumeric only)."""
    return "".join(ch for ch in identifier if ch.isalnum())


if __name__ == "__main__":
    main()
