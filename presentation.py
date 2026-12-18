"""Présentation partagée de BoukiBot : embeds, couleurs et formats.

Un seul endroit pour l'identité visuelle du bot, afin que toutes les
commandes (slash comme préfixe) parlent avec la même voix. Un seul
mode, « generique », pour tous les serveurs : footer au nom du
serveur et monnaie du serveur. Les phrases existantes en base sont
affichées telles quelles, jamais neutralisées ni réécrites.

La logique métier ne vit pas ici, uniquement la mise en forme.
"""
import contextvars
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import discord

from config import BOT_ICON, emoji_error, emoji_worked, monnaie, nom_bot, nom_monnaie

_icone_bot_dynamique = ""


def definir_icone_bot(url):
    """Pose l'avatar Discord actuel du bot (CDN size=128)."""
    global _icone_bot_dynamique
    if isinstance(url, str) and url.startswith(
            "https://cdn.discordapp.com/"):
        _icone_bot_dynamique = url


def icone_bot():
    """URL d'icône stable ou None (jamais de pièce jointe expirée)."""
    if _icone_bot_dynamique:
        return _icone_bot_dynamique
    if isinstance(BOT_ICON, str) and BOT_ICON.startswith(
            "https://cdn.discordapp.com/"):
        return BOT_ICON
    return None

from guild_config import pluriel_monnaie
from i18n import (LANGUES, catalogue, langue_serveur, normaliser_langue,
                  traduire, traduire_texte)

# Catégories visuelles : une couleur et un emoji par famille de messages.
# Les teintes reprennent l'identité historique du bot (bleu info, vert
# succès, rouge erreur) en les déclinant par univers RP.
CATEGORIES = {
    "succes": (discord.Color.from_rgb(46, 204, 113), "✅"),
    "erreur": (discord.Color.from_rgb(239, 83, 80), "⛔"),
    "info": (discord.Color.from_rgb(3, 169, 244), "ℹ️"),
    "economie": (discord.Color.from_rgb(241, 196, 15), "💰"),
    "banque": (discord.Color.from_rgb(39, 174, 96), "🏦"),
    "jeux": (discord.Color.from_rgb(155, 89, 182), "🎲"),
    "crime": (discord.Color.from_rgb(52, 58, 64), "🕶️"),
    "travail": (discord.Color.from_rgb(230, 126, 34), "🛠️"),
    "boutique": (discord.Color.from_rgb(224, 60, 165), "🛍️"),
    "staff": (discord.Color.from_rgb(52, 152, 219), "🛡️"),
    "annonce": (discord.Color.from_rgb(243, 156, 18), "📣"),
    "aide": (discord.Color.from_rgb(3, 169, 244), "📖"),
}

_MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
         "août", "septembre", "octobre", "novembre", "décembre"]


_PARIS = ZoneInfo("Europe/Paris")


def pseudo_discord(utilisateur, defaut=None):
    """Pseudo Discord global du compte, jamais le pseudo de serveur.

    ``Member.display_name`` vaut le nick du serveur quand il existe :
    on prend donc ``global_name`` (nom d'affichage du compte), sinon
    ``name`` (username). ``display_name`` n'est utilisé qu'en dernier
    recours et seulement sans nick (objet User ou mock minimal).
    """
    if utilisateur is None:
        return defaut
    for attribut in ("global_name", "name"):
        valeur = getattr(utilisateur, attribut, None)
        if isinstance(valeur, str) and valeur.strip():
            return valeur
    if getattr(utilisateur, "nick", None) is None:
        valeur = getattr(utilisateur, "display_name", None)
        if isinstance(valeur, str) and valeur.strip():
            return valeur
    return defaut


def date_fr(moment=None):
    """« 18 décembre 2026 à 11:26 », heure Europe/Paris.

    Le conteneur tourne en UTC : sans conversion, le footer affichait
    une heure de retard sur l'horodatage natif Discord (« Aujourd'hui
    à 11:26 »). Un datetime naïf est supposé déjà en heure de Paris.
    """
    moment = moment or datetime.now(_PARIS)
    if moment.tzinfo is not None:
        moment = moment.astimezone(_PARIS)
    return (f"{moment.day} {_MOIS[moment.month - 1]} {moment.year} "
            f"à {moment:%H:%M}")


# Contexte du serveur de la commande en cours, posé par main.py avant
# chaque commande (comme database.set_current_guild). Mode unique :
# générique pour tous les serveurs.
_contexte = contextvars.ContextVar("boukibot_presentation", default=None)


def set_contexte_serveur(cfg=None, nom_serveur=None, locale=None):
    """Pose le mode et l'identité du serveur pour les embeds à venir.

    Langue des messages : celle du serveur (cfg["langue"]) si elle est
    réglée, sinon la locale Discord de l'utilisateur (``locale``,
    interaction.locale), sinon français. Voir i18n.langue_serveur.
    """
    cfg = cfg or {}
    _contexte.set({
        "langue": langue_serveur(cfg, locale),
        "mode": "generique",
        "nom_serveur": (cfg.get("nom_serveur") or nom_serveur or "").strip(),
        "monnaie": cfg.get("monnaie") or monnaie,
        "nom_monnaie": cfg.get("nom_monnaie") or nom_monnaie,
        "nom_monnaie_pluriel": pluriel_monnaie(cfg),
        "emoji_worked": cfg.get("emoji_worked") or emoji_worked,
        "emoji_error": cfg.get("emoji_error") or emoji_error,
    })


def contexte():
    return _contexte.get() or {
        "langue": "fr",
        "mode": "generique", "nom_serveur": "", "monnaie": monnaie,
        "nom_monnaie": nom_monnaie,
        "nom_monnaie_pluriel": pluriel_monnaie({}),
        "emoji_worked": emoji_worked, "emoji_error": emoji_error}


def langue_contexte():
    """Langue effective des messages en cours (défaut français)."""
    return contexte().get("langue") or "fr"


def texte_localise(texte_fr, cle=None, langue=None, **valeurs):
    """Message direct traduit dans la langue du contexte.

    Si une clé ``core.*`` existe dans les catalogues, elle gagne ;
    sinon on traduit le texte français historique via ``phrase.*``
    (motifs ``{var}`` compris), avec repli français. Les ``valeurs``
    remplacent les ``{var}`` après traduction.
    """
    langue = normaliser_langue(langue) if langue else langue_contexte()
    if cle and (cle in catalogue(langue) or cle in catalogue("fr")):
        return traduire(cle, langue, **valeurs)
    texte = traduire_texte(texte_fr, langue)
    for nom, valeur in valeurs.items():
        texte = texte.replace("{" + nom + "}", str(valeur))
    return texte


def _lieu_signature():
    ctx = contexte()
    return ctx["nom_serveur"] or traduire_texte(
        "Économie du serveur", langue_contexte())


def footer_texte(extra=None):
    """Signature du vrai footer : aucune date.

    Les <t:...> Discord ne se rendent pas dans un footer, et une date
    manuelle serait fausse pour les utilisateurs d'autres fuseaux.
    La date est portée par l'horodatage natif de l'embed
    (embed.timestamp), rendu dans le fuseau de chaque utilisateur.
    Le footer garde la signature et les infos métier (pagination,
    « Tape cancel »…).
    """
    texte = f"{nom_bot} • {_lieu_signature()}"
    if extra:
        extra = traduire_texte(extra, langue_contexte())
        return f"{texte} • {extra}"
    return texte


def timestamp_discord(moment=None, style="f"):
    """Timestamp natif Discord <t:UNIX:STYLE>, rendu dans le fuseau
    de chaque utilisateur. Styles : F long, f court, R relatif,
    t heure, d date. À n'utiliser que dans descriptions et champs
    (jamais footer/titre/auteur, où Discord ne les rend pas)."""
    if style not in ("F", "f", "R", "t", "d", "D", "T"):
        style = "f"
    if moment is None:
        moment = datetime.now(timezone.utc)
    elif isinstance(moment, (int, float)):
        return f"<t:{int(moment)}:{style}>"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_PARIS)
    return f"<t:{int(moment.timestamp())}:{style}>"


def timestamp_dans(secondes, style="R"):
    """« dans X » en relatif natif : <t:...:R> (cooldowns)."""
    from datetime import timedelta
    return timestamp_discord(
        datetime.now(timezone.utc) + timedelta(seconds=int(secondes)),
        style)


_SEPARATEURS_MILLIERS = {
    "fr": "\u202f", "en": ",", "es": ".", "de": ".", "pt": ".",
    "it": ".", "nl": ".", "pl": "\u202f", "ru": "\u202f",
    "ja": ",", "ko": ",", "zh": ",", "ar": "\u066c",
}


def nombre(valeur, langue=None):
    """1234567 -> « 1 234 567 » (séparateur selon la langue, signe gardé)."""
    try:
        valeur = int(round(float(valeur)))
    except (TypeError, ValueError):
        return str(valeur)
    separateur = _SEPARATEURS_MILLIERS.get(
        normaliser_langue(langue) if langue else langue_contexte(),
        "\u202f")
    signe = "-" if valeur < 0 else ""
    chiffres = str(abs(valeur))
    groupes = []
    while chiffres:
        groupes.append(chiffres[-3:])
        chiffres = chiffres[:-3]
    return signe + separateur.join(reversed(groupes))


def montant(valeur, symbole=None):
    """Montant dans la monnaie du serveur : « <:Bouken:…> 1 234 »."""
    return f"{symbole or contexte()['monnaie']} {nombre(valeur)}"


def nom_monnaie_pour(valeur):
    """Nom de la monnaie du serveur, singulier/pluriel selon le montant."""
    ctx = contexte()
    try:
        quantite = abs(int(round(float(valeur))))
    except (TypeError, ValueError):
        quantite = 2
    return ctx["nom_monnaie"] if quantite <= 1 \
        else ctx["nom_monnaie_pluriel"]


def montant_signe(valeur, symbole=None):
    """« +1 234 Boukens » / « −500 Boukens », pour gains et pertes.

    Nom et pluriel viennent de la monnaie configurée sur le serveur ;
    `symbole` force un nom/emoji précis si l'appelant le connaît.
    """
    try:
        valeur = int(round(float(valeur)))
    except (TypeError, ValueError):
        return f"{valeur} {symbole or nom_monnaie_pour(valeur)}"
    signe = "+" if valeur > 0 else ("−" if valeur < 0 else "")
    return (f"{signe}{nombre(abs(valeur))} "
            f"{symbole or nom_monnaie_pour(valeur)}")


# (heure, minute, seconde) par langue ; format numérique inchangé.
_UNITES_DUREE = {
    "fr": ("h", "min", "s"), "en": ("h", "min", "s"),
    "es": ("h", "min", "s"), "de": ("Std.", "Min.", "s"),
    "pt": ("h", "min", "s"), "it": ("h", "min", "s"),
    "nl": ("u", "min", "s"), "pl": ("godz.", "min", "s"),
    "ru": ("ч", "мин", "с"), "ja": ("時間", "分", "秒"),
    "ko": ("시간", "분", "초"), "zh": ("小时", "分钟", "秒"),
    "ar": ("س", "د", "ث"),
}


def unites_duree(langue=None):
    code = normaliser_langue(langue) if langue else langue_contexte()
    return _UNITES_DUREE.get(code, _UNITES_DUREE["fr"])


def duree(secondes, langue=None):
    """Durée lisible : « 2 h 05 », « 3 min », « 45 s » (unités localisées)."""
    secondes = max(0, int(secondes))
    heures, reste = divmod(secondes, 3600)
    minutes, secs = divmod(reste, 60)
    u_h, u_min, u_s = unites_duree(langue)
    if heures:
        return (f"{heures} {u_h} {minutes:02d}" if minutes
                else f"{heures} {u_h}")
    if minutes:
        return (f"{minutes} {u_min} {secs:02d} {u_s}" if secs
                else f"{minutes} {u_min}")
    return f"{secs} {u_s}"


def usage(slash, prefixe=None, exemple=None):
    """Bloc d'utilisation harmonisé, slash d'abord, préfixe en rappel."""
    lignes = [f"**{texte_localise('Utilisation')} :** `/{slash}`"]
    if prefixe:
        lignes.append(
            f"{texte_localise('ou avec le préfixe')} : `{prefixe}`")
    if exemple:
        lignes.append(f"**{texte_localise('Exemple')} :** `/{exemple}`")
    return "\n".join(lignes)


# Retouches de texte sûres, appliquées à tous les embeds : tutoiement
# cohérent et usages en syntaxe slash. On ne touche ni aux phrases RP
# des modules (win/lose phrases de la base), ni aux montants déjà écrits.
_RETOUCHES = [
    (r"demandez de l'aide", "demande de l'aide"),
    (r"Demandez de l'aide", "Demande de l'aide"),
    (r"Veuillez contacter", "Contacte"),
    (r"veuillez contacter", "contacte"),
    (r"Vous pourrez", "Tu pourras"),
    (r"vous pourrez", "tu pourras"),
    (r"Vous avez", "Tu as"),
    (r"vous avez", "tu as"),
    (r"Vous n['’]avez", "Tu n'as"),
    (r"vous n['’]avez", "tu n'as"),
    (r"Votre main est", "Ton cash est"),
    (r"votre solde", "ton solde"),
    (r"Votre solde", "Ton solde"),
    (r"votre salaire", "ton salaire"),
    (r"Votre salaire", "Ton salaire"),
    (r"votre propre inventaire", "ton propre inventaire"),
    (r"utilisez ``", "utilise ``"),
    (r"Utilisez ``", "Utilise ``"),
    (r"Taper ``cancel``", "Tape ``cancel``"),
    (r"Taper ``skip``", "Tape ``skip``"),
    (r"\bUsage\s*:\s*\n`", "Utilisation : `/"),
    (r"<amount or all>", "<montant ou all>"),
    (r"<amount>", "<montant>"),
    (r"<member>", "<membre>"),
    (r"<space>", "<case>"),
    (r"<role>", "<rôle>"),
    (r"<new value>", "<nouvelle valeur>"),
    (r"<item short name>", "<item>"),
    (r"Trop peu d’arguments donnés\.", "Il manque des arguments."),
    (r"Trop peu d'arguments donnés\.", "Il manque des arguments."),
    (r"Argument donné non valide", "Argument non valide"),
    (r"Erreur\.", "Oups, une erreur est survenue."),
    (r"Erreur interne, demande de l'aide à un membre du staff\.",
     "Erreur interne : réessaie dans un instant, et si ça persiste, "
     "demande de l'aide à un membre du staff."),
]

_MONTANT_COMMA = re.compile(r"(\d),(\d{3})(?!\d)")




def _appliquer_monnaie(texte):
    """Remplace la monnaie historique par celle du serveur, tous modes.

    Les messages codés en dur parlent en Bouken et avec l'emoji par
    défaut : dès qu'un serveur configure son nom/emoji (même en mode
    RP), les embeds doivent suivre. L'emoji personnalisé d'origine
    (<:Bouken:id>) est remplacé par l'emoji configuré.
    """
    ctx = contexte()
    if ctx["monnaie"] != monnaie:
        texte = texte.replace(monnaie, ctx["monnaie"])
    if ctx["emoji_worked"] != emoji_worked:
        texte = texte.replace(emoji_worked, ctx["emoji_worked"])
    if ctx["emoji_error"] != emoji_error:
        texte = texte.replace(emoji_error, ctx["emoji_error"])
    texte = re.sub(r"(?<!<:)Boukens\b", ctx["nom_monnaie_pluriel"], texte)
    texte = re.sub(r"(?<!<:)Bouken\b(?!:)", ctx["nom_monnaie"], texte)
    return texte


def _formater_montants_texte(texte):
    """Montants 1,234,567 -> séparateur de la langue du contexte.

    En anglais/japonais/coréen/chinois la virgule est déjà le bon
    séparateur : on ne touche à rien.
    """
    separateur = _SEPARATEURS_MILLIERS.get(langue_contexte(), "\u202f")
    if separateur == ",":
        return texte
    precedent = None
    while precedent != texte:
        precedent = texte
        texte = _MONTANT_COMMA.sub(
            lambda m: m.group(1) + separateur + m.group(2), texte)
    return texte


def retoucher_texte(texte):
    """Harmonise un texte d'embed sans changer son sens ni ses chiffres.

    Langue non française : traduction via les catalogues (phrase.*,
    correspondance exacte puis motifs) d'abord ; si le texte est
    traduit, on applique encore monnaie du serveur et neutralisation
    RP, mais pas les retouches de français. Sans traduction, repli
    français complet (retouches historiques).
    """
    if not texte or not isinstance(texte, str):
        return texte
    langue = langue_contexte()
    if langue != "fr":
        traduit = traduire_texte(texte, langue)
        if traduit == texte:
            # Préfixe emoji posé par creer_embed/embed_erreur (« ℹ️ … »,
            # « ⛔  … ») : la phrase catalogue est sans lui.
            ctx = contexte()
            prefixes = [emoji for _couleur, emoji in CATEGORIES.values()]
            prefixes += [ctx["emoji_worked"], ctx["emoji_error"],
                         "🎉", "🏓", "🔒", "⏱️", "🟢", "🔴", "❌", "⚠️"]
            for emoji in prefixes:
                if emoji and texte.startswith(emoji):
                    reste = texte[len(emoji):].lstrip(" ")
                    traduit_reste = traduire_texte(reste, langue)
                    if traduit_reste != reste:
                        separateur = texte[len(emoji):len(texte) - len(reste)]
                        traduit = emoji + separateur + traduit_reste
                    break
        if traduit != texte:
            traduit = _appliquer_monnaie(traduit)
            return _formater_montants_texte(traduit)
    for motif, remplacement in _RETOUCHES:
        texte = re.sub(motif, remplacement, texte)
    texte = _appliquer_monnaie(texte)
    return _formater_montants_texte(texte)


# Limites Discord d'un embed : au-delà, l'API refuse tout le message.
_LIMITES_EMBED = {"titre": 256, "description": 4096, "auteur": 256,
                  "footer": 2048, "nom_champ": 256, "valeur_champ": 1024,
                  "champs": 25, "total": 6000}


def _tronquer(texte, limite):
    texte = "" if texte is None else str(texte)
    if len(texte) <= limite:
        return texte
    return texte[:max(0, limite - 1)].rstrip() + "…"


def tronquer_embed(embed):
    """Ramène un embed dans les limites Discord, sans le dénaturer.

    Titre 256, description 4096, auteur 256, footer 2048, champs
    25 max (nom 256, valeur 1024), total 6000 caractères : le
    surplus est coupé proprement avec « … », en commençant par les
    derniers champs puis la description.
    """
    if embed.title:
        embed.title = _tronquer(embed.title, _LIMITES_EMBED["titre"])
    if embed.description:
        embed.description = _tronquer(
            embed.description, _LIMITES_EMBED["description"])
    if embed.author and embed.author.name:
        nom = _tronquer(embed.author.name, _LIMITES_EMBED["auteur"])
        if nom != embed.author.name:
            embed.set_author(name=nom, icon_url=embed.author.icon_url)
    if embed.footer and embed.footer.text:
        texte = _tronquer(embed.footer.text, _LIMITES_EMBED["footer"])
        if texte != embed.footer.text:
            embed.set_footer(text=texte, icon_url=embed.footer.icon_url)
    champs = [(_tronquer(c.name, _LIMITES_EMBED["nom_champ"]) or "\u200b",
               _tronquer(c.value, _LIMITES_EMBED["valeur_champ"])
               or "\u200b", c.inline)
              for c in list(embed.fields)[:_LIMITES_EMBED["champs"]]]
    if champs != [(c.name, c.value, c.inline) for c in embed.fields]:
        embed.clear_fields()
        for nom_champ, valeur, inline in champs:
            embed.add_field(name=nom_champ, value=valeur, inline=inline)

    def _total():
        total = len(embed.title or "") + len(embed.description or "")
        total += len(embed.author.name or "") if embed.author else 0
        total += len(embed.footer.text or "") if embed.footer else 0
        total += sum(len(c.name) + len(c.value) for c in embed.fields)
        return total

    while _total() > _LIMITES_EMBED["total"] and embed.fields:
        embed.remove_field(len(embed.fields) - 1)
    if _total() > _LIMITES_EMBED["total"] and embed.description:
        surplus = _total() - _LIMITES_EMBED["total"]
        embed.description = _tronquer(
            embed.description, max(0, len(embed.description) - surplus))
    return embed


def creer_embed(categorie="info", titre=None, description=None, auteur=None,
                avatar=None, miniature=False, footer_extra=None):
    """Fabrique d'embeds BoukiBot : couleur, emoji, footer, horodatage."""
    couleur, emoji = CATEGORIES.get(categorie, CATEGORIES["info"])
    if titre and not titre.startswith(("✅", "⛔", "ℹ️", "💰", "🏦", "🎲",
                                        "🕶️", "🛠️", "🛍️", "🛡️", "📣",
                                        "📖", "🎉", "🏓", "🔒", "⏱", "🟢", "🔴", "🛠️")):
        titre = f"{emoji} {titre}"
    desc = retoucher_texte(description) if description else ""
    horodatage = datetime.now(timezone.utc)
    embed = discord.Embed(
        title=retoucher_texte(titre) if titre else None,
        description=desc or None,
        color=couleur,
        timestamp=horodatage,
    )
    if auteur:
        embed.set_author(name=auteur, icon_url=avatar or None)
    if miniature:
        icone = icone_bot()
        if icone:
            embed.set_thumbnail(url=icone)
    embed.set_footer(
        text=footer_texte(retoucher_texte(footer_extra)
                          if footer_extra else None),
        icon_url=icone_bot())
    return tronquer_embed(embed)


def embed_erreur(message, usage_texte=None, auteur=None, avatar=None):
    description = f"{contexte()['emoji_error']}  {message}"
    if usage_texte:
        description += f"\n\n{usage_texte}"
    return creer_embed("erreur", description=description,
                       auteur=auteur, avatar=avatar)


def embed_succes(message, auteur=None, avatar=None, categorie="succes"):
    return creer_embed(categorie, description=f"{contexte()['emoji_worked']}  {message}",
                       auteur=auteur, avatar=avatar)


def _duree_debug(secondes):
    secondes = max(0, int(secondes or 0))
    jours, reste = divmod(secondes, 86400)
    heures, reste = divmod(reste, 3600)
    minutes, sec = divmod(reste, 60)
    if jours:
        return f"{jours} j {heures} h"
    if heures:
        return f"{heures} h {minutes:02d}"
    if minutes:
        return f"{minutes} min {sec:02d} s"
    return f"{sec} s"


def pages_log_demarrage(nb_commandes, nb_serveurs,
                        commit=None, debug=None):
    """Log de démarrage en pages douces, pensé pour le débogage.

    Page 1 résumé, page 2 shards/latence, page 3 versions, mémoire
    et dashboard. Footer « Page x/y », horodatage natif, aucune
    donnée de joueur ni secret : compteurs agrégés only.
    """
    debug = debug or {}
    commit = (commit or debug.get("commit") or "").strip()
    infos = [f"{nb_commandes} commandes",
             f"{nb_serveurs} serveur" + ("s" if nb_serveurs > 1 else "")]
    if commit:
        infos.append(f"`{commit[:7]}`")

    def page(titre, description=None):
        return creer_embed("succes", titre=titre,
                           description=description)

    def champ(embed, nom, valeur, inline=True):
        if valeur not in (None, "", []):
            embed.add_field(name=nom, value=str(valeur)[:1024],
                            inline=inline)

    resume = page(f"🟢 {nom_bot} en ligne", " • ".join(infos))
    if not debug:
        return [resume]
    champ(resume, "Serveurs", nombre(debug.get("serveurs", nb_serveurs)))
    champ(resume, "Membres", nombre(debug["membres"])
          if debug.get("membres") is not None else None)
    champ(resume, "Salons", nombre(debug["salons"])
          if debug.get("salons") is not None else None)
    champ(resume, "État", debug.get("etat"))
    champ(resume, "Uptime", _duree_debug(debug.get("uptime_secondes")))
    demarre = debug.get("demarre_utc")
    if demarre is not None:
        champ(resume, "Démarré le",
              f"{timestamp_discord(demarre, 'F')}\n"
              f"({timestamp_discord(demarre, 'R')})")
    pages = [resume]

    shards = debug.get("shards") or []
    if shards:
        page_shards = page("📡 Shards et latence")
        lignes = []
        for shard in shards:
            latence = (f"{shard['latence_ms']} ms"
                       if shard.get("latence_ms") is not None else "—")
            etat_shard = "connecté" if shard.get("connecte") else "fermé"
            lignes.append(f"Shard {shard['id']} : {latence} "
                          f"({etat_shard})")
        champ(page_shards,
              f"Shards ({debug.get('shards_connectes', 0)}/"
              f"{debug.get('nb_shards', len(shards))})",
              "\n".join(lignes), inline=False)
        champ(page_shards, "État", debug.get("etat"))
        pages.append(page_shards)

    technique = page("🛠️ Versions et processus")
    champ(technique, "Version", f"`{commit[:7]}`" if commit else "inconnue")
    champ(technique, "Mode", debug.get("mode"))
    champ(technique, "Python", debug.get("python"))
    champ(technique, "discord.py", debug.get("discord_py"))
    champ(technique, "Mémoire", f"{nombre(debug['memoire_mo'])} Mo"
          if debug.get("memoire_mo") is not None else None)
    if technique.fields:
        pages.append(technique)
    technique = page("🌐 Dashboard et processus")
    champ(technique, "Dashboard", debug.get("dashboard"))
    sites = [s for s in (debug.get("site"), debug.get("admin")) if s]
    champ(technique, "Sites", "\n".join(sites) if sites else None)
    champ(technique, "Processus",
          f"PID {debug['pid']}" if debug.get("pid") else None)
    champ(technique, "Plateforme", debug.get("plateforme"))
    intents = []
    if debug.get("intents_membres"):
        intents.append("membres")
    if debug.get("intents_messages"):
        intents.append("contenu des messages")
    champ(technique, "Intents", ", ".join(intents) if intents else None)
    champ(technique, "Cache utilisateurs",
          nombre(debug["utilisateurs_cache"])
          if debug.get("utilisateurs_cache") is not None else None)
    if technique.fields:
        pages.append(technique)

    total = len(pages)
    for index, embed in enumerate(pages, start=1):
        embed.set_footer(
            text=footer_texte(f"Page {index}/{total}"),
            icon_url=icone_bot())
    return pages


def embed_log_demarrage(nb_commandes, nb_serveurs,
                        commit=None, debug=None):
    """Première page du log de démarrage (compatibilité)."""
    return pages_log_demarrage(nb_commandes, nb_serveurs,
                               commit, debug=debug)[0]


class VuePagesLog(discord.ui.View):
    """Boutons précédent/suivant du log de démarrage paginé."""

    def __init__(self, pages, timeout=300, rafraichir=None):
        super().__init__(timeout=timeout)
        self.pages = pages
        self.index = 0
        self.message = None
        self.rafraichir = rafraichir
        self.precedent.label = texte_localise("◀ Précédent")
        self.suivant.label = texte_localise("Suivant ▶")
        self.bouton_rafraichir.label = texte_localise("🔄 Rafraîchir")
        if rafraichir is None:
            self.remove_item(self.bouton_rafraichir)
        self._maj_boutons()

    def _maj_boutons(self):
        self.precedent.disabled = self.index == 0
        self.suivant.disabled = self.index >= len(self.pages) - 1

    async def _afficher(self, interaction):
        self._maj_boutons()
        await interaction.response.edit_message(
            embed=self.pages[self.index], view=self)

    @discord.ui.button(label="◀ Précédent",
                       style=discord.ButtonStyle.secondary)
    async def precedent(self, interaction, bouton):
        self.index = max(0, self.index - 1)
        await self._afficher(interaction)

    @discord.ui.button(label="Suivant ▶",
                       style=discord.ButtonStyle.secondary)
    async def suivant(self, interaction, bouton):
        self.index = min(len(self.pages) - 1, self.index + 1)
        await self._afficher(interaction)

    @discord.ui.button(label="🔄 Rafraîchir",
                       style=discord.ButtonStyle.secondary)
    async def bouton_rafraichir(self, interaction, bouton):
        """Régénère les pages avec les données actuelles, même message."""
        if self.rafraichir is None:
            await interaction.response.defer()
            return
        nouvelles = self.rafraichir()
        if nouvelles:
            self.pages = list(nouvelles)
            self.index = min(self.index, len(self.pages) - 1)
        await self._afficher(interaction)

    async def on_timeout(self):
        for enfant in self.children:
            enfant.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


_DATE_FOOTER = re.compile(
    r"^\d{1,2} (janvier|février|mars|avril|mai|juin|juillet|août|"
    r"septembre|octobre|novembre|décembre) \d{4} à \d{2}:\d{2}$")


def _nettoyer_footer(texte):
    """Retire les signatures BoukiBot d'un footer, garde le métier.

    Cas réels dédupliqués :
    - « BoukiBot | 18 décembre 2026 à 10:44 » (historique) ;
    - « BoukiBot • République du Boukistan • 18 décembre 2026 à 10:44 »
      (signature actuelle, ex. creer_embed puis harmoniser) ;
    - les deux empilées, ou harmoniser appelé deux fois.
    Les infos métier sont conservées : pagination du classement
    (« … | Page 1/3 • Votre place : 2 »), « Tape cancel », etc.
    """
    extras = []
    # <t:...> ne se rend pas dans un footer : jamais conservé.
    texte = re.sub(r"<t:\d+(?::[FfRtdDT])?>", "", texte or "")
    for ligne in texte.split("\n"):
        ligne = ligne.strip()
        if not ligne:
            continue
        if ligne.startswith(f"{nom_bot} •") or ligne.startswith(f"{nom_bot} |"):
            # Segments séparés par | ou • : on jette nom, lieu et date,
            # on garde le reste (pagination, place, …).
            segments = [seg.strip() for seg in re.split(r"[|•]", ligne)]
            for seg in segments[1:]:
                if not seg or _DATE_FOOTER.match(seg):
                    continue
                if seg in ("République du Boukistan", "Économie du serveur",
                           _lieu_signature()):
                    continue
                if seg == contexte()["nom_serveur"]:
                    continue
                extras.append(seg)
            continue
        extras.append(ligne)
    # Dédoublonner en gardant l'ordre.
    vus, uniques = set(), []
    for extra in extras:
        if extra not in vus:
            vus.add(extra)
            uniques.append(extra)
    return "\n".join(uniques) or None


def harmoniser(embed, categorie=None):
    """Applique l'identité BoukiBot à un embed construit à l'ancienne.

    Tous les embeds historiques passent par ici : footer systématique
    (sauf footer métier déjà posé, qu'on complète), horodatage, textes
    retouchés, montants au format français. La couleur d'origine est
    conservée sauf si une catégorie est précisée.
    """
    if embed.title:
        # <t:...> ne se rend pas dans un titre : on le retire.
        embed.title = retoucher_texte(
            re.sub(r"<t:\d+(?::[FfRtdDT])?>", "", embed.title).strip())
    if embed.author and embed.author.name:
        nom_auteur = re.sub(r"<t:\d+(?::[FfRtdDT])?>", "",
                            embed.author.name).strip()
        if nom_auteur != embed.author.name:
            embed.set_author(name=nom_auteur,
                             icon_url=embed.author.icon_url)
    if embed.description:
        embed.description = retoucher_texte(embed.description)
    champs = [(retoucher_texte(c.name), retoucher_texte(c.value), c.inline)
              for c in embed.fields]
    if champs:
        embed.clear_fields()
        for nom_champ, valeur, inline in champs:
            embed.add_field(name=nom_champ or "\u200b",
                            value=valeur or "\u200b", inline=inline)
    if categorie and categorie in CATEGORIES:
        embed.color = CATEGORIES[categorie][0]
    # Une seule signature, toujours : on retire toute signature déjà
    # présente (historique ou actuelle, même empilée) en gardant les
    # infos métier, puis on pose la signature du serveur. Idempotent :
    # harmoniser(harmoniser(embed)) ne change plus rien.
    footer = embed.footer
    extra = _nettoyer_footer(footer.text) if footer and footer.text else None
    # Anciennes lignes « -# » de signature : retirées (elles rendaient
    # mal, surtout en haut des embeds à champs). La signature vit
    # dans le vrai footer, la date dans l'horodatage natif.
    desc = embed.description or ""
    lignes = [l for l in desc.split("\n")
              if not (l.startswith("-# ") and nom_bot in l)]
    embed.description = "\n".join(lignes).rstrip() or None
    if embed.timestamp is None:
        embed.timestamp = datetime.now(timezone.utc)
    embed.set_footer(
        text=footer_texte(retoucher_texte(extra) if extra else None),
        icon_url=icone_bot())
    return tronquer_embed(embed)


# ---------------------------------------------------------------------------
# Aide : catégories et descriptions courtes, source unique pour /help.
# Arborescence slash regroupée (18 commandes de premier niveau) ; les
# anciennes commandes préfixe restent des alias de compatibilité.
# ---------------------------------------------------------------------------
# categorie -> (titre, module requis ou None, [(commande, description)])
AIDE = {
    "economie": ("💰 Économie et banque", None, [
        ("/banque solde [membre]", "ton solde : cash, banque et total"),
        ("/banque deposer <montant ou all>", "déposer ton cash à la banque"),
        ("/banque retirer <montant ou all>", "retirer de l'argent de la banque"),
        ("/banque donner <membre> <montant ou all>", "donner de l'argent à un membre"),
        ("/banque stats", "les statistiques économiques du serveur"),
        ("/leaderboard [page] [mode]", "le classement des fortunes"),
    ]),
    "travail": ("🛠️ Travail et salaires", None, [
        ("/work", "travailler et gagner de l'argent"),
        ("/adventure", "partir à l'aventure, gain ou mésaventure"),
        ("/salaire recolter", "récolter le salaire de tes rôles"),
        ("/salaire roles", "les rôles à salaire du serveur"),
    ]),
    "jeux": ("🎲 Jeux", "jeux", [
        ("/blackjack <montant ou all>", "blackjack contre le croupier"),
        ("/roulette <montant ou all> <case>", "roulette : odd, even, noir, rouge ou 0 à 36"),
    ]),
    "crime": ("🕶️ Crime et mafia", "crime", [
        ("/crime", "commettre un crime (rôle mafieux)"),
        ("/rob <membre>", "voler un membre (rôle mafieux)"),
        ("/slut", "travail de nuit (rôle mafieux)"),
    ]),
    "boutique": ("🛍️ Boutique et inventaire", "boutique", [
        ("/boutique catalogue [item]", "la boutique du serveur"),
        ("/boutique acheter <item> [quantité]", "acheter un item"),
        ("/boutique utiliser <item> [quantité]", "utiliser un item de ton inventaire"),
        ("/boutique inventaire [membre] [page]", "ton inventaire, ou celui d'un membre"),
        ("/boutique donner <membre> <item> [quantité]", "donner un de tes items"),
    ]),
    "divers": ("📖 Divers et posts", None, [
        ("/help", "cette aide"),
        ("/ping", "la latence du bot"),
        ("/statuts", "l'état du bot et de ses shards"),
        ("/serveur choisir", "choisir le serveur de tes commandes en message privé"),
        ("/post publier", "créer un post RP/HRP"),
        ("/post modifier <message_id>", "modifier un de tes posts"),
        ("/post supprimer <message_id>", "supprimer un de tes posts"),
    ]),
    "donnees": ("🔐 Données personnelles", None, [
        ("/donnees exporter", "exporter tes données de ce serveur (fichier JSON, visible de toi seul)"),
        ("/donnees supprimer", "supprimer définitivement tes données de ce serveur"),
    ]),
    "staff": ("🛡️ Staff et administration", None, [
        ("/admin argent-ajouter · argent-retirer", "ajouter ou retirer de l'argent (gérants)"),
        ("/admin argent-role <rôle> <montant>", "retirer de l'argent à un rôle entier"),
        ("/admin module-voir · module-regler", "voir et régler les modules d'activité"),
        ("/admin monnaie [nom] [emoji] [pluriel]", "monnaie du serveur"),
        ("/admin item-creer · item-supprimer", "créer ou supprimer un item"),
        ("/admin item-attribuer · item-retirer", "attribuer ou retirer les items des membres"),
        ("/admin salaire-role-ajouter · salaire-role-retirer", "rôles à salaire"),
        ("/admin salaires-distribuer · salaires-reset", "distribuer les salaires, réinitialisation"),
        ("/admin classement", "rafraîchir le classement"),
        ("/admin apercu <type>", "aperçu de démonstration générique (gérants)"),
        ("/annonce depart · retour · maintenance · arret", "annonces du bot (gérants)"),
        ("/config serveur", "mode, monnaie, salons, rôles (admins)"),
        ("/config modules", "activer/désactiver les modules"),
        ("/config langue [langue]", "langue du bot sur ce serveur, ou automatique"),
        ("/config personnaliser", "nom, photo et description du bot sur ce serveur"),
        ("/config presence", "textes « joue à » (serveur historique)"),
    ]),
}


def categories_aide(modules=None):
    """Catégories visibles selon les modules activés du serveur."""
    modules = modules or {}
    return {cle: valeur for cle, valeur in AIDE.items()
            if valeur[1] is None or modules.get(valeur[1], True)}


def embed_aide(categorie=None, cfg=None, nom_serveur=None, locale=None):
    """Embed d'aide : vue d'ensemble, ou une catégorie précise.

    Respecte les modules activés du serveur,
    le nom de sa monnaie et sa langue (serveur > locale utilisateur).
    """
    cfg = cfg or {}
    set_contexte_serveur(cfg, nom_serveur, locale=locale)
    ctx = contexte()
    categories = categories_aide(cfg.get("modules"))
    # Salaires désactivés : on retire les lignes salaire de « travail ».
    if not (cfg.get("modules") or {}).get("salaires", True) \
            and "travail" in categories:
        titre, module, commandes = categories["travail"]
        categories["travail"] = (titre, module, [
            c for c in commandes if not c[0].startswith("/salaire")])
    if not (cfg.get("modules") or {}).get("posts", True) \
            and "divers" in categories:
        titre, module, commandes = categories["divers"]
        categories["divers"] = (titre, module, [
            c for c in commandes if not c[0].startswith("/post")])
    if categorie in categories:
        titre, _module, commandes = categories[categorie]
        embed = creer_embed(
            "aide",
            titre=texte_localise("Aide {nom} — {titre}", nom=nom_bot,
                                 titre=texte_localise(titre)),
            description="Choisis une autre catégorie dans le menu ci-dessous.",
            miniature=True)
        # Champs Discord limités à 1024 caractères : on découpe la
        # liste (les traductions peuvent être plus longues que le fr).
        lignes = [f"`{cmd}` — {texte_localise(desc)}"
                  for cmd, desc in commandes]
        blocs, bloc = [], ""
        for ligne in lignes:
            if bloc and len(bloc) + 1 + len(ligne) > 1000:
                blocs.append(bloc)
                bloc = ligne
            else:
                bloc = f"{bloc}\n{ligne}" if bloc else ligne
        if bloc:
            blocs.append(bloc)
        for index, bloc in enumerate(blocs):
            embed.add_field(
                name=(texte_localise("Commandes") if index == 0
                      else texte_localise("Commandes (suite)")),
                value=bloc, inline=False)
        return embed
    lieu = ctx["nom_serveur"] or texte_localise("ton serveur")
    titre = texte_localise("Bienvenue sur {lieu} !", lieu=lieu)
    intro = texte_localise(
        "Je suis **{nom}**, je gère l'économie du serveur : ton "
        "cash, ta banque, tes salaires et tes achats en {monnaie}.",
        nom=nom_bot, monnaie=ctx["nom_monnaie"])
    embed = creer_embed(
        "aide", titre=titre,
        description=(
            intro + "\n\n" + texte_localise(
                "Choisis une catégorie dans le menu ci-dessous pour voir "
                "ses commandes. Toutes existent aussi avec le préfixe du "
                "serveur (par défaut `{prefixe}balance`, "
                "`{prefixe}work`…).",
                prefixe=cfg.get("prefix", "+"))),
        miniature=True)
    for titre_cat, _module, commandes in categories.values():
        embed.add_field(
            name=texte_localise(titre_cat),
            value=texte_localise("{count} commandes",
                                 count=len(commandes)),
            inline=True)
    return embed


# ---------------------------------------------------------------------------
# Présence (« joue à ») : rotation douce, générique multi-serveurs.
# ---------------------------------------------------------------------------
def textes_presence(nb_serveurs=1, personnalises=None, monnaie_nom=None):
    """[(type d'activité Discord, texte)] affichés en rotation.

    Types : playing / watching / listening / competing (noms des
    discord.ActivityType). La présence est globale au bot (limite
    Discord, pas par serveur) : si des textes personnalisés sont
    définis (presence_config, serveur historique), ils remplacent la
    rotation par défaut, placeholders {serveurs} et {monnaie} rendus.
    """
    serveurs = f"{nb_serveurs} serveur" + ("s" if nb_serveurs > 1 else "")
    if personnalises:
        monnaie_affichee = monnaie_nom or contexte()["nom_monnaie_pluriel"]
        return [
            (entree.get("type", "playing"),
             entree["texte"].replace("{serveurs}", serveurs)
                            .replace("{monnaie}", monnaie_affichee)[:128])
            for entree in personnalises if entree.get("texte")]
    return [
        ("playing", "/help • l'économie de ton serveur"),
        ("watching", f"les fortunes de {serveurs}"),
        ("playing", "compter les pièces"),
        ("watching", "le classement des fortunes 🏆"),
        ("playing", "la banque du serveur 🏦"),
        ("listening", "les citoyens dépenser"),
        ("competing", "être le plus riche du serveur"),
        ("playing", "/banque solde • et toi, t'as combien ?"),
    ]


# ---------------------------------------------------------------------------
# Descriptions slash localisées (app_commands.Translator).
# ---------------------------------------------------------------------------
class TraducteurCommandes(discord.app_commands.Translator):
    """Descriptions des slash commands depuis les catalogues.

    Clé : ``cmd.<texte français exact>`` dans locales/<langue>.json.
    Seules les descriptions (commande, groupe, paramètre) et les noms
    de choix sont traduits ; les noms de commandes/paramètres restent
    tels quels. Absence de traduction -> None : Discord sert le texte
    par défaut (français). Une traduction de plus de 100 caractères
    (limite Discord des descriptions) est ignorée plutôt que de faire
    échouer la synchronisation.
    """

    _LIEUX = frozenset({
        discord.app_commands.TranslationContextLocation.command_description,
        discord.app_commands.TranslationContextLocation.group_description,
        discord.app_commands.TranslationContextLocation.parameter_description,
        discord.app_commands.TranslationContextLocation.choice_name,
    })

    async def translate(self, string, locale, context):
        if context.location not in self._LIEUX:
            return None
        langue = normaliser_langue(str(locale))
        if langue == "fr" or langue not in LANGUES:
            return None
        valeur = catalogue(langue).get("cmd." + string.message)
        if not isinstance(valeur, str) or not valeur.strip():
            return None
        if len(valeur) > 100:
            return None
        return valeur
