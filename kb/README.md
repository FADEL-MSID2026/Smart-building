# Base de connaissances : ontologie OWL + règles SWRL

Ce module fournit aux agents les paramètres de leurs fonctions d'utilité
U_i = 100 − w_i(t)·D_i(p_i) − c(t)·p_i, ainsi que les contraintes du système (contrat :
P_max, P_sous, κ, γ) et la règle de pilotage de la batterie (R7–R9).
Il répond à la question RQ3 de l'article (apport de la base de connaissances).

| Fichier | Rôle |
| --- | --- |
| `data/campus.json` | Données sources (salles, emploi du temps, tarifs, profils de confort, sessions VE) |
| `build_ontology.py` | Génère `ontology/smart_building.owl` : TBox alignée SAREF, ABox et règles SWRL |
| `ontology/smart_building.owl` | **Livrable** : l'ontologie (RDF/XML), lisible dans Protégé |
| `materialize.py` | Lance le raisonneur Pellet une fois et met les faits inférés en cache |
| `ontology/materialized.json` | Cache des inférences, avec le SHA-256 du fichier OWL d'origine |
| `knowledge_base.py` | Façade interrogée par les agents (`KnowledgeBase`, `FixedParameterProvider`) |

## 1. Utilisation

```bash
pip install -r requirements.txt          # owlready2==0.47 (voir § 6)
python -m kb.build_ontology              # campus.json -> smart_building.owl
python -m kb.materialize                 # Pellet -> materialized.json  (Java requis, testé avec OpenJDK 21)
python -m pytest -q                      # tests, dont la vérification différentielle des règles
```

Le cache est versionné dans le dépôt. Un membre du groupe sans Java peut donc
lancer la simulation, mais il ne peut pas modifier les règles.

```python
from kb.knowledge_base import KnowledgeBase, FixedParameterProvider

kb = KnowledgeBase()                       # refuse un cache périmé (StaleCacheError)
kb.comfort("B202", "Mon", 660)             # ComfortParams(state='critical', weight=20.0, setpoint_c=21.0, lux_target=500.0)
kb.tariff("Mon", 1100).price                     # c(t) de la période (1.70, pointe)
kb.building_limits()                              # P_max, P_sous, kappa, gamma, batterie
kb.battery_rule("Mon", 1140, soc=0.8)             # BatteryDecision(power_kw=5.0, rule="R7_battery_discharge_peak")
AblatedProvider(kb, occupation=False, tariff=True) # ablation RQ3
kb.ev_demand("ev-charger-1", "Mon", 600)   # EVDemand(... departure=750, energy_needed_kwh=18.0)
kb.explain("B202", "Mon", 660)             # règle déclenchée + événement justificatif
kb.sparql('SELECT ?r WHERE { ?r sb:blocId "blocB" . }')

baseline = FixedParameterProvider(kb)      # RQ3 : mêmes faits, poids fixes
```

## 2. Modèle conceptuel (TBox)

```mermaid
classDiagram
    direction LR
    class saref_Device
    class saref_Sensor
    class saref_Actuator
    class saref_Property
    class s4bldg_BuildingSpace
    class s4bldg_Building
    saref_Device <|-- saref_Sensor
    saref_Device <|-- saref_Actuator
    saref_Actuator <|-- LoadDevice
    LoadDevice <|-- HVACUnit
    LoadDevice <|-- LightingFixture
    LoadDevice <|-- EVCharger
    saref_Device <|-- EnergySource
    EnergySource <|-- PVArray
    EnergySource <|-- Battery
    s4bldg_BuildingSpace <|-- Room
    Room <|-- Classroom
    Room <|-- Office
    Room <|-- Laboratory
    Room <|-- Amphitheatre
    SoftwareAgent <|-- UtilityAgent
    UtilityAgent <|-- HVACAgent
    UtilityAgent <|-- LightingAgent
    UtilityAgent <|-- EVChargerAgent
    UtilityAgent <|-- EnergyAgent
    ScheduledEvent <|-- Lecture
    ScheduledEvent <|-- Exam
    ScheduledEvent <|-- LabSession
    ScheduledEvent <|-- OfficeWork
    TariffPeriod <|-- OffPeakPeriod
    TariffPeriod <|-- StandardPeriod
    TariffPeriod <|-- PeakPeriod
    TimeSlot <|-- PeakSlot
    saref_Sensor --> saref_Property : measuresProperty
    saref_Device --> s4bldg_BuildingSpace : locatedIn
    Room --> s4bldg_Building : partOfBuilding
    Room --> ComfortProfile : hasComfortProfile
    SoftwareAgent --> saref_Device : controls
    SoftwareAgent --> Room : managesRoom
    ScheduledEvent --> Room : takesPlaceIn
    EVSession --> EVCharger : usesCharger
    TimeSlot --> TimeSlot : nextSlot
    Room ..> TimeSlot : occupiedDuring (inféré)
    Room ..> TimeSlot : preconditioningDuring (inféré)
    Room ..> TimeSlot : criticalOccupancyDuring (inféré)
    EVCharger ..> TimeSlot : evPresentDuring (inféré)
    TimeSlot ..> TariffPeriod : inTariffPeriod (inféré)
```

**Alignement SAREF.** Les classes `saref:Device`, `saref:Sensor`,
`saref:Actuator`, `saref:Property` (avec `Temperature`, `Light`, `Occupancy`,
`Power`), la propriété `saref:measuresProperty`, ainsi que
`s4bldg:BuildingSpace` et `s4bldg:Building`, sont reprises **par leur IRI**.
Ce sont des super-classes de nos classes de domaine. Les ontologies SAREF ne
sont pas importées : le fichier reste léger et se charge hors ligne.
L'interopérabilité est préservée, car un outil qui charge SAREF reconnaît les
mêmes IRI. Il faut le mentionner tel quel dans l'article : c'est un
*lightweight alignment*, pas une extension formelle de SAREF.

**Axiomes OWL.** Les types de salle, d'agent, d'événement et de période
tarifaire sont déclarés disjoints (`AllDisjoint`). Les propriétés
structurelles sont fonctionnelles et ont des domaines et co-domaines typés.
Pellet signale donc une incohérence si, par exemple, une salle est déclarée à
la fois `Office` et `Classroom`.

**Capteurs et actionneurs.** Chaque salle porte 4 capteurs et 2 actionneurs.
Leur topic MQTT est stocké dans la propriété `mqttTopic`, par exemple
`campus/blocA/A101/capteur/temperature`. Pour un actionneur, `mqttTopic` est la
**base** du topic, sans le rôle : `campus/blocA/A101/actionneur/chauffage`, auquel
l'agent ajoute `/cmd` ou l'actionneur `/etat`. Les noms d'équipement sont ceux de
la grammaire MQTT (`chauffage`, `eclairage`, `borne`) et les segments sont
alphanumériques : la borne `ev-charger-1` publie sous
`campus/parking/evcharger1/actionneur/borne`. Un test vérifie que chaque topic de
la base, complété par `/cmd` et `/etat`, est accepté par la grammaire. L'arborescence MQTT de l'étape 3 est
ainsi dérivée de la base de connaissances, au lieu d'être codée en dur dans les
agents.

## 3. Règles SWRL

| Règle | Antécédent (résumé) | Conséquent |
| --- | --- | --- |
| R1 `occupancy` | Un événement de la salle r couvre le début du créneau s, même jour | `occupiedDuring(r, s)` |
| R2 `preconditioning` | r est occupée à un créneau s2 avec start(s2) − h_r ≤ start(s) < start(s2) | `preconditioningDuring(r, s)` |
| R3 `tariff_period` | Le début de s tombe dans [début, fin) de la période p | `inTariffPeriod(s, p)` |
| R4 `peak_slot` | s est dans une `PeakPeriod` | `PeakSlot(s)` (classification) |
| R5 `ev_presence` | Une session VE sur la borne c couvre s | `evPresentDuring(c, s)` |
| R6 `critical_occupancy` | Un événement de type `Exam` couvre s | `criticalOccupancyDuring(r, s)` |

Les intervalles sont semi-ouverts, [début, fin). Un cours de 08:30 à 10:30
occupe donc les créneaux 08:30, 08:45, …, 10:15. R2 n'est volontairement pas
récursive : une règle « pré-conditionnement avant pré-conditionnement » se
propagerait jusqu'à minuit.

**Horizon de R2, révision du 2026-11-12.** La première version utilisait
30 min pour toutes les salles. Le prototype a montré que c'est physiquement
trop court (journal, signal 7). L'horizon h_r est désormais calculé **a
priori**, uniquement à partir des faits de la base, comme le temps de montée
de la consigne réduite T0 à la consigne d'occupation T1, à pleine puissance,
pour la température extérieure de dimensionnement (5 °C) :

    h_r = ceil( R·C·ln((T∞ − T0)/(T∞ − T1)) / Δt ) · Δt,   T∞ = T_ext + η·R·p_max

Résultat : 45 min pour le laboratoire, 60 min pour les salles de cours et les
bureaux, 90 min pour l'amphithéâtre. C'est une borne inférieure (pleine
puissance, sans apports internes). Elle n'est pas ajustée sur les résultats :
elle est stockée dans `preconditioningMinutes` et utilisée par R2 avec le
builtin `swrlb:subtract`.

**Politique de confort** (`knowledge_base.py`). C'est la seule logique codée
en Python. Elle applique un ordre de priorité aux états inférés, puis lit les
valeurs numériques dans les individus `ComfortProfile` :

| État (règle) | Poids w_i | Consigne T_set | Cible lux |
| --- | --- | --- | --- |
| critical (R6) | weightOccupied × examWeightFactor | setpointOccupied | luxTargetOccupied |
| occupied (R1) | weightOccupied | setpointOccupied | luxTargetOccupied |
| preconditioning (R2) | weightPreconditioning | setpointOccupied | 0 |
| unoccupied (défaut) | weightUnoccupied | setpointUnoccupied | 0 |

Cette séparation est un choix délibéré. SWRL infère des **relations
symboliques** (qui est occupé, quand, dans quelle période tarifaire). Le
calcul numérique reste côté Python, parce que SWRL ne peut pas attacher une
valeur à un couple (salle, créneau) sans réification.

## 4. Pourquoi matérialiser une seule fois

Les règles ne dépendent que de l'emploi du temps, des tarifs et de la grille
de créneaux, pas de l'état de la simulation. Pellet tourne en environ 12 s
(démarrage de la JVM compris, jointure de R2 avec soustraction). L'appeler à
chaque pas de 15 min, pour 4 scénarios et 10 graines, coûterait environ 13 h
de raisonnement par campagne d'expériences. Une fois les inférences matérialisées, une requête prend un
accès en O(1) dans un dictionnaire. La façade charge la base en environ 0,1 s.

Contrepartie, à écrire dans la section Discussion : un changement d'emploi du
temps **en cours de journée** demande de relancer la matérialisation. C'est
acceptable pour un emploi du temps universitaire, qui est publié à l'avance,
mais pas pour une occupation détectée en temps réel. La perspective naturelle
est un raisonnement incrémental, ou la fusion de la règle R1 avec le capteur
de présence.

## 5. Validation

- **Test différentiel** (`tests/test_kb.py`). Chaque inférence de Pellet est
  comparée à un oracle Python, calculé indépendamment depuis `campus.json`,
  pour les 8 salles × 192 créneaux, les tarifs, les créneaux de pointe et la
  borne VE.
- **Test de mutation**, fait à la main. Remplacer `lessThan` par
  `lessThanOrEqual` dans R1 fait échouer les 8 tests de salle. Le test détecte
  donc bien une erreur d'une borne.
- **Reproductibilité.** La génération de l'OWL est déterministe (fichier
  identique octet par octet). Le cache contient le SHA-256 de l'OWL, et un
  cache périmé est refusé.

Volume inféré sur la configuration fournie : 270 `occupiedDuring`,
340 `preconditioningDuring`, 28 `criticalOccupancyDuring`,
68 `evPresentDuring`, 192 `inTariffPeriod`, 40 `PeakSlot`.

## 6. Limites et points d'attention

- **Valeurs illustratives.** Les tarifs (en MAD/kWh) reprennent la
  *structure* d'un tarif à trois périodes (creuses, pleines, pointe). Ce ne
  sont pas des valeurs officielles. Les paramètres thermiques R, C et η sont
  des ordres de grandeur. Il faut les calibrer, ou les présenter comme tels.
- **Version d'Owlready2 figée à 0.47.** La version 0.51 embarque un jar Jena
  compilé pour Java 25 (*class file* 69), qui plante sous Java 21 avec
  `UnsupportedClassVersionError`.
- **Baseline RQ3.** `FixedParameterProvider(policy="always_occupied")` est la
  baseline réaliste : un bâtiment piloté à consigne fixe.
  `policy="mean"` conserve le même « budget de confort » journalier. Elle
  permet de vérifier que le gain de la base de connaissances vient du
  **placement temporel** des poids, et pas seulement d'un poids moyen plus
  faible. Pour éviter l'objection « baseline trop faible », il faut rapporter
  les deux.
- **Monde ouvert.** Pellet raisonne en monde ouvert : l'absence de
  `occupiedDuring` ne prouve pas qu'une salle est vide. L'état
  « unoccupied » est une hypothèse de monde clos, prise dans la façade. Il
  faut le dire explicitement.
