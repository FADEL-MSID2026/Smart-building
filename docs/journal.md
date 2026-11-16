# Journal de bord (étape 5 : implémentation)

Chaque entrée est datée. Les chiffres de ce journal servent à vérifier le code ; ils ne sont pas des résultats publiables.

## 2026-11-13 : vérification du cœur mathématique (problèmes aléatoires, pas le bâtiment)

- S4 (dichotomie sur le prix) coïncide avec SLSQP sur 25 problèmes aléatoires, à 10⁻³ près sur W.
- S2 : sur 15 problèmes, le gain maximal de déviation unilatérale vaut au plus 3·10⁻¹³ : équilibres certifiés. Entre 13 et 21 balayages de Gauss-Seidel.
- S3 sans perte converge durablement : 273 à 1081 itérations sur l'anneau, selon le problème.
- **Constat utile pour H1′.** La perte normalisée [W(S4) − W(S2)] / [W(S4) − W(S1)] **peut dépasser 1**. Sur 3 des 6 problèmes inspectés, l'équilibre à facture partagée fait moins bien que « ignorer les prix puis écrêter » (S1). La métrique reste définie ; elle ne doit simplement pas être lue comme une « fraction de l'écart » bornée par 1. Le test qui supposait une borne de 1 a été corrigé : c'était une erreur du test, pas du modèle.

## 2026-11-13 : première journée complète (lundi, graine 0) sur le bâtiment

| Scénario | Pic d'import (kW) | Disjoncteur | Créneaux > P_sous | VE non servi | SOC final |
|---|---|---|---|---|---|
| S1 | 15,0 | 14 | 15 | 0 | 0,500 |
| S4 | 15,0 | 0 | 14 | 0 | 0,500 |

Le plafond P_max = 15 kW est actif à l'ouverture (7 h–8 h : pré-chauffage simultané). La batterie revient bien à son SOC initial, conformément à A3. Le VE est entièrement servi.

**Signal 1 : S2 non certifié** (gain de déviation de 4,86 au créneau 01:30). *Diagnostic* : la nuit, la batterie se charge (L = −2 kW). Le bâtiment importe donc même quand toutes les salles consomment 0, et avec un partage au coût moyen, le premier watt hérite de toute la facture de la batterie. Le gain est alors discontinu en 0 et la meilleure réponse par dérivée reste bloquée en 0. *Correction* : partage du coût incrémental, Bill(P) − Bill(0), et meilleure réponse globale (grille, puis raffinement) au lieu de supposer la concavité. *Après correction* : gain maximal de 3,9·10⁻¹² sur les 96 créneaux, avec 5 ordres de jeu. Test de non-régression : `test_nash_certified_when_battery_charges_at_night`.

**Signal 2 : S3 durable sur 76/96 créneaux seulement.** Trois causes :

| Cas | Créneaux | Cause | Traitement |
|---|---|---|---|
| (a) Surplus PV ou batterie | 49–53, 75–77 | π* = 0 et les prix deviennent négatifs | projection π ≥ 0 |
| (b) Personne ne consomme | 78–87 | prix non unique : tout π ∈ [0, c] est optimal | critère révisé sur l'allocation (HYPOTHESES.md, R1) |
| (c) Plafond actif | 30–31 (π* = 23 et 16 MAD/kWh) | convergence lente, non durable en 3000 itérations | comportement réel, rapporté comme « plafonné » |

*Après correction* : 94/96 sur chaque topologie. Médianes sans perte, N = 18 : anneau 236, maillage 38, complet 32 itérations. Ces diagnostics sont déclarés dans HYPOTHESES.md (R1).

## 2026-11-13 : couche MQTT (S3 sur broker réel)

- **Équivalence.** Le runtime MQTT réutilise `ConsensusNode`, et les poids de Metropolis sont calculés localement par la même fonction (`local_weights`) dans les deux moteurs. Sur 120 itérations d'un créneau réel (08:45, P_sous dépassé), les prix MQTT sont **identiques au bit près** à ceux du moteur en mémoire, sur l'anneau et sur le graphe complet. Conséquence : les expériences de l'étape 6 peuvent utiliser le moteur en mémoire. Seul le temps de communication diffère.
- **Latence.** Une première version mettait environ 165 ms par itération. Deux causes : l'algorithme de Nagle combiné aux ACK retardés (≈ 40 ms par saut), et un arrêt séquentiel des boucles réseau de paho (jusqu'à 1 s par client). Corrections : `TCP_NODELAY` côté client, `set_tcp_nodelay true` côté broker, et déconnexion avant `loop_stop`. Résultat : **18 ms par itération** et 0,24 s de délai fixe (18 nœuds, anneau, broker local). Mosquitto n'accepte pas de commentaire en fin de ligne de configuration : cette erreur a fait échouer un démarrage.
- **Condition de course trouvée par le test d'intégration.** Le moniteur fixait `stop_at` à partir de la dernière itération complète qu'il avait observée. Les nœuds ayant avancé entre-temps, un nœud finissait une itération plus loin que les autres (389 contre 390). Correction : `stop_at` = itération la plus avancée observée + 5, et une vérification toutes les 10 ms. Le test passe sur 3 exécutions consécutives.
- **Détection de panne.** En protocole synchrone, une panne bloque de proche en proche tous les nœuds : au bout d'un délai, *tous* paraissent silencieux. La règle retenue désigne comme fautif le ou les nœuds dont la dernière itération est la plus ancienne, à condition qu'elle soit en retard sur le nœud le plus avancé. Un seuil en nombre d'itérations aurait donné de fausses alertes sur l'anneau, où l'écart naturel entre nœuds atteint le diamètre du graphe.

### Démonstration : lundi complet, S3 sur Mosquitto avec authentification et ACL (graine 0, maillage)

| Mesure | MQTT | En mémoire |
|---|---|---|
| Bien-être | 153 908,15 | 153 914,12 |
| Pic d'import (kW) | 15,0 | 15,0 |
| Créneaux > P_sous | 14 | 14 |
| Degrés-heures d'inconfort | 21,62 | 21,60 |
| VE non servi (kWh) | 0 | 0 |
| SOC batterie (début → fin) | 0,5 → 0,5 | 0,5 → 0,5 |
| Créneaux convergés | 94 (arrêt par le moniteur) | 94 (critère durable) |
| Itérations (médiane) | 109 | 87 |
| Temps total | 601 s | quelques secondes |

**Lecture.** L'écart de bien-être vient seulement du critère d'arrêt. En mémoire, le critère connaît l'allocation optimale p\*, ce qui sert uniquement à la mesure. Le moniteur MQTT ne connaît que la dispersion des prix et l'excès, et il attend 50 itérations stables plus une marge de 5. Il s'arrête donc plus tard, d'où la médiane de 109 contre 87.

Les 7 créneaux marqués « disjoncteur » en S3 dans les deux moteurs correspondent à deux situations :
- les 2 créneaux où le plafond est actif et où la négociation n'a pas convergé ;
- des créneaux où l'équilibre n'est atteint qu'à la tolérance près (1 % de P_max), l'excédent résiduel étant écrêté par la protection.

À préciser dans l'article : « disjoncteur » désigne ici cette protection, pas un échec de S3.

## 2026-11-13 21:35 : calibrage (avant toute comparaison, critère unique de HYPOTHESES.md)

**Critère pré-enregistré** : le dépassement de P_sous doit survenir en pointe, en S1.

**Valeurs actuelles** : P_sous = 12 kW, P_max = 15 kW. En S1, P_sous est dépassée sur 15 créneaux le lundi (7 h–10 h, 15 h) et sur 10 créneaux le mardi (7 h–9 h). **Le critère est rempli : aucune valeur n'est modifiée.**

**Observation déclarée avant les expériences.** Les agents décident d'après l'emploi du temps lu dans la base, pas d'après l'occupation réelle. Les 10 graines d'occupation ne modifient donc pas les instances de décision de S1, S2 et S4. Elles ne changent que la **mesure** de l'inconfort réel (H3) et de l'équité (H4). Pour H1, la variabilité vient des deux journées et des créneaux de pointe, pas des graines : nous le dirons ainsi dans l'article.

**Plan d'exécution fixé avant les calculs** (scripts dans `experiments/`) :

| Exp. | Hypothèses | Contenu |
|---|---|---|
| E1 | H1, H1′, H1-cert | Mêmes instances, prises sur la trajectoire S4 des deux journées : S1, S2 (20 ordres, pire équilibre) et S4 sur chaque créneau |
| E2 | H2a | Problèmes du bâtiment répliqués pour N = 12, 24 et 48 nœuds. Les capacités P_max, P_sous et L sont mises à l'échelle (N−1)/17 pour conserver le taux de congestion. Trois topologies, maillages tirés avec 10 graines |
| E3 | H2b, H2c | N = 18 (le bâtiment), pertes de 0 % et 10 %, modes « valeur périmée » et « attente », 10 graines de pertes |
| E4 | H3, H3-abl | Boucle fermée S3 (maillage), quatre variantes d'ablation, 2 jours × 10 graines d'occupation |
| E5 | H4 | Indice de Jain de S3 sur les salles réellement occupées, mêmes exécutions que E4 |

## 2026-11-13 : campagne E1–E5 (voir RESULTATS.md)

- **Arrêt de la première exécution.** `price_of_anarchy` a refusé un rapport dont le dénominateur W(S2) est ≤ 0 (3 créneaux du matin). Ces créneaux sont enregistrés comme « PoA non défini » ; la médiane de H1 est calculée sur les créneaux définis et le nombre d'exclusions est publié. Aucun seuil n'a été changé.
- **Moteur de consensus vectorisé** (`smas/consensus_fast.py`). Il est validé contre le moteur de référence : prix à 10⁻⁹ près, mêmes itérations de convergence durable, mêmes trajectoires avec pertes (même ordre de tirages). La chaîne de validation est donc complète : MQTT = référence (au bit près), et référence = vectorisé (10⁻⁹). Il est 5 fois plus rapide.
- **Analyses a posteriori** (`experiments/posthoc.py`), étiquetées exploratoires dans tous les documents :
  - (A) l'inefficacité de S2 vient de la sélection d'équilibre sous plafond partagé ;
  - (B) l'inconfort de la base de connaissances est concentré dans la première heure d'occupation (décision myope).
- **Macros LaTeX.** La première version produisait 126 noms de commandes contenant des chiffres, invalides en LaTeX. Les chiffres sont maintenant écrits en lettres, et les macros compilent sous `pdflatex`.

## Étape 7 — Article IEEE (2026-11-13)
- `paper/main.tex` (IEEEtran conference, 8 pages), `paper/numbers.tex` généré par `experiments/paper_numbers.py` : aucun chiffre saisi à la main.
- Compilation : `cd paper && pdflatex main && bibtex main && pdflatex main && pdflatex main`.
- Les champs `todo` de `refs.bib` (ignorés par BibTeX) listent les métadonnées à compléter depuis les pages éditeur.
- À compléter par le groupe : auteurs, affiliation, URL du dépôt (`\RepoURL`).

## Revue de l'étape 4 (2026-11-16)
Trois défauts signalés en revue, tous confirmés et corrigés :
1. **Formule du diagramme de classes et du README de conception** : `clip(a0 − π/(2wβ²))` était faux. Remplacé par `clip((ref − a0)/β − π/(2wβ²), p_min, p_max)`, conforme à `smas/utility.py` et à l'article. Le test `test_diagram_formula_matches_code` compare la forme fermée au code sur 200 tirages.
2. **Noms d'actionneurs** : l'ontologie générait `actionneur/hvac` et `actionneur/recharge`, hors grammaire. La borne `ev-charger-1` violait aussi la règle des segments alphanumériques. Ontologie alignée sur la grammaire (`chauffage`, `eclairage`, `borne`, segment `evcharger1`), base régénérée, cache Pellet recalculé. Le test `test_actuator_topics_follow_mqtt_grammar` valide chaque topic de la base contre `TOPIC_RE`. Aucun résultat expérimental n'en dépend.
3. **Types non déclarés** : 10 types (ActuatorState, Allocation, ComfortParams, Command, Contract, EVDemand, MessageType, Observation, RunResult, UtilityParams). Déclarés en value objects `<<dataType>>` sous les noms du code (Allocation → OptimumResult, Contract → BuildingLimits, RunResult → DayResult, UtilityParams → ComfortParams). MessageType, CommandMode et ActuatorKind deviennent des énumérations calquées sur `message.schema.json` et la grammaire. Contrôle statique `design/uml/check_classes.py`, intégré aux tests ; il rejette bien l'ancienne version.
