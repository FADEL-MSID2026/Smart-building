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
