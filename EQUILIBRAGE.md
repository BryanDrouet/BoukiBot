# Équilibrage économique BoukiBot

Modèle par défaut calé sur la vraie vie, à valider par les gérants.
Le code correspondant est dans `equilibrage.py` et les valeurs par
défaut dans `database/__init__.py` (`VARIABLES_DEFAUT`).

## Référence

Salaire médian net du secteur privé en 2025, en équivalent temps
plein : **2 238 € par mois** (Insee Première n° 2132, paru le
22/10/2026 — https://www.insee.fr/fr/statistiques/9087193). Salaire
moyen net : 2 797 € ; 9e décile : 4 441 €.

Échelle : **1 unité de monnaie ≈ 1 €**. Un joueur actif régulier
(environ 3 connexions par jour, `/work` à chaque fois, salaire de
rôle récolté chaque jour) gagne environ **80 par jour, soit
2 400 par mois** : autour du médian français, sous la moyenne.

## Principes

- Gains de travail en **montants absolus**, jamais en pourcentage du
  solde (un pourcentage enrichirait les riches de plus en plus).
- Pertes en pourcentage **plafonnées en valeur absolue et au cash
  disponible** : le cash ne descend jamais sous zéro, plus de dette
  spirale. (Avant, la perte était en plus débitée deux fois dans
  slut/crime/adventure : c'est ce qui créait des soldes négatifs.)
- Crime/aventure/travail de nuit : espérance ≈ 0 au solde médian,
  gains et pertes bornés en absolu.
- Jeux : mise bornée (5 à 100), espérance négative (−2,7 % à la
  roulette) : un puits d'argent, pas un revenu.
- Puits d'argent : jeux, pertes d'activités, items de boutique sans
  vendeur (la monnaie dépensée disparaît ; avec vendeur, elle est
  transférée).

## Valeurs par défaut des activités

| Activité | Délai | Réussite | Gain | Perte max |
|---|---|---|---|---|
| `/work` | 4 h | 100 % | 12 à 18 (moy. 15) | — |
| Travail de nuit (`slut`) | 4 h | 55 % | 15 à 35 | 30 (1 à 3 % plafonné) |
| `/crime` | 6 h | 40 % | 60 à 120 | 60 (4 à 8 % plafonné) |
| `/adventure` | 6 h | 50 % | 25 à 65 | 45 (3 à 6 % plafonné) |
| `/rob` | 6 h, 3/sem. | 40 % | 5 à 10 % du cash de la victime, plafonné à 60 | 60 |
| Blackjack / roulette | — | — | mise 5 à 100 | mise |

`/work` 3 fois par jour = 45/jour (1 350/mois, de l'ordre du Smic
net à lui seul) ; maximum théorique 6 fois par jour = 90/jour.

## Salaires de rôle quotidiens conseillés

Récoltés une fois par jour (`/salaire recolter`), cumulables. Ils
complètent `/work` (45/jour pour un actif régulier) :

| Rôle type | Salaire/jour | Total avec /work | Par mois |
|---|---|---|---|
| Apprenti / temps partiel | 20 | 65 | 1 950 |
| Mine de surface, tri, débutant | 28 | 73 | 2 190 |
| Employé/ouvrier qualifié (médian) | 35 | 80 | 2 400 |
| Mineur de fond | 45 | 90 | 2 700 |
| Chef d'équipe / technicien | 55 | 100 | 3 000 |
| Cadre / ingénieur des mines | 75 | 120 | 3 600 |
| Président / dirigeant (plafond) | 100 | 145 | 4 350 |

Écarts justifiés comme dans la vraie vie : le mineur de fond gagne
plus que l'employé de surface (pénibilité, risque, horaires :
+29 % sur le salaire de rôle), le cadre/ingénieur davantage
(qualification, responsabilité), mais le plus haut total reste sous
le 9e décile français (4 441 €). Une mine peu rentable ou de
surface paie moins qu'une mine de fond confirmée : c'est le rôle
qui porte la différence, réglable par les gérants.

## Prix de boutique conseillés

Consommable 2 à 15, service 20 à 80, objet durable 100 à 500,
prestige 1 000 à 2 500 (≈ 0,5 à 1 mois de salaire médian).

## Simulation (joueur actif régulier)

Avant = anciens défauts du code (`/work` toutes les 10 min,
50 à 200, moyenne 125). Après = modèle ci-dessus, rôle médian.

| Profil | Avant / 7 j | Avant / 30 j | Après / 7 j | Après / 30 j |
|---|---|---|---|---|
| 3 `/work` par jour (+ salaire après) | 2 625 | 11 250 | 560 | 2 400 |
| Farming 12 `/work` par jour | 10 500 | 45 000 | impossible (délai 4 h) | — |
| Maximum théorique | 126 000 | 540 000 | 875 | 3 750 |

Anciennes espérances par utilisation à solde 2 238 (perte doublée
incluse) : travail de nuit +24, crime −511, aventure −279 — d'où
des dettes impossibles à remonter. Nouvelles : ≈ 0, pertes max
30/60/45.

## Dettes existantes (à valider, non appliqué)

Un joueur à −200 000 mettrait 533 jours à remonter avec l'ancien
`/work` (3 clics/jour) et **2 500 jours (≈ 6,8 ans)** avec le
nouveau modèle sans traitement : impossible. Proposition, à
valider par Bryan avant toute application aux données :

1. **Remise à zéro des soldes négatifs** (recommandé) : ces dettes
   viennent des pertes en pourcentage et de la double soustraction,
   pas d'emprunts réels. Le joueur repart à 0 et reconstitue un
   mois de salaire médian en ≈ 28 jours d'activité régulière.
2. Alternative : plafonner la dette à −500, remboursable en
   ≈ 6 jours d'activité régulière.
3. Dans les deux cas : opération unique, annoncée, soldes positifs
   inchangés.

## Application sur un serveur déjà réglé (ex. Boukistan)

Le code ne change que les défauts des nouveaux serveurs et des
serveurs encore exactement sur un ancien défaut (migration par
signature). Un serveur réglé à la main garde ses valeurs : pour
appliquer le modèle, les gérants saisissent dans le dashboard
(onglet économie/modules) les valeurs du tableau « activités »
ci-dessus, et dans l'onglet salaires les montants de la grille
pour chaque rôle. Les soldes existants ne sont pas touchés.
