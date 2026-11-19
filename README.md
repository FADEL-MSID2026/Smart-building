# Collaborative Energy Management in Smart Buildings with Knowledge-Based Utility Agents

*Distributed Consensus and Nash Equilibrium under a Power Cap* — simulateur Python du projet de groupe, Master MSID S3, module « Systèmes Multi-Agents appliqués à l'IoT », sujet 1.

Dix-huit agents IoT à utilité partagent la puissance d'un bâtiment de 8 salles, sous un plafond de 15 kW : un HVAC et un éclairage par salle, une borne de recharge et un agent énergie (PV et batterie). Leurs utilités sont paramétrées par une base de connaissances OWL+SWRL. Le simulateur compare quatre mécanismes de coordination, sur un broker MQTT réel :

| Scénario | Mécanisme |
|---|---|
| **S1** | Égoïste : chaque agent ne voit que le tarif ; un disjoncteur écrête si le plafond est dépassé. |
| **S2** | Équilibre de Nash généralisé d'un jeu à facture partagée (coût incrémental au prorata). Chaque profil est **certifié** par un test exact de déviation unilatérale. |
| **S3** | Consensus distribué sur le prix interne, sans coordinateur, sur MQTT. |
| **S4** | Optimum social centralisé (référence), validé par SciPy SLSQP. |

Ce dépôt contient le simulateur, la base de connaissances, le dossier de conception (UML, spécification MQTT), les résultats bruts de la campagne et de quoi reproduire chaque figure de l'article. L'article IEEE et la présentation sont remis séparément.

## Contenu du dépôt

```
smas/          le simulateur
  agents.py       agents HVAC, éclairage, borne VE et EnergyAgent, construits depuis la base de connaissances
  utility.py      utilité U = 100 − w·(a + β·p − ref)² − π·p et meilleure réponse explicite
  cost.py         coût réel du bâtiment (tarif, courbure γ, pénalité κ au-delà de la puissance souscrite)
  problem.py      SlotProblem : une période de 15 min, partagée par S1–S4
  solvers.py      S1 (égoïste), S2 (jeu et équilibre de Nash certifié), S4 (optimum)
  consensus.py    S3 : algorithme de consensus (logique d'un agent), moteur de référence, pertes, pannes
  consensus_fast.py  moteur vectorisé utilisé pour la campagne
  simulation.py   journée en boucle fermée ; l'inconfort est mesuré sur une occupation réelle ≠ emploi du temps
  physics.py, occupancy.py, metrics.py   modèle thermique 1R1C, occupation réelle, PoA, Jain, degrés-heures
  comm/           messages MQTT (topics, schéma JSON, déduplication) et exécution de S3 sur le broker
kb/            base de connaissances : ontologie OWL + règles SWRL (Pellet), documentée dans kb/README.md
broker/        configuration Mosquitto (authentification, ACL par agent) et génération des mots de passe
design/        dossier de conception : diagrammes UML (PlantUML et rendus), spécification MQTT, schéma JSON, validation
scripts/       lancement des scénarios, du broker et des démonstrations
experiments/   campagne E1–E5, analyses exploratoires, figures, chiffres de l'article
results/       résultats bruts versionnés (CSV, summary.json, posthoc.json, demo/)
figures/       figures de l'article (PDF et PNG), générées depuis results/
tests/         117 tests (pytest)
```

## Installation

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
sudo apt install mosquitto mosquitto-clients     # broker MQTT et outils mosquitto_pub / mosquitto_sub
```

| Prérequis | Version | Rôle |
|---|---|---|
| Python | ≥ 3.12 | tout le projet |
| numpy, scipy, matplotlib, paho-mqtt, jsonschema, pytest | voir `requirements.txt` | calcul, MQTT, figures, tests |
| owlready2 | **0.47 exactement** | base de connaissances ; à partir de la 0.51, le raisonneur Pellet fourni exige Java 25 |
| Mosquitto | ≥ 2.0 | broker MQTT des tests et de S3 |
| Java | 17, 21 ou 25 | **seulement** pour recalculer les inférences après une modification des règles |

- Mesa n'est pas utilisé : le simulateur et la boucle des agents sont écrits directement en Python, et `requirements.txt` ne liste que ce que le code importe.
- Avec Python 3.12.0 à 3.12.3, sqlite3 émet un faux avertissement sur les requêtes d'owlready2 (bug CPython gh-117995, corrigé en 3.12.4) ; `pytest.ini` le filtre, et seulement lui.

Vérification de l'installation :

```bash
python -m pytest -q        # attendu : 117 passed (environ 1 min) ; les tests MQTT lancent leur propre Mosquitto
```

## Lancer le broker MQTT

Le broker est configuré avec authentification et ACL (`broker/mosquitto.conf`, `broker/acl`) : chaque agent n'écrit que sur ses propres topics.

**Mosquitto local** (recommandé) :

```bash
PID=$(scripts/broker_dev.sh <mot_de_passe> 18883 | tail -1)    # crée un compte par agent et démarre le broker
# ... utiliser le broker sur le port 18883 ...
kill $PID
```

**Avec Docker** (même configuration ; non testé) :

```bash
docker compose run --rm mosquitto sh /mosquitto/config/gen_passwd.sh <mot_de_passe>
docker compose up -d
```

Si le port est déjà pris, un autre broker tourne : `sudo systemctl stop mosquitto` ou `pkill mosquitto`.

## Exécuter les quatre scénarios

Une journée de 96 créneaux de 15 minutes, lundi, en mémoire :

```bash
python scripts/run_day.py --strategy S1
python scripts/run_day.py --strategy S2        # ~40 s : 20 ordres de jeu par créneau
python scripts/run_day.py --strategy S3        # options : --topology ring|mesh|complete
python scripts/run_day.py --strategy S4
```

Valeurs attendues (lundi, graine 0) :

| Scénario | Bien-être W | Pointe (kW) | Créneaux disjoncteur | Inconfort (°C·h) |
|---|---|---|---|---|
| S1 | 153 264,86 | 15,0 | 14 | 18,37 |
| S2 | 147 681,04 | 15,0 | 0 | 15,25 |
| S3 | 153 914,12 | 15,0 | 7 | 21,60 |
| S4 | 153 907,31 | 15,0 | 0 | 21,63 |

**S3 sur le broker**, un client MQTT et un thread par agent (une journée prend environ 10 min) :

```bash
PID=$(scripts/broker_dev.sh <mot_de_passe> 18883 | tail -1)
python scripts/run_day.py --strategy S3 --engine mqtt --port 18883 --password <mot_de_passe> --out /tmp/S3_mqtt.json
kill $PID
```

Référence : `results/demo/s3_mqtt_mon.json` (bien-être à 0,004 % de la version en mémoire, 94 créneaux arrêtés proprement). L'exécution MQTT est identique au bit près au moteur de référence en mémoire (`tests/test_comm.py`).

**Une seule négociation**, de la base de connaissances au broker, avec panne d'agent en option :

```bash
python scripts/demo_un_creneau.py --heure 09:45                                     # S1 à S4 en mémoire, sans broker
python scripts/demo_un_creneau.py --heure 09:45 --port 18883 --password <mot_de_passe>
python scripts/demo_un_creneau.py --heure 09:45 --port 18883 --password <mot_de_passe> --panne hvac-b201
```

Pour suivre les messages en direct dans un second terminal :

```bash
mosquitto_sub -p 18883 -u simulator -P <mot_de_passe> -v \
  -t 'sma/consensus/+/lambda/energy-agent' -t 'sma/consensus/+/restart' -t 'sma/consensus/+/stop'
```

**L'ACL en action**, avec les comptes de la salle 101 :

```bash
export MQTT_SENSOR_PASSWORD=... MQTT_HVAC_PASSWORD=... MQTT_ACTUATOR_PASSWORD=...
PID=$(scripts/broker_demo_acl.sh 1883)
cd scripts && python demo_connexion_acl.py && cd ..    # le capteur publie, hvac-101 reçoit ; un mauvais mot de passe est refusé
kill $PID
```

## Reproduire les figures de l'article

Les résultats bruts de la campagne sont versionnés dans `results/`, si bien que les figures se reproduisent en quelques secondes :

```bash
python experiments/posthoc.py             # analyses exploratoires -> results/posthoc.json
python experiments/figures.py             # figures/*.pdf (identiques au bit près) et figures/*.png
```

| Figure de l'article | Fichier | Données |
|---|---|---|
| Sélection d'équilibre (Q1) | `figures/fig_h1_equilibrium_selection.pdf` | `results/e1_slots.csv` |
| Itérations selon la topologie (Q2) | `figures/fig_h2a_topology_scaling.pdf` | `results/summary.json` (E2) |
| Pertes de messages (Q2) | `figures/fig_h2b_message_loss.pdf` | `results/summary.json` (E3) |
| Ablation de la base de connaissances (Q3) | `figures/fig_h3_knowledge_ablation.pdf` | `results/summary.json` (E4) |

Pour tout recalculer depuis zéro, relancer d'abord la campagne :

```bash
python experiments/run_experiments.py     # E1–E5, ~4 min sur 2 cœurs ; --only E1 pour une seule
git status --short results/ figures/*.pdf # attendu : vide, chaque résultat et chaque figure publiés sont reproduits
```

`python experiments/paper_numbers.py` génère les chiffres cités par l'article dans `paper/numbers.tex` (dossier ignoré par git) : aucun chiffre de l'article n'est tapé à la main. Les PNG peuvent différer de quelques pixels d'un environnement à l'autre (rendu des polices) ; les données tracées sont identiques.

## Dossier de conception

Le dossier `design/` contient les diagrammes de classes et de séquence (sources PlantUML `design/uml/*.puml`, rendus `design/rendu/`) et la spécification MQTT (`design/mqtt/mqtt_spec.md` : tableau des topics, QoS, messages retenus, LWT ; schéma JSON `design/mqtt/message.schema.json`). Il est documenté dans `design/README.md`. Deux scripts le vérifient, à lancer depuis la racine :

```bash
python design/uml/check_classes.py      # chaque type cité dans le diagramme de classes est déclaré
python design/mqtt/validate_design.py   # T1–T7 sur un vrai Mosquitto : grammaire, schéma, ACL, QoS 1, LWT, retained, commandes
```

## Base de connaissances

L'ontologie `kb/ontology/smart_building.owl` est alignée sur SAREF et SAREF4BLDG. Ses règles SWRL (R1 occupation, R2 préchauffage, R3 période tarifaire, R4 pointe, R5 présence VE, R6 examen) sont inférées par Pellet ; les règles R7 à R10 (batterie, urgence VE) sont en Python dans `kb/knowledge_base.py`. La documentation complète est dans `kb/README.md`.

Les inférences sont mises en cache dans `kb/ontology/materialized.json`, versionné. Java n'est nécessaire que pour modifier les règles :

```bash
python -m kb.materialize --check     # attendu : up to date (sans Java)
python -m kb.build_ontology && python -m kb.materialize    # après une modification des règles (Java requis)
```

La base explique chaque décision :

```bash
python -c "from kb.knowledge_base import KnowledgeBase as K; print(K().explain('A101', 'Mon', 7*60 + 45))"
```

## Intégrité scientifique

- Les hypothèses et leurs seuils de réfutation ont été écrits avant tout calcul ; l'historique des commits en garde la trace (13/11, 15:39).
- Le bien-être n'utilise que des coûts réels ; le prix interne et la part de facture sont des transferts.
- S2 n'est appelé « équilibre » qu'après certification, et S4 est validé contre un solveur indépendant.
- L'inconfort est mesuré sur une occupation tirée d'un modèle différent de l'emploi du temps lu par la base.
- Les valeurs numériques du bâtiment (`kb/data/campus.json`) sont des ordres de grandeur illustratifs, pas des mesures.

## Contributions

Chaque membre commite sous son propre nom (`git config user.name` et `user.email` avant le premier commit). Les commits signés « Groupe SMA » correspondent au travail commun des premières étapes.

- [Nom 1] — [contributions]
- [Nom 2] — [contributions]
- [Nom 3] — [contributions]
