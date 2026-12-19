"""Validation stricte des variables numériques des modules d'activité.

Source unique pour la commande /admin module-regler et le dashboard :
avant, la commande stockait la valeur en chaîne (« 60 ») sans bornes,
et le dashboard acceptait jusqu'à 1 milliard pour n'importe quelle
variable, y compris un délai ou un pourcentage.
"""
import math

# Libellés grand public (mêmes mots que le dashboard) : les erreurs
# ne montrent jamais le nom technique de la variable.
LIBELLES = {
    "delay": "Le délai entre deux utilisations (en minutes)",
    "proba": "La chance de réussite (en %)",
    "min_revenue": "Le gain minimum",
    "max_revenue": "Le gain maximum",
    "min_gain_amount_percentage": "Le gain minimum (en % du cash de la victime)",
    "max_gain_amount_percentage": "Le gain maximum (en % du cash de la victime)",
    "min_lose_amount_percentage": "La perte minimum en cas d'échec (en %)",
    "max_lose_amount_percentage": "La perte maximum en cas d'échec (en %)",
}

# variable -> (minimum, maximum)
BORNES = {
    "delay": (0, 10080),  # minutes : une semaine maximum
    "proba": (0, 100),
    "min_revenue": (0, 10 ** 9),
    "max_revenue": (0, 10 ** 9),
    "min_lose_amount_percentage": (0, 1000),
    "max_lose_amount_percentage": (0, 1000),
    "min_gain_amount_percentage": (0, 1000),
    "max_gain_amount_percentage": (0, 1000),
}

_PAIRES = (("min_revenue", "max_revenue"),
           ("min_lose_amount_percentage", "max_lose_amount_percentage"),
           ("min_gain_amount_percentage", "max_gain_amount_percentage"))


def valider_variable(variable, valeur, module=None):
    """(valeur normalisée int, erreur|None).

    Refuse les booléens, les chaînes non numériques, les flottants
    non entiers, NaN/infini et toute valeur hors bornes. Si ``module``
    (dict des variables actuelles) est fourni, vérifie aussi la
    cohérence min <= max avec la nouvelle valeur.
    """
    if variable not in BORNES:
        return None, ("Ce réglage n'existe pas pour cette activité, "
                      "choisis-en un dans la liste.")
    if isinstance(valeur, bool):
        return None, "La valeur doit être un nombre entier."
    if isinstance(valeur, str):
        texte = valeur.strip().replace(",", ".")
        try:
            valeur = float(texte)
        except ValueError:
            return None, "La valeur doit être un nombre entier."
    if not isinstance(valeur, (int, float)) or not math.isfinite(valeur):
        return None, "La valeur doit être un nombre entier."
    if float(valeur) != int(valeur):
        return None, "La valeur doit être un nombre entier."
    valeur = int(valeur)
    minimum, maximum = BORNES[variable]
    if not minimum <= valeur <= maximum:
        return None, (f"{LIBELLES[variable]} doit être entre "
                      f"{minimum} et {maximum}.")
    if isinstance(module, dict):
        for bas, haut in _PAIRES:
            if variable not in (bas, haut):
                continue
            autre = module.get(haut if variable == bas else bas)
            try:
                autre = int(autre)
            except (TypeError, ValueError):
                continue
            if variable == bas and valeur > autre:
                return None, (f"{LIBELLES[bas]} ne peut pas dépasser "
                              f"{LIBELLES[haut].lower()} ({autre}).")
            if variable == haut and valeur < autre:
                return None, (f"{LIBELLES[haut]} ne peut pas être sous "
                              f"{LIBELLES[bas].lower()} ({autre}).")
    return valeur, None


def normaliser_variables(content):
    """Convertit en int les variables stockées en chaîne (ancien bug).

    Retourne True si quelque chose a changé. Les valeurs illisibles
    ou hors bornes sont laissées telles quelles : on ne détruit pas
    un réglage, la validation s'appliquera à la prochaine écriture.
    """
    if not isinstance(content, dict) or \
            not isinstance(content.get("variables"), list):
        return False
    change = False
    for module in content["variables"]:
        if not isinstance(module, dict):
            continue
        for variable in list(module):
            if variable in BORNES and isinstance(module[variable], str):
                valeur, erreur = valider_variable(
                    variable, module[variable])
                if not erreur:
                    module[variable] = valeur
                    change = True
    return change
