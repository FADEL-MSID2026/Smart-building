# Hypothèses réfutables (pré-enregistrées)

**Rédigées le 2026-11-13 à 15:39 UTC (heure du commit qui l’introduit), avant toute exécution du simulateur de ce dépôt** (guide, §19).

Ce fichier ne se modifie pas après les calculs. Les résultats seront comparés à ces énoncés tels qu'ils sont écrits. Une révision éventuelle s'ajoute en bas, datée et justifiée, sans remplacer la version d'origine.

## Ce qui a déjà été vu avant cette rédaction (transparence)

1. **Un prototype à une seule période** (document « Modélisation », section 7, le 2026-11-13).
   - Paramètres arbitraires, une seule graine.
   - Résultats : PoA = 1,010, perte normalisée = 0,24 ; le consensus converge en 291, 179 et 181 itérations (anneau, maillage, complet) avec γ₀ = 0,1, et entre en cycle limite avec γ₀ = 0,3.
   - Conséquence : l'hypothèse H1′ a été **ajoutée après** ce prototype. H1 est conservée telle qu'elle figure dans la fiche du 2026-11-12.
2. **Des résultats exploratoires d'un modèle antérieur** (dépôt `smart-building-sma`, 2026-11-12).
   - Ce modèle utilisait un prix de congestion c(P) = c₀ + βP, et non le modèle actuel.
   - Il donnait un PoA d'environ 1,0003. Sans perte de messages, il ne montrait aucun effet de topologie. La base de connaissances y augmentait l'inconfort quand l'horizon de pré-chauffage était trop court.
   - Ces chiffres ne portent pas sur le modèle de ce dépôt. Ils ont toutefois été vus et ont pu orienter les choix ; nous le déclarons.

## Cadre commun

- **Bâtiment.** Il est décrit par `kb/data/campus.json` : 8 salles (HVAC et éclairage), 1 borne de recharge, PV et batterie. Les créneaux durent 15 min, sur les journées de la base (Mon, Tue).
- **Calibrage.** P_sous et P_max sont choisis **avant les comparaisons**, pour que le dépassement de P_sous survienne en pointe. La valeur retenue est journalisée dans `docs/journal.md`, avec ce critère et rien d'autre.
- **Graines.** 10 graines d'occupation réelle (perturbation de l'emploi du temps) sont utilisées pour chaque comparaison.
- **Instances identiques.** S1, S2 et S4 sont comparés sur **les mêmes instances** : même état thermique initial à chaque créneau, état pris sur la trajectoire de S4. Raison : les décisions sont myopes, et des trajectoires différentes rendraient la borne W(S4) ≥ W(S2) invérifiable (journal du modèle antérieur, signal 2).

## Mesures (définies avant les résultats)

- **Bien-être.** W = Σᵢ (100 − wᵢ·Dᵢ) − C_grid(s). Le tarif interne et la part de facture sont des **transferts** : ils n'entrent pas dans W.
- **PoA** = W(S4)/W(S2), pour le pire équilibre trouvé sur 20 ordres de jeu.
- **Perte normalisée** = [W(S4) − W(S2)] / [W(S4) − W(S1)]. Elle est définie seulement si W(S4) − W(S1) > 10⁻⁶.
- **Créneaux de pointe** : ceux où, en S1, la puissance importée dépasse P_sous.
- **Convergence durable de S3.** max|πᵢ − π*|/π* ≤ 1 % et |Σℓ| ≤ 1 % de P_max, maintenus pendant les 50 itérations suivantes. On rapporte la médiane, la première entrée dans la tolérance et le nombre de cas plafonnés à K_max = 3000.
- **Inconfort réel** : degrés-heures sous la consigne d'occupation, sur les créneaux **réellement** occupés.
- **Équité** : indice de Jain sur rᵢ = pᵢ / pᵢ*(c) pour les salles réellement occupées. Les salles dont la demande est nulle sont exclues.

## Hypothèses

| # | Énoncé | Réfutée si… |
|---|---|---|
| **H1** (fiche, 2026-11-12) | Sur les créneaux de pointe, PoA ≥ 1,05. | La médiane sur les créneaux de pointe et les graines est < 1,05. |
| **H1′** (ajoutée après le prototype, voir plus haut) | Sur les créneaux de pointe, la perte normalisée médiane est ≥ 0,10. | Elle est < 0,10. |
| **H1-cert** (contrôle, non une hypothèse de recherche) | Chaque profil S2 publié est un équilibre : gain de meilleure déviation exacte ≤ 10⁻⁶ ; et W(S4) ≥ W(S2) − 10⁻⁶ sur chaque instance. | Une seule violation invalide S2 tant qu'elle n'est pas expliquée. |
| **H2a** | Sans perte de messages, la médiane d'itérations jusqu'à la convergence durable suit l'ordre complet < maillage < anneau, pour N = 12, 24 et 48. | L'ordre n'est pas respecté pour au moins une valeur de N. |
| **H2b** | Avec 10 % de pertes, sans mécanisme correctif, la part de créneaux convergeant durablement baisse d'au moins 20 points par rapport à 0 % de pertes, sur chaque topologie. | La baisse est < 20 points sur au moins une topologie. |
| **H2c** | Avec 10 % de pertes et le mécanisme d'attente (aucune valeur périmée réutilisée, voir `design/mqtt/mqtt_spec.md` §5), l'erreur finale sur π reste ≤ 1 %. | Erreur médiane > 1 %. |
| **H3** | À P_max égal, la base de connaissances complète réduit d'au moins 10 % le pic de puissance importée **et** les degrés-heures d'inconfort réel, par rapport à des poids et consignes fixes. | Gain < 10 % sur au moins l'un des deux critères. |
| **H3-abl** | Dans l'ablation (aucune / occupation seule / tarifs seuls / complète), l'occupation apporte la majeure partie du gain en inconfort. | Le gain en inconfort de « occupation seule » est inférieur à celui de « tarifs seuls ». |
| **H4** (extension) | En S3, l'indice de Jain des salles occupées est ≥ 0,9 en médiane. | Il est < 0,9. |

## Ce qui ne sera pas fait (pour éviter le *p-hacking*)

- Aucun paramètre ne sera ajusté après avoir vu les résultats des comparaisons. Les seules exceptions sont les corrections de bogues, journalisées avec le commit correspondant.
- Les seuils ci-dessus ne seront pas modifiés. Une hypothèse réfutée sera rapportée comme réfutée.

---

## Révision R1 (2026-11-13, avant toute comparaison entre scénarios ou topologies)

**Ce qui change.** La définition de la *convergence durable* de S3. Les seuils de H2a, H2b et H2c ne changent pas.

**Définition d'origine** (conservée ci-dessus) : max|πᵢ − π*|/π* ≤ 1 % et |Σℓ| ≤ 1 % de P_max.

**Définition révisée** : Σᵢ|pᵢ − pᵢ*| ≤ 1 % de max(P*, 1 kW), où p* est l'allocation de S4, **et** l'équilibre est atteint, c'est-à-dire :

- soit |Σℓ| ≤ 1 % de P_max ;
- soit Σℓ < 0 avec un prix nul (surplus local inutilisé, complémentarité KKT).

Le tout est maintenu pendant 50 itérations.

**Pourquoi.** Le prix d'équilibre **n'est pas unique** quand personne ne veut consommer sur une plage de prix (soirée, salles vides) : tout prix de [0, c] est alors optimal pour la même allocation. Le critère sur le prix déclarait donc « non convergés » des créneaux où l'allocation optimale était atteinte. Ce défaut a été trouvé en vérifiant le code sur une journée (lundi, graine 0 ; `docs/journal.md`). Le critère révisé porte sur l'allocation, qui est unique (utilités strictement concaves). L'erreur de prix reste rapportée à titre descriptif.

**Ce qui a été vu avant cette révision** (déclaré) : sur cette journée de vérification, 94 créneaux sur 96 convergent durablement sur chaque topologie. Les médianes sont de 236 itérations (anneau), 38 (maillage) et 32 (complet), pour N = 18 nœuds et sans perte. Ces chiffres ne sont pas des résultats de H2a : une seule journée, une seule graine, une seule taille. Ils restent néanmoins connus des auteurs au moment des expériences.

**Corrections de modèle associées** (bogues ou incohérences de modèle, pas des ajustements aux résultats) :

1. **S2.** La facture partagée est le coût **incrémental** causé par les consommateurs, Bill(P) − Bill(0), au lieu de Bill(P). Sinon, la nuit, le premier watt consommé héritait de toute la charge de la batterie, et le test de déviation trouvait des profils non certifiés (gain de 4,86).
2. **S3.** Les prix sont projetés sur π ≥ 0 (faisabilité duale). Sans cette projection, les prix devenaient négatifs en cas de surplus PV ou batterie.
