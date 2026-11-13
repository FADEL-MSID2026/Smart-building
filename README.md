# Collaborative Energy Management in Smart Buildings with Knowledge-Based Utility Agents

*Distributed Consensus and Nash Equilibrium under a Power Cap* — Master MSID S3, module « Systèmes Multi-Agents appliqués à l'IoT », sujet 1.

Des agents IoT à utilité partagent la puissance d'un bâtiment : HVAC et éclairage par salle, borne de recharge, PV et batterie. Leurs utilités sont paramétrées par une base de connaissances OWL+SWRL. Quatre mécanismes de coordination sont comparés, sur un broker MQTT réel :

| Scénario | Mécanisme |
|---|---|
| **S1** | Égoïste : chaque agent ne voit que le tarif ; un disjoncteur écrête si le plafond est dépassé. |
| **S2** | Équilibre de Nash généralisé d'un jeu à facture partagée (coût incrémental au prorata). Chaque profil est **certifié** par un test exact de déviation unilatérale. |
| **S3** | Consensus distribué sur le prix interne, sans coordinateur, sur MQTT. |
| **S4** | Optimum social centralisé (référence), validé par SciPy SLSQP. |

## État d'avancement (guide méthodologique)

| Étape | Contenu | État |
|---|---|---|
| 1–2 | Problématique, état de l'art, bibliographie (`refs.bib`) | fait |
| 3 | Modélisation (document « Modélisation ») | fait |
| 4 | Conception UML et MQTT (`design/`) | fait, validée sur broker réel |
| 5 | Implémentation, tests, démonstration sur broker | **fait** |
| 6 | Expérimentations (H1–H4, `HYPOTHESES.md`) | à faire |
| 7 | Article IEEE et soutenance | à faire |

## Installation

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

- **Broker** : Mosquitto ≥ 2.0, installé localement ou via Docker (voir plus bas).
- **Base de connaissances** : l'ontologie (`kb/ontology/smart_building.owl`) et le cache des inférences de Pellet (`materialized.json`) sont versionnés. **Java n'est nécessaire que pour modifier les règles** :

  ```bash
  python -m kb.build_ontology && python -m kb.materialize
  ```

## Tests

```bash
python -m pytest -q        # 93 tests ; ceux de tests/test_comm.py lancent un Mosquitto privé (ignorés s'il est absent)
```

| Fichier | Ce qui est vérifié |
|---|---|
| `tests/test_kb.py` | Règles SWRL comparées à un oracle Python, cache à jour, règles batterie et VE, ablation de Q3 |
| `tests/test_core.py` | S4 = SLSQP (25 problèmes aléatoires) ; S2 certifié (gain de déviation ≤ 10⁻⁶) ; S3 converge vers S4 ; mode « attente » sans biais, mode « valeur périmée » biaisé ; redémarrage après panne |
| `tests/test_comm.py` | Grammaire des topics, schéma JSON, déduplication. **Sur broker réel avec ACL** : S3 MQTT **identique au bit près** au moteur en mémoire (anneau, complet) ; arrêt commun décidé par le moniteur ; panne silencieuse détectée, nœud exclu, redémarrage |

Le dossier de conception a son propre script de validation, `design/mqtt/validate_design.py`, qui vérifie l'ACL, le LWT, le cycle de vie des messages retenus et la QoS.

## Lancer les quatre scénarios

**En mémoire** (rapide, pour les expériences) :

```bash
python scripts/run_day.py --strategy S1
python scripts/run_day.py --strategy S2
python scripts/run_day.py --strategy S3 --topology ring
python scripts/run_day.py --strategy S4
```

**S3 sur le broker**, un client MQTT par agent :

```bash
# avec Docker
docker compose run --rm mosquitto sh /mosquitto/config/gen_passwd.sh <mdp>
docker compose up -d
python scripts/run_day.py --strategy S3 --engine mqtt --password <mdp>

# ou avec un Mosquitto local, même configuration (auth + ACL)
PID=$(scripts/broker_dev.sh <mdp> 18883 | tail -1)
python scripts/run_day.py --strategy S3 --engine mqtt --port 18883 --password <mdp>
kill $PID
```

Une journée complète (96 négociations) prend environ 10 min sur le broker. Le résultat de référence est dans `results/demo/`.

## Organisation du code

```
kb/          base de connaissances OWL + SWRL (Pellet), façade ParameterProvider, ablation (AblatedProvider)
smas/
  utility.py     U = 100 − w·D(p) − prix·p, meilleure réponse explicite
  cost.py        coût réel (tarif, courbure γ, pénalité κ au-delà de P_sous), offre du fournisseur
  problem.py     SlotProblem : une période, partagée par S1–S4
  solvers.py     S1, S2 (certifié), S4
  consensus.py   S3 : ConsensusNode (logique d'un agent), moteur en mémoire, pertes, panne
  agents.py      HVAC / Éclairage / VE / EnergyAgent construits depuis la base
  simulation.py  journée en boucle fermée ; occupation RÉELLE ≠ emploi du temps (guide §21.4)
  metrics.py     PoA, perte normalisée, Jain, degrés-heures
  comm/          messages (schéma, topics, dédup, voisins) et runtime MQTT de S3
design/      UML (PlantUML + rendus), spécification MQTT, schéma JSON, JSON-LD, Mosquitto, ACL
docs/        journal de bord daté (diagnostics, corrections)
HYPOTHESES.md   hypothèses pré-enregistrées + révision R1 datée
```

## Intégrité scientifique

- **Hypothèses écrites avant tout calcul**, dans le premier commit. Une révision (R1), datée et justifiée, s'ajoute en dessous sans remplacer l'original.
- **Le bien-être n'utilise que des coûts réels.** Le prix interne et la part de facture sont des transferts.
- **S2 n'est appelé « équilibre » qu'après certification**, et S4 est validé contre un solveur indépendant.
- **L'inconfort est mesuré sur une occupation tirée d'un modèle différent** de l'emploi du temps lu par la base, pour éviter une victoire programmée de Q3.
- **Toutes les valeurs numériques du bâtiment sont des ordres de grandeur illustratifs** (`kb/data/campus.json`), pas des mesures.
