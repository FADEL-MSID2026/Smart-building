# Résultats (étape 6)

Campagne exécutée le 2026-11-13, après le pré-enregistrement (`HYPOTHESES.md`, révision R1) et le calibrage. Le plan d'expériences a été fixé dans `docs/journal.md` avant tout calcul.

- **Reproduire** : `python experiments/run_experiments.py`, puis `python experiments/posthoc.py`, puis `python experiments/figures.py` (environ 4 min sur 2 cœurs).
- **Sources des chiffres** : tous les nombres ci-dessous viennent de `results/summary.json` et `results/posthoc.json`. Pour l'article, ils sont disponibles en macros dans `results/macros.tex` : aucun chiffre n'est tapé à la main.

## Verdicts

| Hyp. | Énoncé (résumé) | Résultat | Verdict |
|---|---|---|---|
| H1 | PoA médian ≥ 1,05 en pointe | **1,281** (24 créneaux de pointe sur 27 ; 3 exclus car W(S2) ≤ 0) | **soutenue** |
| H1′ | Perte normalisée médiane ≥ 0,10 en pointe | **3,52** (27 créneaux) | **soutenue**, voir la réserve ci-dessous |
| H1-cert | S2 certifié et W(S4) ≥ W(S2) | Gain de déviation max 1,1·10⁻¹¹ ; 0 violation sur 192 créneaux | **contrôle OK** |
| H2a | Itérations : complet < maillage < anneau, pour N = 12, 24 et 48 | N = 24 et 48 : ordre respecté. **N = 12 : maillage 55 < complet 58** | **réfutée** |
| H2b | Avec 10 % de pertes et valeurs périmées, chute ≥ 20 points | −62 (anneau), −62 (maillage), −68 points (complet) | **soutenue** |
| H2c | Avec 10 % de pertes et attente, erreur sur π ≤ 1 % | Médianes de 0,25 %, 0,002 % et 0,0004 % | **soutenue**, mais vraie par construction |
| H3 | La base de connaissances réduit d'au moins 10 % le pic **et** l'inconfort | Pic identique (15 kW) ; inconfort **×4,3** (5,8 → 25,1 degrés-heures/jour) | **réfutée** |
| H3-abl | L'occupation apporte la majeure partie du gain en inconfort | L'occupation **augmente** l'inconfort (+19,9 DH) ; le tarif ne change presque rien (+0,2) | **réfutée** |
| H4 | Indice de Jain médian ≥ 0,9 en S3 | **0,986** (min 0,73 ; 20 couples jour × graine) | **soutenue** |

**Bilan : 4 hypothèses soutenues, 3 réfutées, et le contrôle de certification est passé.**

## Lecture

### Q1 : égoïsme ou coopération (figure `fig_h1_equilibrium_selection`)

- **Le PoA brut** vaut 1,28 en médiane, mais il atteint **26** sur un créneau. Sur 3 créneaux, il n'est même pas défini, car W(S2) ≤ 0 : le matin, l'inconfort pondéré dépasse la constante de 100 par agent de l'énoncé. **La forme en rapport du PoA est fragile ici.** La perte normalisée, invariante aux constantes, est la métrique à mettre en avant.
- **Réserve sur H1′, issue d'une analyse a posteriori (exploratoire).** Sur les 25 créneaux de pointe où le plafond est actif, 88 % ont **plusieurs équilibres**.
  - Le **pire** équilibre (sur 20 ordres de jeu) a une perte médiane de 3,58 et fait moins bien que S1 dans 72 % des cas.
  - Le **meilleur** équilibre a une perte médiane de **0,09**, sous le seuil de 0,10, et ne fait jamais moins bien que S1.

  L'inefficacité observée vient donc surtout de **la sélection de l'équilibre sous un plafond partagé** : les premiers à jouer prennent la capacité. Elle vient beaucoup moins du partage de la facture. H1′ est soutenue telle qu'elle a été pré-enregistrée (sur le *pire* équilibre). L'article doit présenter cette nuance.

### Q2 : convergence et topologie (figures `fig_h2a_topology_scaling` et `fig_h2b_message_loss`)

- **L'anneau ne passe pas à l'échelle.** Il faut 116, puis 353 itérations, et à N = 48, 117 créneaux sur 192 n'ont pas convergé en 3 000 itérations. Le maillage reste stable (55 → 85) et le graphe complet s'améliore (58 → 31).
- **H2a tombe à N = 12** : avec un degré moyen de 4 sur 12 nœuds, le maillage est presque aussi dense que le graphe complet, et l'écart (55 contre 58) est dans le bruit. L'ordre strict pré-enregistré n'est pas respecté : nous rapportons H2a comme réfutée.
- **Pertes de messages.**
  - Réutiliser la dernière valeur reçue casse l'invariant Σz = Σℓ. Seuls 31 à 37 % des créneaux convergent alors durablement, contre 99 %, avec un déséquilibre résiduel médian de 0,4 à 0,8 kW.
  - Le mode « attente » (QoS 1, aucune valeur périmée) suit **exactement** la trajectoire sans perte. C'est démontré au bit près entre le runtime MQTT et le moteur de référence. H2c est donc vraie par construction. Le coût réel se mesure en **rondes de communication** : ×2,3 (anneau), ×2,6 (maillage), ×3,2 (complet).

### Q3 : apport de la base de connaissances (figure `fig_h3_knowledge_ablation`)

- **Le pic ne bouge pas** (15 kW dans toutes les variantes). Le plafond est atteint à 7 h dans tous les cas, quand toutes les salles démarrent en même temps.
- **La base de connaissances réduit l'énergie importée de 60 %** (225 → 90 kWh/jour), un gain qui n'était pas une hypothèse. Elle **multiplie en revanche l'inconfort réel par 4,3**.
- **Analyse a posteriori (exploratoire).** 82 % de cet inconfort survient dans **la première heure d'occupation réelle** (20,7 DH contre 2,9 sans connaissance). Le reste de la journée est comparable (4,5 contre 2,9). Des décisions **myopes**, à une période, ne peuvent pas préchauffer à temps une salle en consigne réduite, surtout à 7 h sous le plafond. C'est cohérent avec le signal déjà observé sur le modèle antérieur (déclaré dans `HYPOTHESES.md`).
- **Conséquence pour l'article** : la limite vient de la myopie de la décision, pas de la base de connaissances elle-même. La perspective naturelle est un horizon de prédiction (MPC ou apprentissage par renforcement multi-agent), qui est une piste de conclusion déjà prévue par l'énoncé.

### Q4 : équité

Le consensus répartit la puissance de façon très équitable entre les salles occupées : indice de Jain médian de 0,986. Le minimum (0,73) se produit sur les créneaux de pointe, où le plafond impose des réductions inégales selon la sensibilité thermique des salles.

## Limites à écrire dans l'article

1. **Valeurs illustratives.** Les paramètres du bâtiment sont des ordres de grandeur, pas des mesures. Il n'y a que deux journées d'hiver.
2. **Les graines ne font pas varier les décisions.** Les agents décident d'après l'emploi du temps : les 10 graines d'occupation ne changent que la mesure de l'inconfort et de l'équité. La variabilité de Q1 vient des créneaux et des journées.
3. **Passage à l'échelle par réplication.** E2 réplique les agents du bâtiment et met les capacités à l'échelle. Ce n'est pas un bâtiment plus grand.
4. **Décision myope**, à une seule période : c'est la cause probable de la réfutation de H3.
5. **Révision R1.** La définition de la convergence a été révisée avant les comparaisons. Les deux définitions sont déclarées.
6. **Trois créneaux sans PoA** : ils ont été exclus du calcul du rapport, et nous l'avons déclaré.
