"""Aperçus de démonstration génériques pour /admin apercu.

Outil interne réservé aux administrateurs/gérants : génère, sans
aucune lecture ni écriture de données, des embeds au contenu fictif
et banal (Pierre Durand, Jean-Michel…) pour prendre de vrais screens
Discord destinés au site public. Aucun vrai membre, aucun nom de
serveur réel, aucune image protégée : l'avatar est généré à partir
d'initiales par ui-avatars.com.
"""
from presentation import (creer_embed, montant, set_contexte_serveur,
                          texte_localise)

# Avatar à initiales généré (aucune photo, aucun asset protégé).
AVATAR_PIERRE_DURAND = (
    "https://ui-avatars.com/api/?name=Pierre+Durand&size=128"
    "&background=4e5058&color=fff&rounded=true&bold=true&format=png")
AVATAR_MON_SERVEUR = (
    "https://ui-avatars.com/api/?name=Mon+Serveur&size=128"
    "&background=4e5058&color=fff&rounded=true&bold=true&format=png")

SOLDE = ("Pierre Durand", 1250, 8400)
CLASSEMENT = (
    ("Pierre Durand", 12500),
    ("Jean-Michel", 10200),
    ("Marie Martin", 9650),
    ("Jean-Louis", 7300),
    ("Sophie Bernard", 5100),
)
# (clé i18n du nom, nom court, prix)
BOUTIQUE = (
    ("core.apercu.item_role_vip", "role-vip", 5000),
    ("core.apercu.item_pseudo_colore", "pseudo-colore", 2500),
    ("core.apercu.item_badge", "badge-exclusif", 1000),
    ("core.apercu.item_salon_prive", "salon-prive", 10000),
    ("core.apercu.item_multiplicateur", "multiplicateur-x2", 7500),
)


def peut_gerer(utilisateur, cfg):
    """Même périmètre que /admin : administrateur, « Gérer le
    serveur » (default_permissions du groupe) ou rôle gérant
    configuré (par nom, comme les commandes historiques, ou par ID)."""
    if utilisateur is None:
        return False
    permissions = getattr(utilisateur, "guild_permissions", None)
    if permissions is not None and (
            getattr(permissions, "administrator", False)
            or getattr(permissions, "manage_guild", False)):
        return True
    role_gerant = str((cfg or {}).get("role_gerant") or "").strip()
    if not role_gerant:
        return False
    for role in getattr(utilisateur, "roles", None) or ():
        if getattr(role, "name", None) == role_gerant:
            return True
        if str(getattr(role, "id", "")) == role_gerant:
            return True
    return False


def _contexte_generique(cfg, locale=None):
    """Contexte d'affichage générique : « Mon serveur », monnaie du
    serveur si configurée, sinon Pièces 🪙 par défaut."""
    cfg = dict(cfg or {})
    set_contexte_serveur(cfg, locale=locale)
    cfg["nom_serveur"] = texte_localise(
        "Mon serveur", cle="core.apercu.mon_serveur")
    if not cfg.get("monnaie"):
        cfg["monnaie"] = "🪙"
        cfg.setdefault("nom_monnaie", "Pièce")
        cfg.setdefault("nom_monnaie_pluriel", "Pièces")
    set_contexte_serveur(cfg, cfg["nom_serveur"], locale=locale)
    return cfg


def embed_apercu(type_apercu, cfg=None, locale=None):
    """Embed de démonstration (solde, leaderboard ou boutique).

    Purement fictif : aucune donnée lue ou écrite. Le footer porte
    la mention « Aperçu de démonstration ».
    """
    _contexte_generique(cfg, locale=locale)
    demo = texte_localise("Aperçu de démonstration",
                          cle="core.apercu.demonstration")
    if type_apercu == "solde":
        nom, cash, banque = SOLDE
        embed = creer_embed("banque", auteur=nom,
                            avatar=AVATAR_PIERRE_DURAND,
                            footer_extra=demo)
        embed.add_field(name="💵 Cash", value=montant(cash), inline=True)
        embed.add_field(
            name="🏦 " + texte_localise("Banque", cle="core.apercu.banque"),
            value=montant(banque), inline=True)
        embed.add_field(name="💰 Total",
                        value=f"**{montant(cash + banque)}**", inline=True)
        return embed
    if type_apercu == "leaderboard":
        lignes = "\n".join(
            f"**{rang}.** {nom} • {montant(valeur)}"
            for rang, (nom, valeur) in enumerate(CLASSEMENT, start=1))
        mon_serveur = texte_localise(
            "Mon serveur", cle="core.apercu.mon_serveur")
        page = texte_localise("Page 1/1", cle="core.apercu.page")
        return creer_embed(
            "banque", description="\n\n" + lignes,
            auteur=f"🏦 {mon_serveur} Leaderboard",
            avatar=AVATAR_MON_SERVEUR,
            footer_extra=f"{page} • {demo}")
    if type_apercu == "boutique":
        lignes = []
        for cle, nom_court, prix in BOUTIQUE:
            nom_item = texte_localise(cle.rsplit(".", 1)[-1], cle=cle)
            prix_libelle = texte_localise("Prix", cle="core.apercu.prix")
            lignes.append(
                f"- **{nom_item}** | {prix_libelle} : {montant(prix)}"
                f" | <{nom_court}>")
        note = texte_localise(
            "Pour plus de détails sur un item : utilise "
            "`/boutique catalogue` avec le nom court de l'item",
            cle="core.apercu.note_boutique")
        titre = texte_localise("Catalogue des items",
                               cle="core.apercu.catalogue")
        return creer_embed(
            "boutique", titre=f"🛍️ {titre}",
            description="\n".join(lignes) + f"\n\n*{note}*",
            footer_extra=demo)
    if type_apercu == "blackjack":
        embed = creer_embed(
            "jeux", titre="🃏 Blackjack",
            auteur="Pierre Durand", avatar=AVATAR_PIERRE_DURAND,
            footer_extra=demo)
        embed.add_field(
            name="🎲 " + texte_localise(
                "Mise", cle="core.apercu.blackjack_mise"),
            value=montant(500), inline=True)
        embed.add_field(
            name="🂡 " + texte_localise(
                "Main de Pierre Durand",
                cle="core.apercu.blackjack_main_joueur"),
            value="10 + 9 = **19**", inline=True)
        embed.add_field(
            name="🂠 " + texte_localise(
                "Main du croupier",
                cle="core.apercu.blackjack_main_croupier"),
            value="10 + 7 = **17**", inline=True)
        embed.add_field(
            name="🏆 " + texte_localise(
                "Pierre Durand gagne",
                cle="core.apercu.blackjack_gagne"),
            value="+" + montant(1000), inline=False)
        return embed
    raise ValueError(f"Type d'aperçu inconnu : {type_apercu!r}")
