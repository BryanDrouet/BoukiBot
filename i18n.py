"""Internationalisation centrale de BoukiBot.

Catalogues JSON dans ``locales/<code>.json``. Le français est la langue
source et le repli systématique. Une clé absente dans une langue ne casse
jamais un message : on sert le français, puis la clé elle-même.

Formats :
- ``traduire("cle", "en", nom="Ada")`` remplace ``{nom}``.
- Pluriels : valeur ``{"one": "...", "other": "..."}`` (et formes
  ``zero``/``two``/``few``/``many`` si la langue les utilise), choisie
  avec ``count=`` selon des règles CLDR simplifiées.
- ``traduire_texte(texte_fr, langue)`` traduit les messages historiques
  encore écrits en français dans le code, via les entrées ``phrase.*``
  des catalogues (correspondance exacte puis motifs ``{...}``), avec
  repli français. C'est le mécanisme de migration progressive : tout
  nouveau message doit utiliser une clé ``traduire(...)``.
"""
import json
import os
import re
import threading

BASE = os.path.dirname(os.path.abspath(__file__))
DOSSIER_LOCALES = os.path.join(BASE, "locales")
LANGUE_DEFAUT = "fr"

# code interne -> (nom natif, locale Discord, sens d'écriture)
LANGUES = {
    "fr": ("Français", "fr", "ltr"),
    "en": ("English", "en-US", "ltr"),
    "es": ("Español", "es-ES", "ltr"),
    "de": ("Deutsch", "de", "ltr"),
    "pt": ("Português", "pt-BR", "ltr"),
    "it": ("Italiano", "it", "ltr"),
    "nl": ("Nederlands", "nl", "ltr"),
    "pl": ("Polski", "pl", "ltr"),
    "ru": ("Русский", "ru", "ltr"),
    "ja": ("日本語", "ja", "ltr"),
    "ko": ("한국어", "ko", "ltr"),
    "zh": ("简体中文", "zh-CN", "ltr"),
    "ar": ("العربية", "ar", "rtl"),
}
CODES = tuple(LANGUES)
LOCALES_DISCORD = {infos[1]: code for code, infos in LANGUES.items()}
LOCALES_DISCORD.update({"en-GB": "en", "es-419": "es", "pt": "pt",
                        "zh-TW": "zh"})

_cache = {}
_verrou = threading.Lock()


def normaliser_langue(valeur):
    """Code interne depuis un code libre/Discord, sinon français."""
    if not valeur or not isinstance(valeur, str):
        return LANGUE_DEFAUT
    valeur = valeur.strip().replace("_", "-")
    if valeur in LANGUES:
        return valeur
    if valeur in LOCALES_DISCORD:
        return LOCALES_DISCORD[valeur]
    racine = valeur.split("-")[0].lower()
    return racine if racine in LANGUES else LANGUE_DEFAUT


def catalogue(langue):
    langue = normaliser_langue(langue)
    with _verrou:
        if langue not in _cache:
            chemin = os.path.join(DOSSIER_LOCALES, f"{langue}.json")
            try:
                with open(chemin, encoding="utf-8") as f:
                    data = json.load(f)
                _cache[langue] = data if isinstance(data, dict) else {}
            except (OSError, json.JSONDecodeError):
                _cache[langue] = {}
        return _cache[langue]


def recharger():
    with _verrou:
        _cache.clear()


def _categorie_pluriel(langue, count):
    try:
        n = abs(float(count))
    except (TypeError, ValueError):
        return "other"
    if langue in ("ja", "ko", "zh"):
        return "other"
    if langue == "ar":
        if n == 0:
            return "zero"
        if n == 1:
            return "one"
        if n == 2:
            return "two"
        if 3 <= n % 100 <= 10:
            return "few"
        if 11 <= n % 100 <= 99:
            return "many"
        return "other"
    if langue in ("ru", "pl"):
        if n == 1:
            return "one"
        if langue == "ru" and 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        if langue == "pl" and 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return "few"
        return "many"
    if langue == "fr":
        return "one" if n in (0, 1) else "other"
    return "one" if n == 1 else "other"


def _formater(texte, valeurs):
    if not valeurs:
        return texte
    class _Manquant(dict):
        def __missing__(self, cle):
            return "{" + cle + "}"
    try:
        return texte.format_map(_Manquant(valeurs))
    except (ValueError, IndexError):
        return texte


def traduire(cle, langue=LANGUE_DEFAUT, **valeurs):
    """Message catalogué, repli français puis clé."""
    langue = normaliser_langue(langue)
    valeur = catalogue(langue).get(cle)
    if valeur is None and langue != LANGUE_DEFAUT:
        valeur = catalogue(LANGUE_DEFAUT).get(cle)
    if isinstance(valeur, dict):
        categorie = _categorie_pluriel(langue, valeurs.get("count"))
        valeur = (valeur.get(categorie) or valeur.get("other")
                  or valeur.get("one") or cle)
    if not isinstance(valeur, str):
        return cle
    return _formater(valeur, valeurs)


def t(cle, langue=LANGUE_DEFAUT, **valeurs):
    return traduire(cle, langue, **valeurs)


def _motifs(langue):
    """Entrées phrase.* compilées : {x} devient un groupe capturé."""
    motifs = []
    for cle, valeur in catalogue(langue).items():
        if not cle.startswith("phrase.") or not isinstance(valeur, str):
            continue
        source = cle[len("phrase."):]
        noms = re.findall(r"\{(\w+)\}", source)
        regex = re.escape(source)
        for nom in noms:
            regex = regex.replace(re.escape("{" + nom + "}"),
                                  f"(?P<{nom}>.+?)", 1)
        motifs.append((len(source), re.compile("^" + regex + "$", re.S),
                       valeur))
    return sorted(motifs, key=lambda m: m[0], reverse=True)


_motifs_cache = {}


def traduire_texte(texte, langue=LANGUE_DEFAUT):
    """Traduit un message historique français, sinon le rend tel quel.

    Les phrases RP stockées en base passent par ici : si une traduction
    ``phrase.<texte exact>`` existe dans le catalogue, elle est servie,
    sinon le texte d'origine (français) est conservé.
    """
    if not isinstance(texte, str) or not texte:
        return texte
    langue = normaliser_langue(langue)
    if langue == LANGUE_DEFAUT:
        return texte
    exact = catalogue(langue).get("phrase." + texte)
    if isinstance(exact, str):
        return exact
    if langue not in _motifs_cache:
        _motifs_cache[langue] = _motifs(langue)
    for _longueur, regex, valeur in _motifs_cache[langue]:
        m = regex.match(texte)
        if m:
            return _formater(valeur, m.groupdict())
    return texte


def couverture(langue):
    """(clés traduites, clés françaises) hors entrées phrase.*."""
    fr = {k for k in catalogue("fr") if not k.startswith("phrase.")}
    cat = catalogue(langue)
    return len(fr & set(cat)), len(fr)


def langue_serveur(cfg, locale_utilisateur=None):
    """Langue du serveur, sinon locale Discord de l'utilisateur."""
    cfg = cfg or {}
    if cfg.get("langue") in LANGUES:
        return cfg["langue"]
    if locale_utilisateur:
        return normaliser_langue(str(locale_utilisateur))
    return LANGUE_DEFAUT
