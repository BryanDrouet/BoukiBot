"""Lecture/écriture JSON sans écrasement silencieux des fichiers corrompus.

Avant : un fichier JSON illisible (config, choix MP, état des logs,
sessions…) était lu comme « vide », puis la première écriture écrasait
définitivement le contenu corrompu, sans sauvegarde ni alerte.

Maintenant : à la lecture d'un fichier présent mais illisible, il est
mis en quarantaine sous ``<nom>.corrompu-<horodatage>.bak`` (jamais
écrasé, permissions 600) et un avertissement est journalisé ; la
lecture repart ensuite sur la valeur par défaut. L'écriture reste
atomique (temporaire + os.replace, fsync, permissions 600).
"""
import json
import logging
import os
import tempfile
import time

logger = logging.getLogger("boukibot.json")
try:
    import anonymisation as _anonymisation
    _anonymisation.installer_filtre_logs(logger)
except Exception:
    pass


def _quarantaine(chemin):
    """Renomme le fichier corrompu en sauvegarde horodatée.

    Retourne le chemin de sauvegarde, ou None si le renommage échoue
    (dans ce cas l'appelant ne doit pas écraser le fichier)."""
    base = f"{chemin}.corrompu-{time.strftime('%Y%m%d-%H%M%S')}"
    candidat = base + ".bak"
    compteur = 1
    while os.path.exists(candidat):
        compteur += 1
        candidat = f"{base}-{compteur}.bak"
    try:
        os.replace(chemin, candidat)
        try:
            os.chmod(candidat, 0o600)
        except OSError:
            pass
        return candidat
    except OSError:
        return None


def charger_json(chemin, defaut=None):
    """Lit un JSON ; absent → défaut, corrompu → quarantaine + défaut.

    Un contenu valide mais du mauvais type est rendu tel quel :
    c'est à l'appelant de valider la forme.
    """
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            data = json.load(f)
        # JSON valide mais mauvais type (liste au lieu d'objet…) :
        # même traitement qu'un fichier corrompu, pas d'écrasement.
        if defaut is not None and not isinstance(data, type(defaut)):
            raise ValueError("type inattendu")
        return data
    except FileNotFoundError:
        return defaut
    except (ValueError, UnicodeDecodeError, OSError):
        sauvegarde = _quarantaine(chemin)
        if sauvegarde:
            logger.warning(
                "Fichier JSON corrompu mis en quarantaine : %s "
                "(sauvegarde %s), repart sur les valeurs par défaut.",
                chemin, sauvegarde)
        else:
            logger.warning(
                "Fichier JSON corrompu illisible et non déplaçable : "
                "%s, repart sur les valeurs par défaut sans l'écraser "
                "tant qu'il n'a pas été déplacé.", chemin)
        return defaut


def ecrire_json(chemin, data, indent=2):
    """Écriture atomique, permissions 600, fsync avant remplacement."""
    dossier = os.path.dirname(chemin) or "."
    os.makedirs(dossier, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dossier, prefix=".json-",
                               suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, chemin)
        try:
            os.chmod(chemin, 0o600)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
