"""Dossier des données persistantes, séparé du code.

Historiquement les données vivaient dans database/, qui est aussi le
package Python de l'économie (database/__init__.py). En production le
volume Docker boukibot-db était monté sur /app/database : il masquait
donc le code de l'image, et database/__init__.py restait figé à la
version présente dans le volume lors de sa création. Résultat :
set_current_guild/set_current_currency absents ou anciens en
production, dashboard « base illisible » à l'ouverture des serveurs
alors que les fichiers de données étaient sains.

Correctif : les données vivent dans BOUKIBOT_DATA_DIR (en production
/app/donnees, là où le volume est monté ; les fichiers du volume sont
déjà à sa racine, aucune migration ni perte). Sans la variable, repli
local historique database/ pour le développement.
"""
import os

_BASE = os.path.dirname(os.path.abspath(__file__))


def dossier_donnees():
    """Dossier contenant database.json, guilds/, users.json, etc."""
    env = os.environ.get("BOUKIBOT_DATA_DIR", "").strip()
    if env:
        return os.path.abspath(env)
    return os.path.join(_BASE, "database")


def chemin_donnees(*parties):
    return os.path.join(dossier_donnees(), *parties)
