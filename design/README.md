# Dossier de conception (étape 4 du guide)

Ce dossier contient les trois éléments de conception obligatoires (énoncé, section 6) : le diagramme de classes, les diagrammes de séquence et le protocole MQTT. Chaque élément existe sous forme de **source éditable** et de **rendu**, et chacun est vérifié automatiquement (section « Vérifications »).

| Élément | Source | Rendu |
|---|---|---|
| Diagramme de classes complet (56 éléments : classes, interfaces, énumérations, value objects `<<dataType>>`) | `uml/classes.puml` | `rendu/classes.{png,svg}` |
| Diagramme de classes condensé, pour l'article et la soutenance | `uml/classes_article.puml` | `rendu/classes_article.{png,svg}` |
| Séquence d'un cycle nominal (`loop` du consensus, `alt` convergence ou délai) | `uml/sequence_nominal.puml` | `rendu/sequence_nominal.{png,svg}` |
| La même séquence en anglais, pour l'article | `uml/sequence_nominal_en.puml` | `rendu/sequence_nominal_en.{png,svg}` |
| Séquence du cas de panne (agent silencieux pendant le consensus) | `uml/sequence_panne.puml` | `rendu/sequence_panne.{png,svg}` |
| Spécification MQTT : grammaire, QoS, retained, LWT, sécurité | `mqtt/mqtt_spec.md` | — |
| Tableau des topics, avec une justification par ligne | `mqtt/topics.csv` | — |
| Schéma JSON des messages | `mqtt/message.schema.json` | — |
| Alignement sémantique SOSA/SAREF/QUDT | `mqtt/context.jsonld` | — |
| Configuration du broker et ACL (partagée avec le simulateur) | `../broker/mosquitto.conf`, `../broker/acl` | — |
| Validation sur broker réel | `mqtt/validate_design.py` | sortie dans `mqtt_spec.md`, section 9 |
| Contrôle du diagramme de classes | `uml/check_classes.py` | — |

**Régénérer les rendus :**

```bash
java -DPLANTUML_LIMIT_SIZE=16384 -jar plantuml.jar -tsvg -o ../rendu uml/*.puml
java -DPLANTUML_LIMIT_SIZE=16384 -jar plantuml.jar -tpng -o ../rendu uml/*.puml
```

L'option `PLANTUML_LIMIT_SIZE` est nécessaire : le diagramme complet fait 4 905 px de large, et PlantUML tronque par défaut au-delà de 4 096 px.

L'article utilise `classes_article` sur une colonne et `sequence_nominal_en` en `figure*` (pleine largeur), convertis en PDF dans `paper/figs/`.

## Vérifications

Ces commandes se lancent à la racine du dépôt : elles utilisent le code du simulateur (`smas/comm`) et la configuration du broker (`broker/`).

```bash
python -m pytest -q tests/test_design.py   # les deux diagrammes de classes, et la formule du diagramme comparée au code
python design/mqtt/validate_design.py   # T1–T7 sur un vrai Mosquitto : grammaire, schéma JSON, ACL, QoS 1 et déduplication,
                                        # LWT (crash et silence), messages retenus, commandes non retenues
python design/uml/check_classes.py      # chaque type cité dans un attribut, un paramètre ou un retour est déclaré
```

`tests/test_kb.py` vérifie en outre que chaque topic d'actionneur stocké dans l'ontologie, complété par `/cmd` et `/etat`, est accepté par la grammaire MQTT.

## Choix de conception à justifier dans l'article

1. **Le patron Strategy pour les quatre scénarios.** `UtilityAgent` délègue `run_cycle()` à une `CoordinationStrategy` : S1 `Selfish`, S2 `Nash`, S3 `Consensus`, S4 `Centralized`. Les agents, la base de connaissances et la physique sont **identiques** dans les quatre scénarios. Seule la coordination change, et c'est la condition d'une comparaison honnête.
2. **`ParameterProvider` est une interface.** `KnowledgeBase` (OWL+SWRL, inférences de Pellet mises en cache) et `AblatedProvider` (connaissances partiellement retirées) l'implémentent. L'ablation de Q3 se fait donc sans toucher aux agents. `AblatedProvider` est un *décorateur* de `KnowledgeBase`.
3. **La décision repose sur la fonction d'utilité, pas sur l'agent.** `UtilityFunction.best_response()` donne la forme explicite p\* = clip((ref − a₀)/β − π/(2wβ²), p_min, p_max), qui découle de D(p) = (a₀ + βp − ref)² (code : `smas/utility.py`). `lipschitz()` fournit la pente maximale qui sert à normaliser le pas du consensus (modélisation, section 5 : un pas mal normalisé produit un cycle limite).
4. **Séparation de la physique.** `PhysicalModel` (1R1C, éclairement, VE) est composée dans l'agent. Changer de modèle thermique ne modifie pas la décision.
5. **`Game` est construit par S2 et porte `deviation_gain()`.** Le certificat d'équilibre fait partie du modèle, pas d'un script annexe.
6. **`CoordinatorAgent` n'existe que dans S4.** Il est la référence centralisée, et son absence dans S3 est le point de l'étude.
7. **Les données échangées sont des value objects, nommés comme dans le code.** `Observation`, `Command`, `ActuatorState`, `ComfortParams`, `Tariff`, `EVDemand`, `BatteryDecision`, `BuildingLimits`, `OptimumResult` et `DayResult` sont des `<<dataType>>` immuables, sans identité. Trois énumérations relient le diagramme aux autres éléments de conception :
   - `MessageType` reprend les 9 valeurs du champ `type` de `message.schema.json` ;
   - `ActuatorKind` (`CHAUFFAGE`, `ECLAIRAGE`, `BORNE`) donne le segment `{équipement}` des topics `campus/{bloc}/{salle}/actionneur/{équipement}/(cmd|etat)`, le même dans la grammaire, l'ontologie (`mqttTopic`), l'ACL et les tests ;
   - `CommandMode` (`NOMINAL`, `FALLBACK`, `SAFE_DEFAULT`) reprend les modes de commande du schéma.
8. **Une détection de panne à deux niveaux.** Le Last Will est trop lent pour une négociation d'environ 1,6 s : après une panne silencieuse, le broker le publie au bout de 15,6 à 15,7 s avec un keep-alive de 10 s (mesures dans `results/mqtt_measurements.json`). Un délai applicatif par itération (τ = 500 ms) désigne donc d'abord le suspect. L'`EnergyAgent` exclut le ou les nœuds dont la dernière itération est la plus ancienne, puis fait repartir les survivants avec z_i := ℓ_i, ce qui restaure l'invariant Σz = Σℓ. Le Last Will confirme ensuite la panne pour les cycles suivants. À chaque relance, l'horloge de silence de chaque survivant est remise à zéro : sinon, les voisins restés bloqués par l'agent en panne paraîtraient silencieux à leur tour et seraient exclus à tort (défaut trouvé pendant la préparation de la soutenance ; voir `docs/journal.md`).

## Multiplicités (justification)

| Relation | Multiplicité | Raison |
|---|---|---|
| `Building` ◆— `Room` | 1 — 1..* | un bâtiment a au moins une salle ; une salle n'existe pas hors du bâtiment |
| `Room` — `HVACAgent` | 1 — 1 | un agent de chauffage par salle (énoncé) |
| `HVACAgent` → `Sensor` | 1 — 2..* | au minimum la température et la présence |
| `UtilityAgent` ◆— `UtilityFunction` | 1 — 1 | l'utilité n'a pas d'existence propre hors de son agent (composition) |
| `UtilityAgent` ◇— `ParameterProvider` | 1..* — 1 | une base de connaissances **partagée** par tous les agents (agrégation) |
| `UtilityAgent` → `CoordinationStrategy` | * — 1 | tous les agents d'un run appliquent la même stratégie |
| `Game` ◇— `UtilityAgent` | 1 — 2..* | un jeu suppose au moins deux joueurs |
| `Ontology` ◆— `SWRLRule` | 1 — 6..* | les 6 règles SWRL de la base actuelle (R1 à R6) ; d'autres s'ajoutent sans modifier le code. Les règles R7 à R10 (batterie, urgence VE) sont des règles Python de `kb/knowledge_base.py` |
| `ConsensusAlgorithm` → `CommunicationGraph` | * — 1 | un graphe par run, partagé ; chaque agent n'en connaît que ses voisins |
| `Message` → `MessageType` | * — 1 | chaque message a exactement un type, celui du schéma JSON |
