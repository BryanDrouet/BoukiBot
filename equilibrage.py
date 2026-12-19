"""Équilibrage économique par défaut, calé sur la vraie vie (France).

Référence : salaire médian net du secteur privé en 2025, en équivalent
temps plein : 2 238 € par mois (Insee Première n° 2132, paru le
22/10/2026, https://www.insee.fr/fr/statistiques/9087193). La moitié
des salariés gagne moins, l'autre moitié plus ; le salaire moyen net
est de 2 797 €, le 9e décile de 4 441 €.

Échelle retenue : 1 unité de monnaie du serveur ≈ 1 €. Un joueur
actif régulier (environ 3 connexions par jour, /work à chaque fois,
salaire de rôle récolté chaque jour) doit donc gagner de l'ordre de
75 à 90 par jour, soit 2 250 à 2 700 par mois : autour du médian,
sous la moyenne. Tous les gains sont en montants absolus, jamais en
pourcentage du solde (un pourcentage enrichirait les riches de plus
en plus). Les pertes en pourcentage sont plafonnées en valeur
absolue et au cash disponible : le cash ne descend jamais sous zéro,
il n'y a plus de dette spirale.
"""

# Salaire médian net mensuel (Insee, voir ci-dessus) et dérivés.
SALAIRE_MEDIAN_MENSUEL = 2238
SALAIRE_MOYEN_MENSUEL = 2797
REVENU_JOURNALIER_MEDIAN = SALAIRE_MEDIAN_MENSUEL / 30  # ≈ 74,6

# /work : petits boulots / heures complémentaires, montant absolu.
# Délai 4 h, gain moyen 15 : 3 fois par jour = 45/jour (1 350/mois,
# de l'ordre du Smic net à lui seul), maximum théorique 6 fois par
# jour = 90/jour si on joue jour et nuit.
WORK_DELAY_MINUTES = 240
WORK_MIN_REVENUE = 12
WORK_MAX_REVENUE = 18

# Salaires de rôle quotidiens conseillés (récoltés une fois par jour
# via /salaire recolter, cumulables si plusieurs rôles). Ils
# complètent /work : le total d'un actif régulier au rôle médian
# vaut 45 + 35 = 80/jour, soit 2 400/mois (≈ 107 % du médian).
# Les écarts suivent pénibilité, risque, qualification et
# responsabilité, comme dans la vraie vie : un mineur de fond est
# mieux payé qu'un employé de surface (prime de risque et de
# pénibilité), un cadre/ingénieur des mines davantage, sans jamais
# atteindre des multiples irréalistes (le plus haut reste sous le
# 9e décile français une fois /work ajouté : 100 + 45 = 145/jour,
# soit 4 350/mois < 4 441 €).
SALAIRES_ROLES_JOURNALIERS = {
    "apprenti_temps_partiel": 20,   # apprentissage / temps partiel
    "surface_tri_debutant": 28,     # mine de surface, tri, débutant
    "median_qualifie": 35,          # employé/ouvrier qualifié, médian
    "mineur_de_fond": 45,           # fond : pénibilité + risque (+29 %)
    "chef_equipe_technicien": 55,   # contremaître, technicien
    "cadre_ingenieur": 75,          # cadre, ingénieur des mines
    "dirigeant": 100,               # président / dirigeant, plafond
}

# Plafonds absolus des pertes (et du gain de vol) par activité.
# Une perte ne peut dépasser ni ce plafond, ni le cash en poche :
# plancher à zéro, jamais de dette créée par une activité.
PLAFONDS_PERTES = {
    "slut": 30,
    "crime": 60,
    "adventure": 45,
    "rob": 60,
}
PLAFOND_GAIN_ROB = 60

# Jeux d'argent : mise bornée en absolu. 100 ≈ 1,25 jour de revenu
# médian du jeu ; l'espérance reste négative (roulette -2,7 %,
# blackjack de l'ordre de -1 %) : les jeux sont un puits d'argent,
# pas une source de revenu.
MISE_MIN = 5
MISE_MAX = 100

# Échelle de prix boutique conseillée (1 unité ≈ 1 €) : les items
# sans vendeur détruisent la monnaie dépensée (puits), ceux avec
# vendeur la transfèrent.
PRIX_BOUTIQUE_CONSEILLES = {
    "consommable": (2, 15),      # café, repas, petit item
    "service": (20, 80),         # service, rôle temporaire court
    "objet_durable": (100, 500),  # badge, objet de collection
    "prestige": (1000, 2500),    # ≈ 0,5 à 1 mois de salaire médian
}


def perte_plafonnee(base, cash, pourcentage, plafond):
    """Perte en pourcentage, plafonnée en absolu et au cash.

    ``base`` est le montant auquel le pourcentage s'applique (solde
    total ou cash de la victime), ``cash`` le cash réellement
    disponible de celui qui perd. Le résultat est un entier >= 0,
    jamais supérieur au cash : le solde ne passe pas sous zéro.
    """
    brut = round(max(base, 0) * max(pourcentage, 0) / 100)
    return int(min(brut, plafond, max(cash, 0)))


def gain_plafonne(base, pourcentage, plafond):
    """Gain en pourcentage d'une base, plafonné en valeur absolue."""
    brut = round(max(base, 0) * max(pourcentage, 0) / 100)
    return int(min(brut, plafond))


def esperance_activite(proba, gain_moyen, perte_moyenne):
    """Espérance d'une activité à réussite binaire, par utilisation."""
    p = proba / 100
    return p * gain_moyen - (1 - p) * perte_moyenne
