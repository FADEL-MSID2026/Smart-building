# Dossier de conception (étape 4 du guide)

Ce dossier contient les trois éléments de conception obligatoires (énoncé, section 6) : le diagramme de classes, les diagrammes de séquence et le protocole MQTT. Chaque élément existe sous forme de **source éditable** et de **rendu**.

| Élément | Source | Rendu |
|---|---|---|
| Diagramme de classes complet (56 éléments : classes, interfaces, énumérations, value objects `<<dataType>>`) ; contrôle : `python design/uml/check_classes.py` | `uml/classes.puml` | `rendu/classes.{png,svg}` |
| Diagramme de classes condensé, pour l'article | `uml/classes_article.puml` | `rendu/classes_article.{png,svg}` |
| Séquence d'un cycle nominal (`loop` du consensus, `alt` convergence ou délai) | `uml/sequence_nominal.puml` | `rendu/sequence_nominal.{png,svg}` |
| Séquence du cas de panne (agent déconnecté pendant le consensus) | `uml/sequence_panne.puml` | `rendu/sequence_panne.{png,svg}` |
| Spécification MQTT : grammaire, QoS, retained, LWT, sécurité | `mqtt/mqtt_spec.md` | — |
| Tableau des topics, avec une justification par ligne | `mqtt/topics.csv` | — |
| Schéma JSON des messages | `mqtt/message.schema.json` | — |
| Alignement sémantique SOSA/SAREF/QUDT | `mqtt/context.jsonld` | — |
| Configuration du broker et ACL | `mqtt/mosquitto.conf`, `mqtt/acl` | — |
| Validation sur broker réel | `mqtt/validate_design.py` | sortie dans `mqtt_spec.md`, section 9 |

**Régénérer les rendus :**

```bash
java -jar plantuml.jar -tsvg -o ../rendu uml/*.puml
java -jar plantuml.jar -tpng -o ../rendu uml/*.puml
```

Pour l'article, utiliser les SVG convertis en PDF, et `figure*` pour les diagrammes de séquence.

## Choix de conception à justifier dans l'article

1. **Le patron Strategy pour les quatre scénarios.** `UtilityAgent` délègue `run_cycle()` à une `CoordinationStrategy` : S1 `Selfish`, S2 `Nash`, S3 `Consensus`, S4 `Centralized`. Les agents, la base de connaissances et la physique sont **identiques** dans les quatre scénarios. Seule la coordination change, et c'est la condition d'une comparaison honnête.
2. **`ParameterProvider` est une interface.** `KnowledgeBase` (OWL+SWRL, inférences de Pellet mises en cache) et `AblatedProvider` (connaissances partiellement retirées) l'implémentent. L'ablation de Q3 se fait donc sans toucher aux agents. `AblatedProvider` est un *décorateur* de `KnowledgeBase`.
3. **La décision repose sur la fonction d'utilité, pas sur l'agent.** `UtilityFunction.best_response()` donne la forme explicite p\* = clip((ref − a₀)/β − π/(2wβ²), p_min, p_max), qui découle de D(p) = (a₀ + βp − ref)² (code : `smas/utility.py`). `lipschitz()` fournit la pente maximale qui sert à normaliser le pas du consensus (modélisation, section 5 : un pas mal normalisé produit un cycle limite).
4. **Séparation de la physique.** `PhysicalModel` (1R1C, éclairement, VE) est composée dans l'agent. Changer de modèle thermique ne modifie pas la décision.
5. **`Game` est construit par S2 et porte `deviation_gain()`.** Le certificat d'équilibre fait partie du modèle, pas d'un script annexe.
6. **`CoordinatorAgent` n'existe que dans S4.** Il est la référence centralisée, et son absence dans S3 est le point de l'étude.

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
| `Ontology` ◆— `SWRLRule` | 1 — 6..* | les 6 règles SWRL de la base actuelle (R1 à R6) ; d'autres s'ajoutent sans modifier le code |
| `ConsensusAlgorithm` → `CommunicationGraph` | * — 1 | un graphe par run, partagé ; chaque agent n'en connaît que ses voisins |
