"""Site public et dashboard web de gestion BoukiBot.

Serveur aiohttp intégré au processus du bot, routé par hôte :
- ``boukibot.example.com`` : site public de présentation, sans donnée de
  serveur ni de joueur et sans accès aux routes du dashboard ;
- ``admin-boukibot.example.com`` : dashboard réservé aux gérants/admins
  de chaque serveur Discord (configuration, économie, boutique,
  salaires, modules et annonces) ;
- hôte inconnu/local : page publique sur ``/`` et dashboard sur
  ``/admin`` pour le développement.

Activation : uniquement si DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET,
DASHBOARD_BASE_URL et SESSION_SECRET sont définis dans l'environnement
(voir dashboard_active). Sinon demarrer_dashboard journalise et ne démarre
rien : le bot fonctionne exactement comme avant.

Sécurité, en résumé :
- OAuth2 Discord (scopes ``identify guilds``), ``state`` à usage unique
  vérifié au retour, aucun token conservé (ni cookie, ni logs, ni session :
  le token d'accès sert le temps du callback puis est oublié).
- Session serveur persistée dans le volume de données (survit aux
  redéploiements, 30 jours glissants renouvelés à chaque visite,
  révocable à la déconnexion) ; le cookie ne
  contient qu'un identifiant de session signé en HMAC-SHA256 avec
  SESSION_SECRET (httponly, SameSite=Lax, Secure si https). Sur disque,
  l'identifiant n'est conservé que sous forme d'empreinte SHA-256.
- Autorisation revérifiée à chaque requête API : le bot doit être présent
  sur le serveur ET l'utilisateur doit être administrateur / « Gérer le
  serveur » (permissions OAuth) OU porter le rôle gérant configuré
  (vérifié en direct via le cache des membres du bot). Sinon 403.
- Jeton CSRF par session, exigé en en-tête ``X-CSRF-Token`` sur toute
  mutation (POST/DELETE), comparé avec hmac.compare_digest.
- Validation stricte des entrées, en-têtes CSP / nosniff / Referrer-Policy /
  Permissions-Policy (+ HSTS quand l'URL configurée est en https),
  erreurs JSON sans stacktrace, aucun secret en dur.

Conformité : pages légales (/confidentialite, /mentions-legales,
/conditions) servies sur les deux hôtes, et section « Mes données » du
dashboard (export JSON / suppression de ses propres données par serveur,
via le module rgpd.py, importé défensivement : 503 propre s'il est absent).

Choix documenté pour l'ajustement de solde : un delta qui ferait passer un
solde sous zéro est *plafonné à zéro* (clamp) plutôt que rejeté en 400 ; la
réponse indique ``clamped: true`` et les soldes finaux.
"""
import asyncio
import gzip
import hashlib
import hmac
import html
import importlib
import json
import logging
import math
import os
import re
import secrets
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlparse

from aiohttp import ClientSession, ClientTimeout, web

import anonymisation
from json_secours import charger_json
from chemins_donnees import chemin_donnees as _chemin_donnees
import statut as statut_bot

try:
    import i18n as _i18n
except Exception:  # module/catalogues absents : repli intégré ci-dessous
    _i18n = None

logger = logging.getLogger("boukibot.dashboard")
anonymisation.installer_filtre_logs(logger)

VARIABLES_REQUISES = (
    "DISCORD_CLIENT_ID",
    "DISCORD_CLIENT_SECRET",
    "DASHBOARD_BASE_URL",
    "SESSION_SECRET",
)

_COOKIE_SESSION = "boukibot_session"
_DUREE_SESSION = 30 * 24 * 3600     # 30 jours glissants, renouvelés
_DUREE_SESSION_MAX = 30 * 24 * 3600  # plafond absolu depuis la connexion
# à chaque visite authentifiée (cookie + session serveur)
# Persistance du renouvellement au plus une fois par heure et par
# session : le cookie, lui, est reposé à chaque visite.
_SEUIL_PERSISTANCE_SESSION = 3600
_DUREE_STATE_OAUTH = 600            # 10 min pour terminer le login Discord
_DISCORD_API = "https://discord.com/api/v10"
_DISCORD_OAUTH = "https://discord.com/oauth2/authorize"
_CLIENT_ID_DEFAUT = "0000000000000000000"
_PERMISSIONS_INVITATION = "309506165824"
_PUBLIC_BASE_URL_DEFAUT = "https://boukibot.example.com"
_ADMIN_BASE_URL_DEFAUT = "https://admin-boukibot.example.com"

_PERM_ADMINISTRATEUR = 0x8
_PERM_GERER_SERVEUR = 0x20

# --- Pages légales -------------------------------------------------------
# Consigne de l'éditeur : contact via Discord uniquement (pseudo
# Bryan_Drouet), ni e-mail ni adresse postale personnels publiés.
# L'hébergeur est OVHcloud : seules ses coordonnées publiques figurent
# dans les mentions légales.
_DATE_MAJ_LEGAL = "18 décembre 2026"
_CONTACT_DISCORD = "via Discord, auprès de Bryan_Drouet"
_HEBERGEUR = ("OVHcloud, 2 rue Kellermann, 59100 Roubaix, France, "
              "tél. 1007 (OVHcloud SAS)")
# Liens légaux : générés par _liens_legaux(langue) (section i18n).

_MODES = ("normal", "rp")
_MODULES_CONFIG = ("crime", "posts", "boutique", "salaires", "jeux")
# Modules « variables » de la base (database.variable_dict) : slut=0, crime=1,
# work=2, rob=3, adventure=4.
_MODULES_VARIABLES = ("slut", "crime", "work", "rob", "adventure")

# ---------------------------------------------------------------------------
# Internationalisation web (FR/EN au minimum, autres langues du catalogue
# dès qu'elles existent, ar en RTL).
#
# Résolution de la langue d'une page. Public/statut/légal (automatique) :
# paramètre ?lang= (formes régionales acceptées, fr-FR, en-US…), en-tête
# Accept-Language du navigateur, français — aucun sélecteur, aucun cookie
# lu ni déposé ; un ?lang= explicite est porté par les liens internes
# pour garder le choix d'une page à l'autre sans cookie.
# Admin (inchangé) : ?lang=, cookie boukibot_langue, Accept-Language,
# français ; le sélecteur de Mon compte pose ?lang=, le serveur répond
# alors avec le cookie de préférence (1 an, SameSite=Lax, pas HttpOnly :
# le JS le relit pour synchroniser localStorage).
#
# Textes : clés web.* cherchées d'abord dans les catalogues locales/*.json
# via i18n.traduire ; si la clé y est absente (catalogue en cours
# d'écriture, langue non traduite), repli sur les textes FR/EN intégrés
# ci-dessous, puis sur le français. Aucune clé manquante ne casse une page
# ni n'affiche la clé brute.
# ---------------------------------------------------------------------------

_COOKIE_LANGUE = "boukibot_langue"
_DUREE_COOKIE_LANGUE = 365 * 24 * 3600
_LANGUES_WEB_DEFAUT = {
    "fr": ("Français", "fr", "ltr"),
    "en": ("English", "en-US", "ltr"),
    "ar": ("العربية", "ar", "rtl"),
}


def _langues_web():
    langues = getattr(_i18n, "LANGUES", None)
    if isinstance(langues, dict) and "fr" in langues and "en" in langues:
        return langues
    return _LANGUES_WEB_DEFAUT


def _code_langue_valide(valeur):
    """Code interne si ``valeur`` désigne une langue connue, sinon None.

    Accepte les formes régionales (en-US, pt-BR, zh-CN…) via la racine.
    Contrairement à i18n.normaliser_langue, une valeur inconnue donne
    None : la résolution peut alors passer à la source suivante au lieu
    de forcer le français.
    """
    if not valeur or not isinstance(valeur, str):
        return None
    racine = valeur.strip().replace("_", "-").split("-")[0].lower()
    return racine if racine in _langues_web() else None


def _sens_langue(langue):
    infos = _langues_web().get(langue) or ()
    return infos[2] if len(infos) > 2 and infos[2] == "rtl" else "ltr"


def _attributs_html(langue):
    """``lang="fr"`` (et ``dir="rtl"`` uniquement si la langue l'exige)."""
    if _sens_langue(langue) == "rtl":
        return f'lang="{langue}" dir="rtl"'
    return f'lang="{langue}"'


# Textes web intégrés : clé -> (français, anglais). Le français est la
# source et le repli ; l'anglais garantit FR/EN même sans catalogue.
# Certaines valeurs contiennent du HTML voulu (liens, <code>, <span>) :
# elles ne sont insérées telles quelles que via _texte_web brut, jamais
# avec des données utilisateur non échappées.
_TEXTES_WEB = {
    "web.commun.aller_contenu": ("Aller au contenu principal",
                                 "Skip to main content"),
    "web.commun.langue": ("Langue", "Language"),
    "web.commun.langue_appliquer": ("Appliquer la langue",
                                    "Apply language"),
    "web.commun.nav_principale": ("Navigation principale", "Main navigation"),
    "web.commun.fonctionnalites": ("Fonctionnalités", "Features"),
    "web.commun.commandes": ("Commandes", "Commands"),
    "web.commun.panel": ("Panel", "Panel"),
    "web.commun.statut": ("Statut", "Status"),
    "web.commun.espace_gerants": ("Connexion", "Login"),
    "web.commun.panel_gestion": ("Panel de gestion", "Management panel"),
    "web.commun.pages_legales": ("Pages légales", "Legal pages"),
    "web.commun.confidentialite": ("Confidentialité", "Privacy"),
    "web.commun.mentions_legales": ("Mentions légales", "Legal notice"),
    "web.commun.conditions": ("Conditions d'utilisation", "Terms of use"),
    "web.commun.contact_hebergement": ("Contact et hébergement",
                                       "Contact and hosting"),
    "web.commun.contact": ("Contact : Discord, auprès de Bryan_Drouet",
                           "Contact: Discord, Bryan_Drouet"),
    "web.commun.hebergement": ("Hébergement : OVHcloud",
                               "Hosting: OVHcloud"),
    "web.commun.statut_bot": ("Statut du bot", "Bot status"),
    "web.commun.retour_accueil": ("Retour à l'accueil", "Back to home"),
    "web.commun.erreur": ("Erreur.", "Error."),
    "web.commun.pied_public": (
        "bot d'économie Discord. Créé au Boukistan.",
        "Discord economy bot. Created in Boukistan."),
    "web.commun.pied_legal": (
        "bot d'économie Discord, site public et dashboard de gestion.",
        "Discord economy bot, public website and management dashboard."),
    "web.commun.pied_admin": ('dashboard réservé aux gérants ; « Mes données » pour chaque membre.', 'dashboard for managers; “My data” for every member.'),
    "web.commun.pied_aide_help": (
        "Tape <code>/help</code> dans Discord pour commencer.",
        "Type <code>/help</code> in Discord to get started."),
    "web.public.meta_description": (
        "{nom}, bot d'économie Discord : banque, salaires, boutique, "
        "jeux et classement. Personnalisable par serveur.",
        "{nom}, Discord economy bot: bank, salaries, shop, games and "
        "leaderboard. Customisable per server."),
    "web.public.titre": ("Bot d'économie Discord", "Discord economy bot"),
    "web.public.hero_titre": (
        'Une économie pour ton <span class="accent">serveur Discord</span>',
        'An economy for your <span class="accent">Discord server</span>'),
    "web.public.hero_accroche": ('Banque, boutique et jeux. Créé au Boukistan.', 'Bank, shop and games. Made in Boukistan.'),
    "web.public.ajouter_serveur": ("Ajouter à mon serveur",
                                   "Add to my server"),
    "web.public.commandes_intro": (
        "Cherche ou parcours les commandes.",
        "Search or browse the commands."),
    "web.public.sim_vide": ("Aucune commande choisie pour l'instant.",
                            "No command chosen yet."),
    "web.public.sim_disponibles": ("Commandes disponibles",
                                   "Available commands"),
    "web.public.sim_aucune": ("Aucune commande ne correspond.",
                              "No command matches."),
    "web.public.sim_label": ("Chercher une commande",
                             "Search for a command"),
    "web.public.sim_placeholder": ("Chercher une commande…",
                                   "Search for a command…"),
    "web.public.toutes_commandes": ("Toutes les commandes (32)",
                                    "All commands (32)"),
    "web.public.copier": ("Copier la commande", "Copy command"),
    "web.public.fermer": ("Fermer", "Close"),
    "web.public.exemple": ("Exemple", "Example"),
    "web.public.copie": ("Copié !", "Copied!"),
    "web.public.copie_echec": ("Copie impossible", "Copy failed"),
    "web.public.opensource_titre": (
        "Open source, modifiable librement",
        "Open source, free to modify"),
    "web.public.opensource_texte": (
        "PolyForm Noncommercial : vente interdite.",
        "PolyForm Noncommercial: no selling."),
    "web.public.opensource_star": ("★ Star sur GitHub",
                                   "★ Star on GitHub"),
    "web.public.opensource_compteur": (
        "{stars} stars et {forks} forks sur GitHub",
        "{stars} stars and {forks} forks on GitHub"),
    "web.statut.meta_description": (
        "État de {nom} : shards, latence, serveurs et temps de "
        "fonctionnement.",
        "{nom} status: shards, latency, servers and uptime."),
    "web.statut.phrase_etat": ("{nom} est {etat}.", "{nom} is {etat}."),
    "web.statut.en_ligne": ("en ligne", "online"),
    "web.statut.partiellement": ("partiellement en ligne",
                                 "partially online"),
    "web.statut.demarrage": ("en démarrage", "starting up"),
    "web.statut.connecte": ("connecté", "connected"),
    "web.statut.deconnecte": ("déconnecté", "disconnected"),
    "web.statut.serveurs": ("Serveurs", "Servers"),
    "web.statut.en_ligne_depuis": ("En ligne depuis", "Online for"),
    "web.statut.version": ("Version", "Version"),
    "web.statut.latence": ("Latence", "Latency"),
    "web.statut.etat": ("État", "State"),
    "web.statut.verifie": ("Dernière vérification : {date}.",
                           "Last checked: {date}."),
    "web.statut.latence_24h": ("Latence des dernières 24 h",
                               "Latency over the last 24 hours"),
    "web.statut.latence_vide": (
        "Mesures en cours de collecte.",
        "Measurements being collected."),
    "web.statut.latence_resume": (
        "Min {min} · Moy. {moy} · Max {max} ms",
        "Min {min} · Avg {moy} · Max {max} ms"),
    "web.statut.latence_aide": (
        "Maintiens pour voir le relevé.",
        "Press and hold to see a reading."),
    "web.erreur.retour": ("Retour", "Back"),
    "web.erreur.introuvable": ("Page introuvable.", "Page not found."),
    "web.erreur.interne": ("Erreur interne.", "Internal error."),
    "web.erreur.indisponible": (
        "Temporairement indisponible, réessaie dans un instant.",
        "Temporarily unavailable, try again in a moment."),
    "web.erreur.generique": ("Une erreur est survenue.",
                             "Something went wrong."),
    "web.legal.titre_confidentialite": ("Politique de confidentialité",
                                        "Privacy policy"),
    "web.legal.titre_mentions": ("Mentions légales", "Legal notice"),
    "web.legal.titre_conditions": ("Conditions d'utilisation",
                                   "Terms of use"),
    "web.legal.maj": ("Dernière mise à jour : {date}.",
                      "Last updated: {date}."),
    "web.legal.date_maj": ("18 décembre 2026", "18 December 2026"),
    "web.admin.sous_titre": ("Dashboard de gestion pour les gérants",
                             "Management dashboard for managers"),
    "web.admin.utilisateur_aria": ("Utilisateur connecté", "Signed-in user"),
    "web.admin.deconnexion": ("Se déconnecter", "Sign out"),
    "web.admin.chargement": ("Chargement du dashboard…",
                             "Loading the dashboard…"),
    "web.admin.connexion_titre": ("Connexion", "Sign in"),
    "web.admin.connexion_texte": (
        "Gère tes serveurs via Discord.",
        "Manage your servers via Discord."),
    "web.admin.connexion_bouton": ("Se connecter avec Discord",
                                   "Sign in with Discord"),
    "web.admin.serveurs_titre": ("Tes serveurs gérables",
                                 "Servers you can manage"),
    "web.admin.aucun_serveur": ('Aucun serveur gérable. Vérifie le bot et tes droits.', 'No manageable server. Check the bot and your rights.'),
    "web.admin.mes_donnees": ("Mes données", "My data"),
    "web.admin.mon_compte": ("Mon compte", "My account"),
    "web.admin.compte_profil": ("Profil Discord", "Discord profile"),
    "web.admin.compte_langue": ("Langue de l'interface",
                                "Interface language"),
    "web.admin.compte_brouillon": ('Brouillon gardé sur cet appareil.', 'Draft kept on this device.'),
    "web.admin.mes_donnees_aide": ('Export ou suppression.', 'Export or deletion.'),
    "web.admin.politique_confidentialite": (
        "politique de confidentialité", "privacy policy"),
    "web.admin.serveur": ("Serveur", "Server"),
    "web.admin.mes_donnees_aucun": ('Aucun serveur avec le bot.', 'No server with the bot.'),
    "web.admin.exporter": ("Exporter mes données (JSON)",
                           "Export my data (JSON)"),
    "web.admin.supprimer": ("Supprimer mes données", "Delete my data"),
    "web.admin.confirmation_titre": (
        "Supprimer définitivement tes données ?",
        "Permanently delete your data?"),
    "web.admin.confirmation_avant": (
        "Tes soldes, ton inventaire et tes délais sur",
        "Your balances, inventory and cooldowns on"),
    "web.admin.confirmation_apres": ('seront effacés pour de bon.', 'will be erased for good.'),
    "web.admin.confirmation_saisie": (
        "Tape SUPPRIMER pour confirmer", "Type SUPPRIMER to confirm"),
    "web.admin.supprimer_definitivement": ("Supprimer définitivement",
                                           "Delete permanently"),
    "web.admin.annuler": ("Annuler", "Cancel"),
    "web.admin.retour_serveurs": ("← Serveurs", "← Servers"),
    "web.admin.sections_aria": ("Sections du dashboard",
                                "Dashboard sections"),
    "web.admin.onglet_configuration": ("Configuration", "Configuration"),
    "web.admin.onglet_economie": ("Économie", "Economy"),
    "web.admin.onglet_boutique": ("Boutique", "Shop"),
    "web.admin.onglet_salaires": ("Salaires", "Salaries"),
    "web.admin.onglet_modules": ("Modules", "Modules"),
    "web.admin.onglet_annonce": ("Annonce", "Announcement"),
    "web.admin.onglet_presence": ("Présence", "Presence"),
    "web.config.mode": ("Mode", "Mode"),
    "web.config.mode_generique": ("Générique", "Generic"),
    "web.config.mode_normal": ('Normal — MP possibles', 'Normal — DMs allowed'),
    "web.config.mode_rp": ('RP — serveur uniquement', 'RP — server only'),
    "web.config.mode_aide": ('Normal : MP. RP : serveur uniquement.', 'Normal: DMs. RP: server only.'),
    "web.config.langue_serveur": ("Langue du serveur", "Server language"),
    "web.config.langue_auto": ("Automatique", "Automatic"),
    "web.config.nom_serveur": ("Nom du serveur", "Server name"),
    "web.config.nom_monnaie": ("Nom de la monnaie", "Currency name"),
    "web.config.pluriel_monnaie": ('Pluriel (vide = nom + s)', 'Plural (empty = name + s)'),
    "web.config.emoji_monnaie": ('Emoji monnaie', 'Currency emoji'),
    "web.config.role_gerant": ("Rôle gérant", "Manager role"),
    "web.config.role_mafieux": ("Rôle mafieux", "Mafia role"),
    "web.config.role_banque": ("Rôle banque", "Bank role"),
    "web.config.role_ping": ("Rôle pingé aux annonces",
                             "Role pinged for announcements"),
    "web.config.salon_annonces": ("Salon d'annonces",
                                  "Announcements channel"),
    "web.config.salon_logs": ("Salon de logs", "Logs channel"),
    "web.config.salon_posts": ("Salon des posts", "Posts channel"),
    "web.config.emoji_succes": ("Emoji succès", "Success emoji"),
    "web.config.emoji_erreur": ("Emoji erreur", "Error emoji"),
    "web.config.modules_actives": ("Modules activés", "Enabled modules"),
    "web.config.module_crime": ("Crime", "Crime"),
    "web.config.module_posts": ("Posts", "Posts"),
    "web.config.module_boutique": ("Boutique", "Shop"),
    "web.config.module_salaires": ("Salaires", "Salaries"),
    "web.config.module_jeux": ("Jeux", "Games"),
    "web.config.enregistrer": ("Enregistrer la configuration",
                               "Save configuration"),
    "web.admin.ajouter_solde": ('Ajouter un solde', 'Add a balance'),
    "web.admin.solde_aide": ("L'argent d'un membre : cash + banque.", "A member's money: cash + bank."),
    "web.admin.aide_user_id": ('Le membre concerné, ou colle son ID Discord.', 'The member concerned, or paste their Discord ID.'),
    "web.admin.aide_delta_cash": ('En cash, négatif pour retirer.', 'Cash, negative to remove.'),
    "web.admin.aide_delta_banque": ('En banque, négatif pour retirer.', 'Bank, negative to remove.'),
    "web.admin.classement_aide": ('Les 10 plus grosses fortunes du serveur.', "The server's 10 biggest fortunes."),
    "web.admin.aide_item_nom": ('Le nom court tapé dans les commandes.', 'The short name typed in commands.'),
    "web.admin.aide_item_affichage": ('Le nom montré aux membres.', 'The name shown to members.'),
    "web.admin.aide_prix": ('Le prix payé par le membre.', 'The price paid by the member.'),
    "web.admin.aide_item_description": ('Une phrase montrée dans la boutique.', 'One sentence shown in the shop.'),
    "web.admin.aide_stock": ('Vide = stock illimité.', 'Empty = unlimited stock.'),
    "web.admin.aide_quantite_max": ('Vide = pas de limite par membre.', 'Empty = no limit per member.'),
    "web.admin.aide_roles_requis": ('Le membre doit déjà avoir ces rôles.', 'The member must already have these roles.'),
    "web.admin.aide_roles_donnes": ("Rôles donnés quand l'item est acheté.", 'Roles given when the item is bought.'),
    "web.admin.aide_roles_retires": ("Rôles retirés quand l'item est acheté.", 'Roles removed when the item is bought.'),
    "web.admin.aide_roles_exclus": ('Avec ces rôles, achat impossible.', 'With these roles, buying is impossible.'),
    "web.admin.aide_salaire_role": ('Les membres avec ce rôle touchent le salaire.', 'Members with this role get the salary.'),
    "web.admin.aide_salaire_montant": ('Montant versé à chaque période.', 'Amount paid each period.'),
    "web.admin.aide_annonce_titre": ("Le titre en haut de l'annonce.", 'The title at the top of the announcement.'),
    "web.admin.aide_annonce_message": ('Le texte envoyé aux membres.', 'The text sent to members.'),
    "web.admin.aide_mes_donnees_serveur": ('Le serveur de tes données à exporter ou supprimer.', 'The server of your data to export or delete.'),
    "web.admin.aide_confirmation_saisie": ('Tape SUPPRIMER pour confirmer.', 'Type SUPPRIMER to confirm.'),
    "web.config.aide_langue": ('La langue des réponses du bot sur ce serveur.', "The bot's reply language on this server."),
    "web.config.aide_nom_serveur": ('Le nom affiché dans les réponses du bot.', "The name shown in the bot's replies."),
    "web.config.aide_nom_monnaie": ("Le nom de l'argent de ton serveur.", "The name of your server's money."),
    "web.config.aide_pluriel_monnaie": ('Vide = nom de la monnaie + s.', 'Empty = currency name + s.'),
    "web.config.aide_emoji_monnaie": ("L'emoji affiché à côté des montants.", 'The emoji shown next to amounts.'),
    "web.config.aide_role_gerant": ('Ce rôle peut gérer le bot sur ce serveur.', 'This role can manage the bot on this server.'),
    "web.config.aide_role_mafieux": ('Le rôle lié aux activités mafieuses.', 'The role tied to mafia activities.'),
    "web.config.aide_role_banque": ('Le rôle lié à la banque du serveur.', 'The role tied to the server bank.'),
    "web.config.aide_role_ping": ('Ce rôle est mentionné à chaque annonce.', 'This role is mentioned in every announcement.'),
    "web.config.aide_salon_annonces": ('Là où le bot publie les annonces.', 'Where the bot posts announcements.'),
    "web.config.aide_salon_logs": ('Là où le bot écrit son journal.', 'Where the bot writes its log.'),
    "web.config.aide_salon_posts": ('Là où les membres publient leurs posts.', 'Where members publish their posts.'),
    "web.config.aide_emoji_succes": ("L'emoji affiché quand ça marche.", 'The emoji shown when it works.'),
    "web.config.aide_emoji_erreur": ("L'emoji affiché quand ça échoue.", 'The emoji shown when it fails.'),
    "web.config.modules_aide": ('Active ou coupe chaque partie du bot.', 'Turn each part of the bot on or off.'),
    "web.config.module_crime_aide": ('Vols entre membres.', 'Robberies between members.'),
    "web.config.module_posts_aide": ('Posts des membres.', 'Member posts.'),
    "web.config.module_boutique_aide": ('Items à acheter.', 'Items to buy.'),
    "web.config.module_salaires_aide": ('Revenu selon le rôle.', 'Income based on role.'),
    "web.config.module_jeux_aide": ('Blackjack, roulette, jeux.', 'Blackjack, roulette, games.'),
    "web.admin.ajuster_solde": ("Ajuster un solde", "Adjust a balance"),
    "web.admin.user_id": ("ID Discord de l'utilisateur",
                          "User's Discord ID"),
    "web.admin.delta_cash": ('Delta cash (négatif possible)', 'Cash delta (may be negative)'),
    "web.admin.delta_banque": ("Delta banque", "Bank delta"),
    "web.admin.appliquer": ("Appliquer", "Apply"),
    "web.admin.classement_titre": ("Classement (10 premiers)",
                                   "Leaderboard (top 100)"),
    "web.admin.classement_caption": ('Clique une ligne pour ajuster.', 'Click a row to adjust.'),
    "web.admin.membre": ("Membre", "Member"),
    "web.admin.banque": ("Banque", "Bank"),
    "web.admin.creer_item": ("Créer un item", "Create an item"),
    "web.admin.item_nom": ("Nom court (un seul mot)",
                           "Short name (one word)"),
    "web.admin.item_affichage": ("Nom d'affichage", "Display name"),
    "web.admin.prix": ("Prix", "Price"),
    "web.admin.description": ("Description", "Description"),
    "web.admin.stock": ("Stock (vide = illimité)",
                        "Stock (empty = unlimited)"),
    "web.admin.quantite_max": ('Quantité max (vide = illimité)', 'Max quantity (empty = unlimited)'),
    "web.admin.creer_item_bouton": ("Créer l'item", "Create item"),
    "web.admin.items": ("Items", "Items"),
    "web.admin.ajouter_role_salaire": ("Ajouter un rôle à salaire",
                                       "Add a salary role"),
    "web.admin.role_id": ("Rôle", "Role"),
    "web.admin.roles_requis": ("Rôles requis pour acheter",
                               "Roles required to buy"),
    "web.admin.roles_donnes": ("Rôles donnés à l'achat",
                               "Roles given on purchase"),
    "web.admin.roles_retires": ("Rôles retirés à l'achat",
                                "Roles removed on purchase"),
    "web.admin.roles_exclus": ("Rôles exclus (ne peuvent pas acheter)",
                               "Excluded roles (cannot buy)"),
    "web.admin.salaire": ("Salaire", "Salary"),
    "web.admin.ajouter": ("Ajouter", "Add"),
    "web.admin.roles_salaire": ("Rôles à salaire", "Salary roles"),
    "web.admin.variables_modules": ("Variables des modules",
                                    "Module variables"),
    "web.admin.modules_aide": ('Délais en minutes, % en pourcentage.', 'Cooldowns in minutes, % as percent.'),
    "web.admin.publier_annonce": ("Publier une annonce",
                                  "Publish an announcement"),
    "web.admin.annonce_aide": ("Envoyée dans le salon d'annonces.", 'Sent to the announcements channel.'),
    "web.admin.titre": ("Titre", "Title"),
    "web.admin.message": ("Message", "Message"),
    "web.admin.publier": ("Publier", "Publish"),
    "web.admin.presence_titre": ("Présence (« joue à ») du bot",
                                 "Bot presence (“playing”)"),
    "web.admin.presence_aide": ('Un texte par ligne. {serveurs}, {monnaie}.', 'One text per line. {serveurs}, {monnaie}.'),
    "web.admin.presence_label": ('Textes en rotation (12 max)', 'Rotating texts (12 max)'),
    "web.admin.presence_placeholder": (
        "playing|/help • l'économie de ton serveur\n"
        "watching|les {monnaie} de {serveurs}",
        "playing|/help • your server economy\n"
        "watching|the {monnaie} of {serveurs}"),
    "web.admin.enregistrer_presence": ("Enregistrer la présence",
                                       "Save presence"),
    "web.admin.presence_defaut": ("Revenir à la rotation par défaut",
                                  "Back to the default rotation"),
    "web.admin.presence_lecture_seule": ('Lecture seule ici.', 'Read-only here.'),
    "web.admin.fermer_message": ("Fermer le message", "Close message"),
    "web.admin.rail_aria": ("Tes serveurs", "Your servers"),
    "web.admin.rail_accueil": ("Accueil du panel", "Panel home"),
    "web.admin.rail_ajouter": ("Ajouter BoukiBot à un serveur",
                                "Add BoukiBot to a server"),
    "web.admin.sans_bot": ("Sans BoukiBot", "Without BoukiBot"),
    "web.admin.ajouter": ("Ajouter", "Add"),
    "web.admin.recherche_placeholder": ("Rechercher…", "Search…"),
    "web.admin.cat_serveur": ("Serveur", "Server"),
    "web.admin.cat_economie": ("Économie", "Economy"),
    "web.admin.cat_animation": ("Animation", "Engagement"),
    "web.admin.cat_avance": ("Réglages avancés", "Advanced settings"),
    "web.admin.menu_modules": ("Modules", "Modules"),
    "web.admin.fermer_menu": ("Fermer le menu", "Close menu"),
    "web.admin.accroche_configuration": (
        "Réglages de ton serveur.", "Your server settings."),
    "web.admin.accroche_economie": (
        "Soldes des membres.", "Member balances."),
    "web.admin.accroche_boutique": (
        "Items à acheter.", "Items to buy."),
    "web.admin.accroche_salaires": (
        "Revenus par rôle.", "Income by role."),
    "web.admin.accroche_modules": (
        "Réglages des activités.", "Activity settings."),
    "web.admin.accroche_annonce": (
        "Message dans ton salon d'annonces.",
        "Message in your announcements channel."),
    "web.admin.accroche_presence": (
        "Statut du bot.", "Bot status."),
    "web.admin.module_actif": ("Module actif", "Module enabled"),
    "web.admin.apercu": ("Aperçu", "Preview"),
    "web.admin.apercu_vide": ("Ton aperçu apparaîtra ici.",
                               "Your preview will appear here."),
    "web.admin.modeles": ("Modèles de démarrage", "Starter templates"),
    "web.admin.modele_generique": ("Serveur générique", "Generic server"),
    "web.admin.modele_rp": ("Serveur RP", "RP server"),
    "web.admin.modele_item": ("Item d'exemple", "Example item"),
    "web.admin.modele_annonce": ("Annonce d'exemple",
                                  "Example announcement"),
    "web.admin.modele_presence": ("Présences d'exemple",
                                   "Example presences"),
    "web.admin.section_identite": ("Identité", "Identity"),
    "web.admin.section_monnaie": ("Monnaie", "Currency"),
    "web.admin.section_roles": ("Rôles", "Roles"),
    "web.admin.section_salons": ("Salons et emojis",
                                   "Channels and emojis"),
}


def _texte_web(cle, langue="fr", defaut=None, **valeurs):
    """Texte web.<…> : catalogue i18n, sinon intégré EN, sinon français.

    ``defaut`` peut fournir une paire (fr, en) locale (ex. descriptions
    des commandes) pour les clés hors _TEXTES_WEB.
    """
    langue = _code_langue_valide(langue) or "fr"
    if _i18n is not None:
        # Catalogue seulement si la clé existe dans la langue demandée :
        # sinon traduire() servirait son repli français et masquerait
        # l'anglais intégré tant que le catalogue EN est incomplet.
        try:
            catalogue = _i18n.catalogue(langue)
        except Exception:
            catalogue = {}
        if isinstance(catalogue, dict) and cle in catalogue:
            try:
                texte = _i18n.traduire(cle, langue, **valeurs)
            except Exception:
                texte = None
            if isinstance(texte, str) and texte and texte != cle:
                return texte
        elif langue not in ("fr", "en"):
            # Autre langue sans traduction : français du catalogue si
            # présent, sinon français intégré ci-dessous.
            try:
                texte = _i18n.traduire(cle, "fr", **valeurs)
            except Exception:
                texte = None
            if isinstance(texte, str) and texte and texte != cle:
                return texte
    paire = defaut if isinstance(defaut, (tuple, list)) \
        else _TEXTES_WEB.get(cle)
    if paire:
        texte = paire[1] if langue == "en" and len(paire) > 1 \
            and paire[1] else paire[0]
    elif isinstance(defaut, str):
        texte = defaut
    else:
        texte = cle.rsplit(".", 1)[-1]
    for nom, valeur in valeurs.items():
        texte = texte.replace("{" + nom + "}", str(valeur))
    return texte


def _t_html(cle, langue="fr", defaut=None, **valeurs):
    """_texte_web échappé pour insertion HTML (texte ou attribut)."""
    return html.escape(_texte_web(cle, langue, defaut, **valeurs),
                       quote=True)


def _suffixe_langue(langue, toujours=False):
    # toujours : ?lang= explicite sur page publique sans cookie, le
    # paramètre porte le choix même pour le français (sinon
    # Accept-Language reprendrait la main à la page suivante).
    return f"?lang={langue}" if toujours or langue != "fr" else ""


def _avec_langue(url, langue, toujours=False):
    """URL + ?lang= (cookie non partagé entre hôtes)."""
    if langue == "fr" and not toujours:
        return url
    return url + ("&" if "?" in url else "?") + f"lang={langue}"


# Page d'erreur autonome : CSS/JS inline (elle doit s'afficher même
# quand le reste du site ne répond pas, ex. 503 de déploiement côté
# proxy). Aucune navbar, aucun footer, aucun bouton info : juste une
# carte centrée façon modal, le code, un texte court, deux boutons.
# Tokens repris du système de design (_CSS_BASE).
_CSS_ERREUR = """
:root { color-scheme:dark; --fond:#0a100b; --panneau:#111a12;
  --vert:#35c759; --rouge:#ff6b5e; --texte:#f0f4ee; --muet:#aebfae;
  --sombre:#071008; --bord:#2a3d2c; --bord-fort:#6f9a72;
  --rayon-l:16px; --rayon-rond:999px; --cible:44px; }
* { box-sizing:border-box;
  -webkit-tap-highlight-color:transparent; }
body { margin:0; min-height:100dvh; display:grid; place-items:center;
  padding:1rem; background:var(--fond); color:var(--texte);
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,
    "Helvetica Neue",Arial,sans-serif; line-height:1.55; }
.carte-erreur { width:min(100%,26rem); min-width:0; background:var(--panneau);
  border:1px solid var(--bord); border-radius:var(--rayon-l);
  padding:1.5rem; display:flex; flex-direction:column;
  gap:1rem; text-align:center; }
.code-erreur { margin:0; color:var(--rouge); font-weight:800;
  font-size:clamp(3.5rem,18vw,5rem); line-height:1; }
.texte-erreur { margin:0; color:var(--muet); min-width:0;
  overflow-wrap:anywhere; }
.actions-erreur { display:flex; flex-direction:column; gap:.75rem; }
.actions-erreur a { display:inline-flex; align-items:center;
  justify-content:center; min-height:var(--cible);
  padding:.75rem 1rem; border-radius:var(--rayon-rond);
  font-weight:700; text-decoration:none; }
.bouton-retour { border:1px solid var(--bord-fort); color:var(--texte); }
.bouton-accueil { background:var(--vert); color:var(--sombre); }
.actions-erreur a { outline:3px solid transparent; outline-offset:2px;
  transition:outline-color 160ms ease; }
.actions-erreur a:focus:not(:focus-visible) { outline-color:transparent; }
.actions-erreur a:focus-visible { outline-color:var(--vert); }
@media (prefers-reduced-motion: reduce) {
  .actions-erreur a { transition:none; } }
@media (min-width:561px) {
  .actions-erreur { flex-direction:row; }
  .actions-erreur a { flex:1; }
}
"""

# CSP de la page erreur : tout est inline, rien d'externe.
_CSP_ERREUR = ("default-src 'none'; style-src 'unsafe-inline'; "
               "script-src 'unsafe-inline'; base-uri 'none'; "
               "form-action 'none'; frame-ancestors 'none'")


def _page_erreur_html(status, langue="fr", url_accueil="/",
                      nom_bot="BoukiBot"):
    """Page d'erreur épurée : carte centrée, code, texte, 2 boutons."""
    status = int(status)
    if status == 404:
        cle = "web.erreur.introuvable"
    elif status == 500:
        cle = "web.erreur.interne"
    elif status in (502, 503, 504):
        cle = "web.erreur.indisponible"
    else:
        cle = "web.erreur.generique"
    accueil = html.escape(url_accueil, quote=True)
    return f"""<!doctype html>
<html {_attributs_html(langue)}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0a100b">
<meta name="robots" content="noindex">
<title>{status} — {html.escape(nom_bot)}</title>
<style>{_CSS_ERREUR}</style>
</head>
<body>
<main class="carte-erreur">
  <p class="code-erreur">{status}</p>
  <p class="texte-erreur">{_t_html(cle, langue)}</p>
  <div class="actions-erreur">
    <a class="bouton-retour" id="bouton-retour" href="{accueil}">{
        _t_html("web.erreur.retour", langue)}</a>
    <a class="bouton-accueil" href="{accueil}">{
        _t_html("web.commun.retour_accueil", langue)}</a>
  </div>
</main>
<script>
document.getElementById("bouton-retour")
  .addEventListener("click", function (e) {{
    if (window.history.length > 1) {{
      e.preventDefault();
      window.history.back();
    }}
  }});
</script>
</body>
</html>
"""


def _liens_legaux(langue="fr", toujours=False, separateurs=True):
    suffixe = _suffixe_langue(langue, toujours)
    point = '<span aria-hidden="true"> · </span>' if separateurs else ""
    return (
        f'<nav class="liens-legaux" '
        f'aria-label="{_t_html("web.commun.pages_legales", langue)}">'
        f'<a href="/confidentialite{suffixe}">'
        f'{_t_html("web.commun.confidentialite", langue)}</a>'
        + point
        + f'<a href="/mentions-legales{suffixe}">'
        f'{_t_html("web.commun.mentions_legales", langue)}</a>'
        + point
        + f'<a href="/conditions{suffixe}">'
        f'{_t_html("web.commun.conditions", langue)}</a></nav>')


_DRAPEAUX_LANGUES = {
    # Drapeaux SVG intégrés : aucun emoji drapeau, donc aucun rendu
    # cassé sur les PC sans police emoji couleur. Formes simplifiées,
    # lisibles en 24×16 px, aucune ressource externe.
    "": ('<circle cx="12" cy="8" r="6.5" fill="none" '
         'stroke="currentColor" stroke-width="1.6"/>'
         '<path d="M5.5 8h13M12 1.5c-4 4.3-4 8.7 0 13'
         'M12 1.5c4 4.3 4 8.7 0 13" fill="none" '
         'stroke="currentColor" stroke-width="1.3"/>'),
    "fr": ('<rect width="8" height="16" fill="#0055a4"/>'
           '<rect x="8" width="8" height="16" fill="#fff"/>'
           '<rect x="16" width="8" height="16" fill="#ef4135"/>'),
    "en": ('<rect width="24" height="16" fill="#fff"/>'
           '<path d="M0 1.2h24M0 3.7h24M0 6.2h24M0 8.7h24'
           'M0 11.2h24M0 13.7h24" stroke="#b22234" '
           'stroke-width="1.25"/>'
           '<rect width="11" height="8.6" fill="#3c3b6e"/>'
           '<g fill="#fff"><circle cx="2" cy="2" r=".7"/>'
           '<circle cx="5.5" cy="2" r=".7"/>'
           '<circle cx="9" cy="2" r=".7"/>'
           '<circle cx="3.7" cy="4.3" r=".7"/>'
           '<circle cx="7.3" cy="4.3" r=".7"/>'
           '<circle cx="2" cy="6.6" r=".7"/>'
           '<circle cx="5.5" cy="6.6" r=".7"/>'
           '<circle cx="9" cy="6.6" r=".7"/></g>'),
    "es": ('<rect width="24" height="16" fill="#aa151b"/>'
           '<rect y="4" width="24" height="8" fill="#f1bf00"/>'),
    "de": ('<rect width="24" height="5.34" fill="#000"/>'
           '<rect y="5.33" width="24" height="5.34" fill="#dd0000"/>'
           '<rect y="10.66" width="24" height="5.34" fill="#ffce00"/>'),
    "pt": ('<rect width="9.6" height="16" fill="#046a38"/>'
           '<rect x="9.6" width="14.4" height="16" fill="#da291c"/>'
           '<circle cx="9.6" cy="8" r="3.2" fill="#ffe900"/>'),
    "it": ('<rect width="8" height="16" fill="#009246"/>'
           '<rect x="8" width="8" height="16" fill="#fff"/>'
           '<rect x="16" width="8" height="16" fill="#ce2b37"/>'),
    "nl": ('<rect width="24" height="5.34" fill="#ae1c28"/>'
           '<rect y="5.33" width="24" height="5.34" fill="#fff"/>'
           '<rect y="10.66" width="24" height="5.34" fill="#21468b"/>'),
    "pl": ('<rect width="24" height="8" fill="#fff"/>'
           '<rect y="8" width="24" height="8" fill="#dc143c"/>'),
    "ru": ('<rect width="24" height="5.34" fill="#fff"/>'
           '<rect y="5.33" width="24" height="5.34" fill="#0039a6"/>'
           '<rect y="10.66" width="24" height="5.34" fill="#d52b1e"/>'),
    "ja": ('<rect width="24" height="16" fill="#fff"/>'
           '<circle cx="12" cy="8" r="4" fill="#bc002d"/>'),
    "ko": ('<rect width="24" height="16" fill="#fff"/>'
           '<path d="M7.5 8a4.5 4.5 0 0 1 9 0 2.25 2.25 0 0 1-4.5 0'
           'A2.25 2.25 0 0 0 7.5 8Z" fill="#cd2e3a"/>'
           '<path d="M16.5 8a4.5 4.5 0 0 1-9 0 2.25 2.25 0 0 1 4.5 0'
           'A2.25 2.25 0 0 0 16.5 8Z" fill="#0047a0"/>'
           '<path d="M3 3l2 1.3M3.7 2l2 1.3M19 12.7l2 1.3'
           'M19.7 11.7l2 1.3" stroke="#000" stroke-width="1.1"/>'),
    "zh": ('<rect width="24" height="16" fill="#de2910"/>'
           '<g fill="#ffde00"><circle cx="4" cy="4" r="1.7"/>'
           '<circle cx="8.5" cy="2" r=".8"/>'
           '<circle cx="10" cy="4.5" r=".8"/>'
           '<circle cx="10" cy="7.5" r=".8"/>'
           '<circle cx="8.5" cy="9.5" r=".8"/></g>'),
    "ar": ('<rect width="24" height="5.34" fill="#000"/>'
           '<rect y="5.33" width="24" height="5.34" fill="#fff"/>'
           '<rect y="10.66" width="24" height="5.34" fill="#007a3d"/>'
           '<path d="M0 0l9 8-9 8Z" fill="#ce1126"/>'),
}


def _drapeau_langue(code):
    """Drapeau SVG décoratif d'une langue (``""`` = automatique)."""
    formes = _DRAPEAUX_LANGUES.get(code)
    if formes is None:
        return ""
    classe = "drapeau-langue" + (" drapeau-langue-auto" if code == "" else "")
    return (f'<span class="{classe}" aria-hidden="true">'
            '<svg viewBox="0 0 24 16" focusable="false">'
            f'{formes}</svg></span>')


def _liste_deroulante(identifiant, options, valeur="",
                      etiquette_id=None, brouillon=False):
    """Liste déroulante maison (aucun <select> natif visible).

    ``options`` : liste de (valeur, libellé), (valeur, libellé, lang)
    ou (valeur, libellé, lang, préfixe HTML interne de confiance).
    La valeur vit dans un champ caché portant ``identifiant`` ; le bouton
    et les options sont rendus dans le thème, /static/langue.js branche
    l'ouverture, le clavier et la sélection (événement change émis).
    """
    libelle_actuel = ""
    prefixe_actuel = ""
    boutons = []
    for option in options:
        code, libelle = option[0], option[1]
        lang = option[2] if len(option) > 2 else None
        prefixe = option[3] if len(option) > 3 else ""
        choisi = code == valeur
        if choisi:
            libelle_actuel = libelle
            prefixe_actuel = prefixe
        boutons.append(
            f'<button type="button" class="liste-option" role="option" '
            f'data-valeur="{html.escape(code, quote=True)}" '
            f'aria-selected="{"true" if choisi else "false"}"'
            + (f' lang="{html.escape(lang, quote=True)}"' if lang else "")
            + f'><span class="liste-option-texte">{prefixe}'
              f'<span>{html.escape(libelle)}</span></span>'
              f'<span class="liste-coche" aria-hidden="true">✓</span>'
              '</button>')
    aria = (f' aria-labelledby="{html.escape(etiquette_id, quote=True)}"'
            if etiquette_id else "")
    return (
        f'<div class="liste-deroulante" data-liste-deroulante>'
        f'<input type="hidden" id="{html.escape(identifiant, quote=True)}" '
        f'value="{html.escape(valeur, quote=True)}"'
        + (' data-brouillon="1"' if brouillon else "") + '>'
        f'<button type="button" class="liste-bouton" '
        f'id="{html.escape(identifiant, quote=True)}-bouton" '
        f'aria-haspopup="listbox" aria-expanded="false" '
        f'aria-controls="{html.escape(identifiant, quote=True)}-options"'
        f'{aria}>'
        f'<span class="liste-valeur">{prefixe_actuel}'
        f'<span>{html.escape(libelle_actuel)}</span></span>'
        '<span class="liste-fleche" aria-hidden="true">▾</span></button>'
        f'<div class="liste-options" '
        f'id="{html.escape(identifiant, quote=True)}-options" hidden>'
        f'<div class="liste-options-contenu" role="listbox"{aria}>'
        + "".join(boutons) + '</div></div></div>')


def _selecteur_langue(langue="fr", chemin="/"):
    """Sélecteur de langue maison, appliqué immédiatement au choix.

    Aucun bouton de validation : /static/langue.js navigue dès la
    sélection (?lang=), choix mémorisé en localStorage + cookie.
    """
    options = [(code, infos[0], code, _drapeau_langue(code))
               for code, infos in _langues_web().items()]
    return (
        '<div class="langue">'
        f'<span class="langue-etiquette" id="selecteur-langue-etiquette">'
        f'{_t_html("web.commun.langue", langue)}</span>'
        + _liste_deroulante("selecteur-langue", options, langue,
                            "selecteur-langue-etiquette")
        + '</div>')


def _langue_requete(request, automatique=False):
    """Langue de la page.

    automatique (public/statut/légal) : ?lang= prioritaire, sinon
    Accept-Language du navigateur, sinon français ; le cookie de
    préférence de l'admin est ignoré. Sinon (admin) : ?lang=, cookie,
    Accept-Language, français.
    """
    code = _code_langue_valide(request.query.get("lang"))
    if code:
        return code
    if not automatique:
        code = _code_langue_valide(request.cookies.get(_COOKIE_LANGUE))
        if code:
            return code
    candidates = []
    for morceau in request.headers.get("Accept-Language", "").split(","):
        etiquette, _, parametres = morceau.strip().partition(";")
        qualite = 1.0
        for parametre in parametres.split(";"):
            parametre = parametre.strip()
            if parametre.startswith("q="):
                try:
                    qualite = float(parametre[2:])
                except ValueError:
                    qualite = 0.0
        code = _code_langue_valide(etiquette)
        if code and qualite > 0:
            candidates.append((-qualite, len(candidates), code))
    if candidates:
        return sorted(candidates)[0][2]
    return "fr"


def _reponse_html(request, texte, memoriser=True):
    """Réponse page HTML + cookie de préférence si ?lang= explicite.

    memoriser=False (public/statut/légal) : aucun cookie déposé, la
    langue vient du paramètre ou du navigateur à chaque visite.
    """
    reponse = web.Response(
        text=texte, content_type="text/html", charset="utf-8",
        headers={"Cache-Control": "no-cache",
                 "Vary": "Accept-Language, Cookie" if memoriser
                 else "Accept-Language"})
    code = _code_langue_valide(request.query.get("lang")) if memoriser \
        else None
    if code:
        reponse.set_cookie(
            _COOKIE_LANGUE, code, max_age=_DUREE_COOKIE_LANGUE, path="/",
            samesite="Lax", secure=_contexte_https(request))
    return reponse


_ID_RE = re.compile(r"^[0-9]{5,20}$")
_NOM_ITEM_RE = re.compile(r"^[^\s]{1,100}$")
_AVATAR_RE = re.compile(r"^[A-Za-z0-9_]+$")

# Accès base du dashboard : verrou par serveur partagé avec les
# commandes Discord (database.verrou_pour_chemin), voir _avec_base.

_runner_actuel = None  # garde d'idempotence pour demarrer_dashboard


# ---------------------------------------------------------------------------
# Activation / environnement
# ---------------------------------------------------------------------------

def _lire_env(env=None):
    source = os.environ if env is None else env
    return {nom: (source.get(nom) or "").strip() for nom in
            VARIABLES_REQUISES + ("DASHBOARD_PORT", "PUBLIC_BASE_URL",
                                  "DASHBOARD_SESSIONS_PATH",
                                  "BOUKIBOT_DATA_DIR",
                                  "BOUKIBOT_GITHUB_STATS")}


def dashboard_active(env=None):
    """True si les 4 variables requises sont définies (et l'URL plausible).

    Testable sans réseau : passer un dict ``env`` factice.
    """
    valeurs = _lire_env(env)
    if any(not valeurs[nom] for nom in VARIABLES_REQUISES):
        return False
    base = valeurs["DASHBOARD_BASE_URL"]
    return base.startswith("https://") or base.startswith("http://")


def _base_url(env):
    return env["DASHBOARD_BASE_URL"].rstrip("/")


def _public_base_url(env):
    """URL publique configurée, ou boukibot.example.com par défaut."""
    valeur = (env.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if valeur.startswith("https://") or valeur.startswith("http://"):
        return valeur
    return _PUBLIC_BASE_URL_DEFAUT


def _url_accueil_public(env=None, langue="fr", langue_explicite=False):
    """Accueil du site public, en absolu.

    Le logo mène toujours là, jamais à « / » de l'hôte courant :
    sur l'admin, « / » sans session redirige vers /login (Discord).
    """
    return (_public_base_url(env or {}) + "/"
            + _suffixe_langue(langue, langue_explicite))


def _admin_base_url(env):
    """URL du dashboard ; DASHBOARD_BASE_URL doit pointer sur admin-boukibot.*."""
    valeur = (env.get("DASHBOARD_BASE_URL") or "").strip().rstrip("/")
    if valeur.startswith("https://") or valeur.startswith("http://"):
        return valeur
    return _ADMIN_BASE_URL_DEFAUT


def _cookie_secure(env):
    """Cookie de session ``Secure`` si le dashboard est servi en https.

    La source de vérité est DASHBOARD_BASE_URL (derrière le reverse proxy,
    le schéma vu par aiohttp peut rester http alors que le navigateur est
    en https). En http local, Secure est omis pour garder le dev
    fonctionnel ; httponly et SameSite=Lax sont toujours posés.
    """
    return _admin_base_url(env).startswith("https://")


def _poser_cookie_session(reponse, session_id, env):
    reponse.set_cookie(
        _COOKIE_SESSION, signer_session(session_id, env["SESSION_SECRET"]),
        max_age=_DUREE_SESSION, path="/", httponly=True, samesite="Lax",
        secure=_cookie_secure(env))


def _normaliser_hote(hote):
    """Nom d'hôte comparable : minuscules, sans port ni crochets IPv6."""
    valeur = (hote or "").strip().lower()
    if valeur.startswith("["):
        fin = valeur.find("]")
        return valeur[1:fin] if fin > 0 else valeur.strip("[]")
    return valeur.split(":", 1)[0].rstrip(".")


def _hote_url(url):
    return _normaliser_hote(urlparse(url).hostname or "")


def type_hote(hote, env):
    """Classe un hôte en ``public``, ``admin`` ou ``local``.

    Les hôtes exacts dérivent de PUBLIC_BASE_URL (défaut
    boukibot.example.com) et DASHBOARD_BASE_URL (attendu :
    admin-boukibot.example.com). Tout autre hôte est traité comme local/dev.
    Si les deux URL désignent le même hôte, l'admin gagne pour ne pas
    casser une ancienne configuration dashboard seule.
    """
    normalise = _normaliser_hote(hote)
    if normalise and normalise == _hote_url(_admin_base_url(env)):
        return "admin"
    if normalise and normalise == _hote_url(_public_base_url(env)):
        return "public"
    return "local"


def lien_invitation(env, guild_id=None):
    """Lien OAuth d'ajout du bot, serveur présélectionné si connu."""
    client_id = (env.get("DISCORD_CLIENT_ID") or "").strip()
    if not client_id.isdigit():
        client_id = _CLIENT_ID_DEFAUT
    parametres = {
        "client_id": client_id,
        "permissions": _PERMISSIONS_INVITATION,
        "integration_type": "0",
        "scope": "bot applications.commands",
    }
    if _id_valide(guild_id):
        parametres["guild_id"] = str(guild_id)
        parametres["disable_guild_select"] = "true"
    return f"{_DISCORD_OAUTH}?{urlencode(parametres)}"


def _url_admin(request):
    """Lien du bouton « Connexion » / « Panel de gestion » public.

    Direct vers /login, qui redirige aussitôt vers Discord : pas de
    page de connexion intermédiaire. Si une session valide existe
    déjà, /login renvoie directement au panel (voir login()).
    """
    env = request.app["env"]
    if type_hote(request.host, env) == "local":
        return "/login"
    return _admin_base_url(env) + "/login"


# ---------------------------------------------------------------------------
# Fonctions pures : signature de session, autorisation, CSRF, validation
# ---------------------------------------------------------------------------

def signer_session(session_id, secret):
    """Valeur de cookie : ``<session_id>.<signature HMAC-SHA256 hex>``."""
    signature = hmac.new(secret.encode("utf-8"),
                         session_id.encode("utf-8"),
                         hashlib.sha256).hexdigest()
    return f"{session_id}.{signature}"


def verifier_session(valeur_cookie, secret):
    """Retourne le session_id si la signature est valide, sinon None."""
    if not valeur_cookie or not secret or "." not in valeur_cookie:
        return None
    session_id, _, signature = valeur_cookie.rpartition(".")
    if not session_id or not signature:
        return None
    attendue = hmac.new(secret.encode("utf-8"),
                        session_id.encode("utf-8"),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, attendue):
        return None
    return session_id


def peut_gerer(permissions_oauth, noms_roles, role_gerant):
    """L'utilisateur peut-il gérer ce serveur ?

    ``permissions_oauth`` : bitfield Discord (int ou str, tel que renvoyé par
    /users/@me/guilds). Administrateur (0x8) ou « Gérer le serveur » (0x20)
    suffit. Sinon, porter le rôle gérant configuré (nom exact) suffit aussi.
    """
    try:
        permissions = int(permissions_oauth)
    except (TypeError, ValueError):
        permissions = 0
    if permissions & _PERM_ADMINISTRATEUR or permissions & _PERM_GERER_SERVEUR:
        return True
    if role_gerant and noms_roles:
        return role_gerant in noms_roles
    return False


def verifier_csrf(session, en_tete):
    """True si l'en-tête X-CSRF-Token correspond au jeton de la session."""
    if not session or not en_tete:
        return False
    attendu = session.get("csrf") or ""
    return bool(attendu) and hmac.compare_digest(str(en_tete), attendu)


def _est_entier(valeur):
    return isinstance(valeur, int) and not isinstance(valeur, bool)


# Libellés grand public des champs : les erreurs affichées ne montrent
# jamais le nom technique (role_gerant, cash_delta…), seulement les mots
# de l'écran que la personne est en train de remplir.
_LIBELLES_CHAMPS = {
    "mode": "Le mode du serveur",
    "langue": "La langue du serveur",
    "nom_serveur": "Le nom du serveur",
    "nom_monnaie": "Le nom de la monnaie",
    "nom_monnaie_pluriel": "Le pluriel de la monnaie",
    "monnaie": "L'emoji de la monnaie",
    "role_gerant": "Le rôle gérant",
    "role_mafieux": "Le rôle mafieux",
    "role_banque": "Le rôle banque",
    "role_ping_annonces": "Le rôle pingé aux annonces",
    "salon_annonces": "Le salon d'annonces",
    "salon_logs": "Le salon de logs",
    "salon_posts": "Le salon des posts",
    "emoji_worked": "L'emoji de succès",
    "emoji_error": "L'emoji d'erreur",
    "modules": "Les modules",
    "cash_delta": "L'ajustement en cash",
    "bank_delta": "L'ajustement en banque",
    "name": "Le nom de l'article",
    "display_name": "Le nom affiché de l'article",
    "price": "Le prix de l'article",
    "description": "La description de l'article",
    "duration": "La durée de l'article (en jours)",
    "stock": "Le stock de l'article",
    "max_amount": "La quantité maximum par membre",
    "maximum_balance": "Le solde maximum",
    "reply_message": "Le message affiché après l'achat",
    "item_img_url": "L'image de l'article",
    "vendeur": "Le vendeur de l'article",
    "required_roles": "Les rôles requis",
    "given_roles": "Les rôles donnés",
    "removed_roles": "Les rôles retirés",
    "excluded_roles": "Les rôles exclus",
    "role_id": "Le rôle du salaire",
    "role_income": "Le montant du salaire",
    "titre": "Le titre de l'annonce",
    "message": "Le texte de l'annonce",
    "variable": "Le réglage",
    "valeur": "La valeur du réglage",
    "textes": "Les textes de statut",
}


def _libelle(champ):
    return _LIBELLES_CHAMPS.get(champ, "Ce champ")


def _role_canonique(nom, noms_roles):
    """Vrai nom du rôle sur le serveur, ou None (voir guild_config)."""
    from guild_config import nom_role_canonique
    return nom_role_canonique(nom, noms_roles)


def _texte(valeur, mini, maxi, champ):
    if not isinstance(valeur, str):
        return None, f"{_libelle(champ)} doit être écrit en texte."
    valeur = valeur.strip()
    if not mini <= len(valeur) <= maxi:
        if mini and not valeur:
            libelle = _libelle(champ)
            for article in ("Le ", "La ", "Les ", "L'"):
                if libelle.startswith(article):
                    libelle = libelle[len(article):]
                    break
            return None, f"Remplis le champ « {libelle} »."
        return None, (f"{_libelle(champ)} doit faire entre {mini} et "
                      f"{maxi} caractères.")
    return valeur, None


def valider_config(payload):
    """Valide un POST /config. Retourne (updates, erreur|None).

    Champs acceptés : mode ("normal" = commandes en message privé
    possibles, "rp" = commandes sur le serveur uniquement), langue
    ("" = automatique ou code i18n),
    nom_monnaie, nom_monnaie_pluriel, monnaie,
    rôles (gérant, mafieux, banque, ping annonces), salons
    (annonces, logs, posts), emoji_worked, emoji_error, modules,
    nom_serveur. Tout champ inconnu ou invalide
    rejette l'ensemble (validation stricte, rien n'est appliqué à moitié).
    ``modules`` peut être partiel : la fusion avec l'existant est faite par
    le handler avant set_config.
    """
    if not isinstance(payload, dict) or not payload:
        return None, "Rien à enregistrer : aucun réglage reçu."
    autorises = {"mode", "langue", "nom_monnaie", "nom_monnaie_pluriel",
                 "monnaie",
                 "role_gerant", "role_mafieux", "role_banque",
                 "role_ping_annonces", "salon_annonces",
                 "salon_logs", "salon_posts", "emoji_worked",
                 "emoji_error", "modules", "nom_serveur"}
    inconnus = set(payload) - autorises
    if inconnus:
        return None, ("Certains réglages envoyés ne sont pas "
                      "reconnus, recharge la page puis réessaie.")
    updates = {}
    if "mode" in payload:
        if payload["mode"] in _MODES:
            updates["mode"] = payload["mode"]
        else:
            return None, ("Choisis le mode du serveur : normal "
                          "(commandes en message privé possibles) ou "
                          "RP (commandes sur le serveur uniquement).")
    if "langue" in payload:
        # "" = automatique (locale Discord de chacun) ; sinon un code
        # de i18n.LANGUES imposé au serveur (voir guild_config).
        if payload["langue"] == "":
            updates["langue"] = ""
        elif isinstance(payload["langue"], str) and \
                _code_langue_valide(payload["langue"]) == payload["langue"]:
            updates["langue"] = payload["langue"]
        else:
            return None, ("Cette langue n'est pas proposée, "
                          "choisis-en une dans la liste ou laisse en "
                          "automatique.")
    # Monnaie : même validation que /admin monnaie et /config serveur
    # (nom 1-30, pluriel optionnel, emoji unicode ou <:nom:id>).
    if any(k in payload for k in
           ("nom_monnaie", "nom_monnaie_pluriel", "monnaie")):
        from guild_config import valider_monnaie
        # Non rempli = défaut du serveur (Pièce 🪙, ou historique) :
        # les champs vides sont simplement omis.
        def _rempli(cle):
            valeur = payload.get(cle)
            return valeur if isinstance(valeur, str) and valeur.strip() \
                else None
        monnaie_updates, erreur = valider_monnaie(
            nom=_rempli("nom_monnaie"),
            emoji=_rempli("monnaie"),
            pluriel=payload.get("nom_monnaie_pluriel"))
        if erreur and monnaie_updates is None and any(
                payload.get(k) not in (None, "")
                for k in ("nom_monnaie", "monnaie")):
            return None, erreur
        if monnaie_updates:
            updates.update(monnaie_updates)
    for champ in ("emoji_worked", "emoji_error"):
        if champ in payload:
            if isinstance(payload[champ], str) and \
                    not payload[champ].strip():
                updates[champ] = ""  # vide par défaut, à compléter
                continue
            from guild_config import valider_emoji_monnaie
            valeur, erreur = valider_emoji_monnaie(
                payload[champ],
                "de succès" if champ == "emoji_worked" else "d'erreur")
            if erreur:
                return None, erreur
            updates[champ] = valeur
    for champ in ("salon_annonces", "salon_logs", "salon_posts",
                  "role_ping_annonces"):
        if champ in payload:
            # Champ vidé dans le dashboard : la suppression est un
            # réglage à part entière, elle doit être persistée
            # (avant, le champ vide était omis et l'ancien choix
            # revenait après l'enregistrement).
            if payload[champ] in ("", None):
                updates[champ] = ""
                continue
            valeur = _id_valide(payload[champ])
            if valeur is None:
                return None, (f"{_libelle(champ)} choisi n'est pas "
                              "reconnu, choisis-le dans la liste.")
            updates[champ] = int(valeur)
    for champ, mini, maxi in (("role_gerant", 0, 100),
                              ("role_mafieux", 0, 100),
                              ("role_banque", 0, 100),
                              ("nom_serveur", 0, 100)):
        if champ in payload:
            valeur, erreur = _texte(payload[champ], mini, maxi, champ)
            if erreur:
                return None, erreur
            updates[champ] = valeur
    if "modules" in payload:
        modules = payload["modules"]
        if not isinstance(modules, dict) or not modules:
            return None, "Choisis au moins un module à régler."
        inconnus = set(modules) - set(_MODULES_CONFIG)
        if inconnus:
            return None, ("Un des modules envoyés n'est pas "
                          "reconnu, recharge la page puis réessaie.")
        for nom, actif in modules.items():
            if not isinstance(actif, bool):
                return None, ("Chaque module est soit activé, soit "
                              "désactivé.")
        updates["modules"] = dict(modules)
    return updates, None


def _id_valide(valeur):
    """ID Discord (guild/user/role/channel) : 5 à 20 chiffres, en str."""
    if _est_entier(valeur):
        valeur = str(valeur)
    if isinstance(valeur, str) and _ID_RE.match(valeur.strip()):
        return valeur.strip()
    return None


def _entier_borne(valeur, champ, mini, maxi):
    if not _est_entier(valeur) or not mini <= valeur <= maxi:
        return None, (f"{_libelle(champ)} doit être un nombre "
                      f"entier entre {mini} et {maxi}.")
    return valeur, None


# ---------------------------------------------------------------------------
# Erreurs API et réponses
# ---------------------------------------------------------------------------

class ErreurApi(Exception):
    def __init__(self, statut, message):
        super().__init__(message)
        self.statut = statut
        self.message = message


def _json(donnees, statut=200):
    return web.json_response(donnees, status=statut)


_EN_TETES_SECURITE = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' https://cdn.discordapp.com; connect-src 'self'; "
        "base-uri 'none'; form-action 'self' https://discord.com; "
        "frame-ancestors 'none'; object-src 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": (
        "accelerometer=(), browsing-topics=(), camera=(), geolocation=(), "
        "gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()"),
    "Cache-Control": "no-store",
}

# HSTS : uniquement quand le navigateur est en https (jamais en http local,
# où l'en-tête serait ignoré au mieux et bloquant au pire). Pas de
# « preload » : l'inscription à la liste des navigateurs est quasi
# irréversible et n'a pas été demandée.
_EN_TETE_HSTS = "max-age=31536000; includeSubDomains"


def _contexte_https(request):
    """Le navigateur parle-t-il en https ? D'après l'URL configurée de
    l'hôte visé (le reverse proxy peut présenter du http à aiohttp), ou
    le schéma direct de la requête en local/TLS direct."""
    if request.scheme == "https":
        return True
    env = request.app["env"]
    hote = type_hote(request.host, env)
    if hote == "admin":
        return _admin_base_url(env).startswith("https://")
    if hote == "public":
        return _public_base_url(env).startswith("https://")
    return False


def _en_tetes_securite(request):
    entetes = dict(_EN_TETES_SECURITE)
    if type_hote(request.host, request.app["env"]) == "public":
        # Le site public vérifie la session auprès de l'hôte admin
        # (cookie propre à cet hôte) pour afficher « Panel de
        # gestion » au lieu de « Connexion » si déjà connecté.
        admin = urlparse(_admin_base_url(request.app["env"]))
        if admin.scheme in ("http", "https") and admin.netloc:
            entetes["Content-Security-Policy"] = entetes[
                "Content-Security-Policy"].replace(
                    "connect-src 'self';",
                    f"connect-src 'self' {admin.scheme}://{admin.netloc};")
    if _contexte_https(request):
        entetes["Strict-Transport-Security"] = _EN_TETE_HSTS
    return entetes


_CHEMINS_ADMIN = {
    "/login", "/auth/callback", "/logout",
    "/static/app.css", "/static/app.js",
}


def _verifier_routage_hote(request):
    """Applique la séparation public/admin avant tout handler.

    Sur l'hôte public, l'API et les routes d'authentification du
    dashboard répondent 404 ; seuls /login et /admin redirigent vers
    la connexion. Sur l'hôte admin, la page publique et son CSS
    ne sont pas servis. En local, / est public et /admin ouvre le
    dashboard (les appels /api et /login restent sur le même hôte).
    """
    env = request.app["env"]
    hote = type_hote(request.host, env)
    chemin = request.path
    if hote == "public":
        if chemin.startswith("/api/"):
            raise ErreurApi(404, "Cette page n'existe pas.")
        if chemin == "/login" and request.method == "GET":
            raise web.HTTPFound(_avec_langue(
                _admin_base_url(env) + "/login",
                _langue_requete(request, automatique=True),
                toujours=bool(_code_langue_valide(
                    request.query.get("lang")))))
        if chemin == "/admin" or chemin.startswith("/admin/"):
            # /admin tout court : connexion directe, sans rebond
            # par la racine admin (déjà connecté, /login
            # mène au panel).
            suffixe = chemin[len("/admin"):] or "/login"
            raise web.HTTPFound(_avec_langue(
                _admin_base_url(env) + suffixe,
                _langue_requete(request, automatique=True),
                toujours=bool(_code_langue_valide(
                    request.query.get("lang")))))
        if chemin.startswith("/serveurs/"):
            raise web.HTTPFound(_avec_langue(
                _admin_base_url(env) + chemin,
                _langue_requete(request, automatique=True),
                toujours=bool(_code_langue_valide(
                    request.query.get("lang")))))
        if chemin in _CHEMINS_ADMIN:
            raise web.HTTPNotFound()
    elif hote == "admin":
        if chemin == "/statut":
            raise web.HTTPFound(_avec_langue(
                _public_base_url(env) + "/statut",
                _langue_requete(request, automatique=True),
                toujours=bool(_code_langue_valide(
                    request.query.get("lang")))))
        if chemin == "/admin" or chemin.startswith("/admin/"):
            suffixe = chemin[len("/admin"):] or "/"
            raise web.HTTPFound(
                suffixe + _suffixe_langue(_langue_requete(request)))
        if chemin in ("/static/public.css", "/static/public.js",
                      "/commandes.json"):
            raise web.HTTPNotFound()


def _reponse_erreur(request, status):
    """Réponse page d'erreur stylée (non-API), CSP inline dédiée."""
    langue = _langue_requete(request)
    return web.Response(
        text=_page_erreur_html(
            status, langue,
            url_accueil=_url_accueil_public(request.app["env"], langue)),
        content_type="text/html", charset="utf-8", status=status,
        headers={"Content-Security-Policy": _CSP_ERREUR})


@web.middleware
async def _middleware(request, handler):
    try:
        _verifier_routage_hote(request)
        reponse = await handler(request)
    except ErreurApi as erreur:
        reponse = _json({"error": erreur.message}, erreur.statut)
    except web.HTTPException as erreur:
        if 300 <= erreur.status < 400:
            # Redirection OAuth / login : en-têtes de sécurité, puis relance
            # (retourner l'exception perdrait l'en-tête Location).
            _renouveler_session(request, erreur)
            for nom, valeur in _en_tetes_securite(request).items():
                erreur.headers.setdefault(nom, valeur)
            raise
        if request.path.startswith("/api/"):
            reponse = _json({"error": erreur.reason or "Erreur."},
                            erreur.status)
        else:
            reponse = _reponse_erreur(request, erreur.status)
    except Exception:
        logger.exception("Dashboard : erreur interne sur %s %s",
                         request.method, request.path)
        if request.path.startswith("/api/"):
            reponse = _json({"error": "Erreur interne du dashboard."}, 500)
        else:
            reponse = _reponse_erreur(request, 500)
    _renouveler_session(request, reponse)
    for nom, valeur in _en_tetes_securite(request).items():
        reponse.headers.setdefault(nom, valeur)
    return reponse


# ---------------------------------------------------------------------------
# Accès paresseux au reste du bot (évite tout effet de bord à l'import :
# database/ et config.py ne sont chargés que lorsqu'une requête en a besoin,
# ce qui rend aussi les tests unitaires légers et sans secret).
# ---------------------------------------------------------------------------

def _get_config(guild_id):
    from guild_config import get_config
    return get_config(guild_id)


def _set_config(guild_id, updates):
    from guild_config import set_config
    return set_config(guild_id, **updates)


def _nom_bot_et_icone():
    try:
        from config import nom_bot
        from presentation import icone_bot
        return str(nom_bot), icone_bot() or ""
    except Exception:
        return "BoukiBot", ""


async def _avec_base(request, guild_id, fonction):
    """Exécute fonction(content) -> (résultat, doit_écrire) sous verrou.

    set_current_guild est posé dans la même tâche que _load_json /
    overwrite_json, sans await entre les deux : le fichier visé est bien
    celui du serveur demandé, isolé des autres serveurs.
    """
    import database
    db_handler = request.app["db_handler"]
    if db_handler is None:
        raise ErreurApi(503, "Les données du serveur sont temporairement "
                             "indisponibles, réessaie dans un instant.")
    # Même verrou par serveur que les commandes Discord : un
    # ajustement dashboard ne peut plus écraser une commande en cours.
    database.set_current_guild(guild_id)
    async with db_handler.verrou_base():
        try:
            database.set_current_guild(guild_id)
            database.set_current_currency(_get_config(guild_id))
            content = db_handler._load_json()
        except ErreurApi:
            raise
        except Exception:
            logger.exception("Dashboard : base illisible serveur %s",
                             guild_id)
            raise ErreurApi(503, "Les données du serveur sont temporairement "
                                 "indisponibles, réessaie dans un "
                                 "instant.")
        if not isinstance(content, dict):
            raise ErreurApi(503, "Les données du serveur sont temporairement "
                                 "indisponibles, réessaie dans un "
                                 "instant.")
        for cle, defaut in (("userdata", []), ("variables", []),
                            ("items", []), ("income_roles", []),
                            ("symbols", [])):
            if not isinstance(content.get(cle), list):
                content[cle] = defaut
        try:
            resultat, doit_ecrire = fonction(content)
            if doit_ecrire:
                db_handler.overwrite_json(content)
        except ErreurApi:
            raise
        except Exception:
            logger.exception("Dashboard : opération base échouée "
                             "serveur %s", guild_id)
            raise ErreurApi(503, "Données du serveur temporairement "
                                 "indisponibles, réessaie dans un "
                                 "instant.")
        return resultat


# ---------------------------------------------------------------------------
# Sessions et autorisation
# ---------------------------------------------------------------------------

_CHEMIN_SESSIONS_DEFAUT = _chemin_donnees("dashboard_sessions.json")


def _chemin_sessions(env, sessions_path=None):
    """Fichier des sessions : explicite > DASHBOARD_SESSIONS_PATH >
    BOUKIBOT_DATA_DIR (volume de données, survit aux redéploiements
    même si le point de montage change) > database/ historique."""
    if sessions_path:
        return sessions_path
    if env.get("DASHBOARD_SESSIONS_PATH"):
        return env["DASHBOARD_SESSIONS_PATH"]
    dossier = (env.get("BOUKIBOT_DATA_DIR") or "").strip()
    if dossier:
        return os.path.join(dossier, "dashboard_sessions.json")
    return _CHEMIN_SESSIONS_DEFAUT


def _empreinte_session(session_id):
    """Clé de stockage : SHA-256 de l'identifiant, jamais l'identifiant."""
    return hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()


def _session_valide(session):
    return (isinstance(session, dict)
            and isinstance(session.get("user"), dict)
            and _id_valide(session["user"].get("id")) is not None
            and isinstance(session.get("guilds"), list)
            and isinstance(session.get("csrf"), str)
            and bool(session.get("csrf"))
            and isinstance(session.get("expires"), (int, float))
            and session["expires"] > time.time()
            and (not isinstance(session.get("auth_time"), (int, float))
                 or session["auth_time"] + _DUREE_SESSION_MAX
                 > time.time()))


def _charger_sessions(chemin):
    """Sessions persistées non expirées, {} si fichier absent/illisible."""
    # Corrompu : quarantaine, jamais écrasé silencieusement.
    data = charger_json(chemin, {})
    if not isinstance(data, dict):
        return {}
    return {cle: sess for cle, sess in data.items()
            if isinstance(cle, str) and _session_valide(sess)}


def _sauver_sessions(app):
    """Écrit les sessions dans le volume (atomique, permissions 600).

    Un échec d'écriture ne casse pas la requête : la session reste en
    mémoire pour ce processus, seul le redéploiement la perdrait.
    """
    chemin = app.get("sessions_path") or _CHEMIN_SESSIONS_DEFAUT
    revoquees = app.get("sessions_revoquees") or set()
    # Fusion avec le fichier actuel : pendant un redéploiement, l'ancien
    # et le nouveau conteneur coexistent brièvement ; sans fusion, la
    # sauvegarde de l'un écrasait les sessions créées par l'autre, d'où
    # des « expirations » en moins de 10 minutes. Les sessions révoquées
    # par ce processus (déconnexion) ne sont jamais ressuscitées.
    sessions = {cle: sess for cle, sess in
                _charger_sessions(chemin).items()
                if cle not in revoquees}
    for cle, sess in app["sessions"].items():
        if _session_valide(sess):
            empreinte = cle if re.fullmatch(r"[0-9a-f]{64}", str(cle)) \
                else _empreinte_session(cle)
            if empreinte in revoquees:
                continue
            existante = sessions.get(empreinte)
            if existante is None or sess["expires"] >= \
                    existante.get("expires", 0):
                sessions[empreinte] = sess
    try:
        dossier = os.path.dirname(chemin) or "."
        os.makedirs(dossier, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=dossier, prefix=".sessions-",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(sessions, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, chemin)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        logger.warning("Dashboard : sessions non persistées (écriture "
                       "impossible dans le volume).")


def _purger_expires(app):
    maintenant = time.time()
    expirees = [s for s, sess in app["sessions"].items()
                if not isinstance(sess, dict)
                or sess.get("expires", 0) <= maintenant]
    for sid in expirees:
        app["sessions"].pop(sid, None)
    if expirees:
        _sauver_sessions(app)
    for etat in [e for e, exp in app["oauth_states"].items()
                 if exp <= maintenant]:
        app["oauth_states"].pop(etat, None)


def _session(request):
    """Session serveur de la requête, ou None (cookie absent/altéré/expiré)."""
    _purger_expires(request.app)
    valeur = request.cookies.get(_COOKIE_SESSION)
    sid = verifier_session(valeur, request.app["env"]["SESSION_SECRET"])
    if not sid:
        return None
    session = request.app["sessions"].get(_empreinte_session(sid))
    if session is None:  # sessions injectées en mémoire (tests/ancien code)
        session = request.app["sessions"].get(sid)
    if session is None:
        # Redéploiement : la session a pu être créée par l'ancien
        # conteneur après le démarrage de celui-ci. Relire le fichier
        # partagé avant de déclarer la session expirée.
        chemin = request.app.get("sessions_path") or _CHEMIN_SESSIONS_DEFAUT
        revoquees = request.app.get("sessions_revoquees") or set()
        for cle, sess in _charger_sessions(chemin).items():
            if cle not in revoquees:
                request.app["sessions"].setdefault(cle, sess)
        session = request.app["sessions"].get(_empreinte_session(sid))
    return session if _session_valide(session) else None


_CHEMINS_SANS_RENOUVELLEMENT = ("/login", "/auth/callback", "/logout",
                                "/healthz")


def _renouveler_session(request, reponse):
    """Prolonge une session valide de 30 jours à chaque visite.

    Cookie persistant reposé (Max-Age 30 jours) et échéance serveur
    repoussée ; la persistance disque est limitée à un renouvellement
    d'au moins une heure pour ne pas écrire le fichier à chaque appel
    API. Aucun renouvellement sur l'hôte public, les assets statiques,
    ni les routes d'authentification/déconnexion.
    """
    chemin = request.path
    if chemin in _CHEMINS_SANS_RENOUVELLEMENT or \
            chemin.startswith("/static/"):
        return
    env = request.app["env"]
    if type_hote(request.host, env) == "public":
        return
    sid = verifier_session(request.cookies.get(_COOKIE_SESSION),
                           env["SESSION_SECRET"])
    if not sid:
        return
    session = request.app["sessions"].get(_empreinte_session(sid))
    if session is None:
        session = request.app["sessions"].get(sid)
    if not _session_valide(session):
        return
    maintenant = time.time()
    ancienne = session["expires"]
    nouvelle = maintenant + _DUREE_SESSION
    auth_time = session.get("auth_time")
    if isinstance(auth_time, (int, float)):
        nouvelle = min(nouvelle, auth_time + _DUREE_SESSION_MAX)
    if nouvelle > ancienne:
        session["expires"] = nouvelle
        if nouvelle - ancienne >= _SEUIL_PERSISTANCE_SESSION:
            _sauver_sessions(request.app)
    _poser_cookie_session(reponse, sid, env)


def _exiger_session(request):
    session = _session(request)
    if session is None:
        raise ErreurApi(401, "Connecte-toi avec Discord pour continuer.")
    return session


def _exiger_csrf(request, session):
    if not verifier_csrf(session, request.headers.get("X-CSRF-Token")):
        raise ErreurApi(403, "Ta session a expiré, recharge la page "
                         "puis reconnecte-toi.")


async def _corps_json(request):
    try:
        corps = await request.json()
    except Exception:
        raise ErreurApi(400, "La demande envoyée est illisible, réessaie.")
    if not isinstance(corps, dict):
        raise ErreurApi(400, "La demande envoyée est illisible, réessaie.")
    return corps


def _avatar_url(user_id, avatar):
    if avatar and _AVATAR_RE.match(str(avatar)) and _id_valide(user_id):
        return (f"https://cdn.discordapp.com/avatars/{user_id}/"
                f"{avatar}.png?size=128")
    return None


def _icone_url(guild_id, icon):
    if icon and _AVATAR_RE.match(str(icon)) and _id_valide(guild_id):
        return (f"https://cdn.discordapp.com/icons/{guild_id}/"
                f"{icon}.png?size=128")
    return None


def _url_cdn_taille(url, taille):
    """URL CDN Discord à la taille d'affichage (jamais l'original)."""
    if not isinstance(url, str) or \
            not url.startswith("https://cdn.discordapp.com/"):
        return None
    base = url.split("?", 1)[0]
    return f"{base}?size={taille}"


async def _peut_gerer_serveur(request, session, guild_oauth):
    """(autorisé, guild_bot|None, config|None) pour un serveur OAuth.

    Revérifié à chaque appel : présence du bot, permissions OAuth de la
    session, et rôle gérant lu en direct sur le membre (cache du bot, avec
    fetch_member en repli si le membre n'est pas en cache).
    """
    bot = request.app["bot"]
    guild_id = str(guild_oauth.get("id"))
    guild = bot.get_guild(int(guild_id)) if bot is not None else None
    if guild is None:
        return False, None, None
    try:
        config = _get_config(guild_id)
    except Exception:
        logger.exception("Dashboard : config illisible serveur %s",
                         guild_id)
        raise ErreurApi(503, "Les réglages du serveur sont "
                             "temporairement indisponibles, réessaie "
                             "dans un instant.")
    if not isinstance(config, dict):
        config = {}
    # Revérification en direct : l'instantané OAuth de la session peut
    # dater de 30 jours (rôle retiré, membre parti, admin révoqué).
    # Si le membre est résoluble, ses permissions et rôles ACTUELS
    # font foi ; membre introuvable chez Discord = accès refusé.
    # Repli sur l'instantané uniquement si la vérification est
    # impossible (erreur réseau transitoire, pas de fetch).
    membre = None
    verification_impossible = False
    try:
        membre = guild.get_member(int(session["user"]["id"]))
    except Exception:
        membre = None
    if membre is None and hasattr(guild, "fetch_member"):
        try:
            membre = await guild.fetch_member(int(session["user"]["id"]))
        except Exception as erreur:
            if type(erreur).__name__ == "NotFound":
                return False, guild, config  # plus membre du serveur
            verification_impossible = True
    if membre is not None:
        if getattr(guild, "owner_id", None) is not None and \
                str(guild.owner_id) == str(session["user"]["id"]):
            return True, guild, config
        permissions = getattr(membre, "guild_permissions", None)
        valeur = getattr(permissions, "value", None)
        noms_roles = [role.name for role in getattr(membre, "roles", [])]
        autorise = peut_gerer(valeur, noms_roles,
                              config.get("role_gerant"))
        return autorise, guild, config
    if not verification_impossible and hasattr(guild, "fetch_member"):
        # fetch_member existe mais n'a rien rendu sans erreur connue :
        # on ne fait pas confiance à l'instantané seul.
        return False, guild, config
    if guild_oauth.get("owner") is True:
        return True, guild, config
    autorise = peut_gerer(guild_oauth.get("permissions"), [],
                          config.get("role_gerant"))
    return autorise, guild, config


async def _autoriser(request):
    """Contexte d'une requête /api/guilds/{id}/... ou ErreurApi 400/401/403.

    Retourne (session, guild_id str, guild_bot, config). Le CSRF est exigé
    ici pour toute mutation (POST/DELETE), avant même l'autorisation.
    """
    session = _exiger_session(request)
    if request.method in ("POST", "DELETE", "PUT", "PATCH"):
        _exiger_csrf(request, session)
    guild_id = _id_valide(request.match_info.get("guild_id", ""))
    if guild_id is None:
        raise ErreurApi(400, "Choisis un serveur dans la liste.")
    guild_oauth = next(
        (g for g in session["guilds"] if str(g.get("id")) == guild_id), None)
    if guild_oauth is None:
        raise ErreurApi(403, "Accès refusé à ce serveur.")
    autorise, guild, config = await _peut_gerer_serveur(
        request, session, guild_oauth)
    if not autorise:
        raise ErreurApi(
            403, "Accès refusé : administrateur, « Gérer le serveur » ou "
                 "rôle gérant requis, et le bot doit être sur le serveur.")
    return session, guild_id, guild, config


def _est_serveur_historique(guild_id):
    from presence_config import est_serveur_historique
    return est_serveur_historique(guild_id)


def _config_publique(config, guild):
    """Config exposée à l'API : clés sûres, IDs en chaînes, défauts défensifs
    pour mode/modules/nom_serveur (ajoutés côté guild_config)."""
    modules_stockes = config.get("modules")
    if not isinstance(modules_stockes, dict):
        modules_stockes = {}
    modules = {nom: bool(modules_stockes.get(nom, True))
               for nom in _MODULES_CONFIG}
    mode = config.get("mode")
    langue_cfg = config.get("langue")
    publique = {
        # Vrai mode du serveur ; valeur absente/inconnue = normal
        # (défaut des nouveaux serveurs côté guild_config).
        "mode": mode if mode in _MODES else "normal",
        "langue": langue_cfg if langue_cfg in _langues_web() else "",
        "modules": modules,
        "nom_serveur": config.get("nom_serveur") or getattr(guild, "name", ""),
        "est_serveur_historique": _est_serveur_historique(
            getattr(guild, "id", None)),
    }
    for cle in ("role_gerant", "role_mafieux", "role_banque",
                "monnaie", "nom_monnaie",
                "nom_monnaie_pluriel", "emoji_worked", "emoji_error"):
        publique[cle] = config.get(cle)
    # Ancien réglage écrit avec un double espace ou un séparateur
    # voisin : on affiche le vrai nom du rôle du serveur, la chip
    # n'apparaît plus en rouge « introuvable » et le prochain
    # enregistrement stocke le nom exact, sans rien perdre.
    if guild is not None:
        noms_roles = [str(getattr(r, "name", "") or "")
                      for r in getattr(guild, "roles", []) or []]
        for cle in ("role_gerant", "role_mafieux", "role_banque"):
            canonique = _role_canonique(publique.get(cle), noms_roles)
            if canonique:
                publique[cle] = canonique
    for cle in ("salon_annonces", "salon_logs", "salon_posts",
                "role_ping_annonces"):
        valeur = config.get(cle)
        # Normalise mentions (<#id>, <@&id>) et entiers en ID chaîne.
        texte = str(valeur).strip() if valeur is not None else ""
        for prefixe in ("<#", "<@&", "<@"):
            if texte.startswith(prefixe) and texte.endswith(">"):
                texte = texte[len(prefixe):-1]
        publique[cle] = texte or None
        # Nom résolu côté serveur : l'interface affiche le nom même si
        # la liste structure n'est pas encore chargée.
        objet = None
        if texte.isdigit() and guild is not None:
            if cle == "role_ping_annonces":
                getter = getattr(guild, "get_role", None)
            else:
                getter = (getattr(guild, "get_channel_or_thread", None)
                          or getattr(guild, "get_channel", None))
            if getter is not None:
                try:
                    objet = getter(int(texte))
                except Exception:
                    objet = None
        publique[cle + "_nom"] = (
            str(getattr(objet, "name", "") or "") or None)
    return publique


def _solde(valeur):
    try:
        return int(float(valeur))
    except (TypeError, ValueError, OverflowError):
        return 0


def reparer_mojibake(texte):
    """Répare un double encodage UTF-8 lu en cp1252 (noÃ«l -> noël).

    Par séquences : seul un motif de mojibake convertible en strict
    est remplacé, le reste (texte déjà propre, emojis) est inchangé.
    """
    if not isinstance(texte, str):
        return texte
    motif = re.compile(r"[ÂÃâð][\u0080-\u00bf€‚ƒ„…†‡ˆ‰Š‹ŒŽ''\"\"•–—˜™š›œžŸ]+")

    def _reparer(trouve):
        try:
            return trouve.group(0).encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return trouve.group(0)

    for _ in range(2):
        repare = motif.sub(_reparer, texte)
        if repare == texte:
            break
        texte = repare
    return texte


def _items_valides(content):
    # La base par défaut contient un placeholder {} : on l'ignore en lecture
    # et il est retiré à la première écriture (voir handlers items/salaires).
    # Textes réparés (mojibake) sur copies : l'affichage est propre même
    # avant la réécriture du fichier par api_items.
    items = []
    for item in content["items"]:
        if isinstance(item, dict) and item.get("name"):
            copie = dict(item)
            for cle in ("display_name", "description", "reply_message"):
                if isinstance(copie.get(cle), str):
                    copie[cle] = reparer_mojibake(copie[cle])
            items.append(copie)
    return items


def _income_roles_valides(content):
    return [role for role in content["income_roles"]
            if isinstance(role, dict) and role.get("role_id") is not None]


# ---------------------------------------------------------------------------
# API : identité, serveurs, configuration, économie
# ---------------------------------------------------------------------------

def _pseudo_discord_global(membre):
    """Pseudo Discord global (global_name/username), jamais le nick serveur."""
    if membre is None:
        return None
    for attribut in ("global_name", "name"):
        valeur = getattr(membre, attribut, None)
        if isinstance(valeur, str) and valeur.strip():
            return valeur
    if getattr(membre, "nick", None) is None:
        valeur = getattr(membre, "display_name", None)
        if isinstance(valeur, str) and valeur.strip():
            return valeur
    return None


async def api_session(request):
    """État de connexion minimal, pour le site public.

    Répond ``{"connecte": bool}`` sans aucune donnée utilisateur. Le
    cookie de session est propre à l'hôte admin : le site public
    interroge donc cet endpoint en cross-origin (même site,
    SameSite=Lax laisse passer le cookie), CORS restreint à la seule
    origine publique configurée.
    """
    return _entetes_cors_public(
        request, _json({"connecte": _session(request) is not None}))


async def api_me(request):
    session = _exiger_session(request)
    user = session["user"]
    # Pseudo/avatar récupérés à la volée via le bot, jamais stockés.
    username = global_name = avatar_url = None
    bot = request.app.get("bot")
    for guild in getattr(bot, "guilds", []) or []:
        membre = guild.get_member(int(user["id"]))
        if membre is not None:
            username = getattr(membre, "name", None)
            global_name = _pseudo_discord_global(membre)
            avatar = getattr(getattr(membre, "display_avatar", None) or getattr(membre, "avatar", None), "url", None)
            avatar_url = _url_cdn_taille(avatar, 128)
            break
    return _json({
        "user": {
            "id": str(user["id"]),
            "username": username,
            "global_name": global_name,
            "avatar_url": avatar_url,
        },
        "csrf_token": session["csrf"],
    })


# ---------------------------------------------------------------------------
# API : « Mes données » (droits RGPD sur ses propres données, par serveur)
# ---------------------------------------------------------------------------

def _fonctions_rgpd():
    """(exporter_donnees, supprimer_donnees) depuis rgpd.py.

    Import défensif : le module est développé en parallèle du dashboard ;
    s'il est absent ou incomplet, l'API répond 503 proprement plutôt que
    de planter. Signatures attendues :
    exporter_donnees(guild_id, user_id, base_dir=None),
    supprimer_donnees(guild_id, user_id, base_dir=None).
    """
    try:
        module = importlib.import_module("rgpd")
        exporter = module.exporter_donnees
        supprimer = module.supprimer_donnees
    except Exception:
        raise ErreurApi(
            503, "Export/suppression de données temporairement "
                 "indisponible, réessaie plus tard ou contacte "
                 "l'administrateur du bot via Discord.")
    return exporter, supprimer


def _autoriser_mes_donnees(request, mutation=False):
    """(session, guild_id) pour /api/guilds/{id}/me/...

    Session requise et bot présent sur le serveur, mais PAS besoin d'être
    gérant : chacun n'accède qu'à ses propres données, identifiées par
    l'ID Discord de la session (jamais par un ID fourni par le client).
    L'appartenance actuelle au serveur n'est pas exigée : quelqu'un qui
    l'a quitté doit pouvoir exporter/supprimer ce qui reste de ses
    données tant que le bot y est présent. CSRF exigé sur la suppression.
    """
    session = _exiger_session(request)
    if mutation:
        _exiger_csrf(request, session)
    guild_id = _id_valide(request.match_info.get("guild_id", ""))
    if guild_id is None:
        raise ErreurApi(400, "Choisis un serveur dans la liste.")
    bot = request.app["bot"]
    guild = bot.get_guild(int(guild_id)) if bot is not None else None
    if guild is None:
        raise ErreurApi(
            404, "Le bot n'est pas présent sur ce serveur : ses données "
                 "ne sont plus accessibles depuis le dashboard. Contacte "
                 "l'administrateur du bot via Discord si besoin.")
    return session, guild_id


def _cle_tri_nom(nom):
    """Clé alphabétique : accents et casse ignorés, symboles de tête
    (emoji, drapeau, séparateurs) sautés pour trier sur le vrai nom."""
    texte = unicodedata.normalize("NFKD", str(nom or ""))
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    texte = texte.casefold()
    debut = 0
    while debut < len(texte) and not texte[debut].isalnum():
        debut += 1
    return texte[debut:].strip()


def _cle_tri_serveur(serveur):
    """Rail et sélection : bot présent d'abord A→Z, absent ensuite
    A→Z ; homonymes départagés par le nom exact puis l'ID."""
    nom = serveur.get("nom_serveur") or serveur.get("name") or ""
    return (0 if serveur.get("bot_present") else 1,
            _cle_tri_nom(nom), str(nom).casefold(),
            str(serveur.get("id") or ""))


async def api_me_guilds(request):
    """Serveurs de la session où le bot est présent (pour « Mes données »).

    Contrairement à /api/guilds (gérants uniquement), tout membre connecté
    y voit les serveurs où il peut exporter/supprimer ses données.
    """
    session = _exiger_session(request)
    bot = request.app["bot"]
    resultat = []
    for guild_oauth in session["guilds"]:
        guild_id = _id_valide(guild_oauth.get("id"))
        if guild_id is None or bot is None \
                or bot.get_guild(int(guild_id)) is None:
            continue
        resultat.append({
            "id": guild_id,
            "name": guild_oauth.get("name") or "",
            "icon_url": _icone_url(guild_id, guild_oauth.get("icon")),
        })
    resultat.sort(key=lambda g: (_cle_tri_nom(g["name"]),
                                 str(g["name"] or "").casefold(),
                                 str(g["id"])))
    return _json({"guilds": resultat})


async def api_export_mes_donnees(request):
    """Téléchargement JSON des données du membre connecté, ce serveur."""
    session, guild_id = _autoriser_mes_donnees(request)
    exporter, _supprimer = _fonctions_rgpd()
    try:
        donnees = exporter(guild_id, str(session["user"]["id"]))
    except ErreurApi:
        raise
    except Exception:
        logger.exception("Dashboard : échec export données serveur %s",
                         guild_id)
        raise ErreurApi(500, "L'export de tes données a échoué.")
    if isinstance(donnees, (bytes, bytearray)):
        corps = bytes(donnees)
    elif isinstance(donnees, str):
        corps = donnees.encode("utf-8")
    else:
        corps = json.dumps(donnees, ensure_ascii=False, indent=2,
                           default=str).encode("utf-8")
    return web.Response(
        body=corps, content_type="application/json", charset="utf-8",
        headers={"Content-Disposition":
                 f'attachment; filename="boukibot-donnees-{guild_id}.json"'})


async def api_supprimer_mes_donnees(request):
    """Suppression des données du membre connecté, ce serveur.

    Confirmation explicite exigée dans le corps JSON :
    {"confirmation": "SUPPRIMER"} — en plus du jeton CSRF. Tout autre
    champ du corps (ex. un user_id) est ignoré : seule la session compte.
    """
    session, guild_id = _autoriser_mes_donnees(request, mutation=True)
    corps = await _corps_json(request)
    if corps.get("confirmation") != "SUPPRIMER":
        raise ErreurApi(
            400, "Écris SUPPRIMER pour confirmer la suppression "
                 "définitive de tes données sur ce serveur.")
    _exporter, supprimer = _fonctions_rgpd()
    try:
        # Même verrou par serveur que les commandes Discord.
        import database as _database
        _database.set_current_guild(guild_id)
        _handler = request.app.get("db_handler")
        if _handler is not None:
            async with _handler.verrou_base():
                resultat = supprimer(guild_id, str(session["user"]["id"]))
        else:
            resultat = supprimer(guild_id, str(session["user"]["id"]))
    except ErreurApi:
        raise
    except Exception:
        logger.exception("Dashboard : échec suppression données serveur %s",
                         guild_id)
        raise ErreurApi(500, "La suppression de tes données a échoué.")
    reponse = {"ok": True}
    try:
        json.dumps(resultat)
    except (TypeError, ValueError):
        resultat = None
    if resultat is not None:
        reponse["resultat"] = resultat
    return _json(reponse)


async def api_guilds(request):
    """Serveurs du rail : gérables avec bot, plus ceux où l'utilisateur
    peut inviter le bot (propriétaire, admin ou « Gérer le serveur »)
    mais où il est absent, affichés grisés avec un lien d'ajout."""
    session = _exiger_session(request)
    bot = request.app["bot"]
    resultat = []
    for guild_oauth in session["guilds"]:
        if not _id_valide(guild_oauth.get("id")):
            continue
        peut_inviter = bool(guild_oauth.get("owner")) or peut_gerer(
            guild_oauth.get("permissions"), [], None)
        present = bot is not None and bot.get_guild(
            int(guild_oauth["id"])) is not None
        if not present:
            if peut_inviter:
                resultat.append({
                    "id": str(guild_oauth["id"]),
                    "name": guild_oauth.get("name") or "",
                    "icon_url": _icone_url(guild_oauth["id"],
                                           guild_oauth.get("icon")),
                    "owner": bool(guild_oauth.get("owner")),
                    "bot_present": False,
                    "can_manage": False,
                    "invite_url": lien_invitation(
                        request.app["env"], guild_oauth["id"]),
                    "nom_serveur": None,
                    "mode": None,
                })
            continue
        autorise, guild, config = await _peut_gerer_serveur(
            request, session, guild_oauth)
        if not autorise:
            continue
        resultat.append({
            "id": str(guild_oauth["id"]),
            "name": guild_oauth.get("name") or getattr(guild, "name", ""),
            "icon_url": _icone_url(guild_oauth["id"],
                                   guild_oauth.get("icon")),
            "owner": bool(guild_oauth.get("owner")),
            "bot_present": True,
            "can_manage": True,
            "invite_url": None,
            "nom_serveur": config.get("nom_serveur") or None,
            "mode": (config.get("mode") if config.get("mode") in _MODES
                     else "normal"),
        })
    resultat.sort(key=_cle_tri_serveur)
    return _json({"guilds": resultat,
                  "invite_url": lien_invitation(request.app["env"])})

# ---------------------------------------------------------------------------
# Structure du serveur pour les sélecteurs du dashboard (rôles / salons)
# ---------------------------------------------------------------------------
_TYPES_SALON = {
    "text": "text", "news": "news", "forum": "forum", "voice": "voice",
    "stage_voice": "stage", "category": "category",
    "public_thread": "thread", "private_thread": "thread",
    "news_thread": "thread",
}


def _couleur_role(role):
    """Couleur hexadécimale du rôle, ou None si couleur par défaut."""
    couleur = getattr(role, "colour", None)
    if couleur is None:
        couleur = getattr(role, "color", None)
    valeur = getattr(couleur, "value", couleur)
    try:
        valeur = int(valeur)
    except (TypeError, ValueError):
        return None
    if not valeur:
        return None
    return "#{:06x}".format(valeur & 0xFFFFFF)


def _membre_bot(request, guild):
    """Membre du bot sur ce serveur (guild.me, repli get_member)."""
    membre = getattr(guild, "me", None)
    if membre is not None:
        return membre
    bot = request.app.get("bot") if request is not None else None
    user = getattr(bot, "user", None)
    if user is not None and hasattr(guild, "get_member"):
        return guild.get_member(user.id)
    return None


def structure_serveur(request, guild, emojis_api=None):
    """Rôles et salons du serveur pour les sélecteurs, sans données membre.

    Chaque rôle porte sa position et ``applicable`` : le bot ne peut
    donner/retirer que les rôles strictement sous son rôle le plus haut
    (et jamais les rôles gérés par une intégration ni @everyone).
    ``hierarchie`` dit si le rôle du bot est tout en haut ; sinon le
    dashboard avertit de le placer en haut de la liste des rôles.
    """
    membre_bot = _membre_bot(request, guild)
    role_bot = getattr(membre_bot, "top_role", None)
    position_bot = getattr(role_bot, "position", None)
    if not _est_entier(position_bot):
        position_bot = None
    permissions = getattr(membre_bot, "guild_permissions", None)
    peut_gerer_roles = bool(
        getattr(permissions, "manage_roles", False)
        or getattr(permissions, "administrator", False))
    roles = []
    for role in getattr(guild, "roles", []) or []:
        if not _id_valide(getattr(role, "id", None)):
            continue
        position = getattr(role, "position", 0)
        position = position if _est_entier(position) else 0
        gere = bool(getattr(role, "managed", False))
        everyone = str(role.id) == str(getattr(guild, "id", ""))
        applicable = bool(
            peut_gerer_roles and not gere and not everyone
            and position_bot is not None and position < position_bot)
        roles.append({
            "id": str(role.id),
            "name": str(getattr(role, "name", "") or ""),
            "color": _couleur_role(role),
            "position": position,
            "managed": gere,
            "everyone": everyone,
            "mentionable": bool(getattr(role, "mentionable", False)),
            "applicable": applicable,
            "trop_haut": bool(position_bot is not None
                              and not everyone
                              and position >= position_bot),
        })
    roles.sort(key=lambda r: (-r["position"], r["name"].lower()))
    salons = []
    for salon in getattr(guild, "channels", []) or []:
        if not _id_valide(getattr(salon, "id", None)):
            continue
        type_brut = getattr(getattr(salon, "type", None), "name", None)
        if type_brut is None:
            type_brut = str(getattr(salon, "type", "") or "")
        categorie = getattr(salon, "category", None)
        position = getattr(salon, "position", 0)
        salons.append({
            "id": str(salon.id),
            "name": str(getattr(salon, "name", "") or ""),
            "type": _TYPES_SALON.get(type_brut, "text"),
            "category_id": (str(categorie.id)
                            if categorie is not None
                            and _id_valide(getattr(categorie, "id", None))
                            else None),
            "category_name": (str(getattr(categorie, "name", "") or "")
                              if categorie is not None else None),
            "position": position if _est_entier(position) else 0,
        })
    salons.sort(key=lambda c: (c["category_name"] or "",
                               c["position"], c["name"].lower()))
    positions = [r["position"] for r in roles if not r["everyone"]]
    tout_en_haut = bool(position_bot is not None and positions
                        and position_bot >= max(positions))
    emojis = []
    for emoji in (emojis_api if emojis_api is not None
                  else getattr(guild, "emojis", []) or []):
        if not _id_valide(getattr(emoji, "id", None)):
            continue
        anime = bool(getattr(emoji, "animated", False))
        emojis.append({
            "id": str(emoji.id),
            "name": str(getattr(emoji, "name", "") or ""),
            "animated": anime,
            "url": ("https://cdn.discordapp.com/emojis/"
                    f"{emoji.id}.{'gif' if anime else 'png'}?size=64"),
        })
    emojis.sort(key=lambda e: e["name"].lower())
    return {
        "roles": roles,
        "channels": salons,
        "emojis": emojis,
        "bot": {
            "top_role_id": (str(role_bot.id) if role_bot is not None
                            and _id_valide(getattr(role_bot, "id", None))
                            else None),
            "top_role_name": (str(getattr(role_bot, "name", "") or "")
                              if role_bot is not None else None),
            "top_position": position_bot,
            "can_manage_roles": peut_gerer_roles,
            "tout_en_haut": tout_en_haut,
        },
    }


async def api_structure(request):
    """GET structure : réservé aux gérants (même autorisation que config)."""
    _s, _guild_id, guild, _c = await _autoriser(request)
    emojis_api = None
    fetch = getattr(guild, "fetch_emojis", None)
    if fetch is not None:
        try:
            emojis_api = await fetch()
        except Exception:
            emojis_api = None  # repli sur le cache du bot
    return _json(structure_serveur(request, guild, emojis_api))


def _valider_choix_structure(guild, updates):
    """Refuse un rôle/salon absent du serveur quand la liste est connue.

    Les rôles de config sont stockés par nom (compatibilité commandes) :
    le sélecteur envoie le nom d'un rôle réel. Salons et rôle ping sont
    des IDs. Sans liste (cache vide, tests), on ne bloque pas.
    """
    roles = [r for r in getattr(guild, "roles", []) or []
             if _id_valide(getattr(r, "id", None))]
    if roles:
        noms = [str(getattr(r, "name", "") or "") for r in roles]
        ids_roles = {str(r.id) for r in roles}
        for champ in ("role_gerant", "role_mafieux", "role_banque"):
            if champ not in updates or not updates[champ]:
                continue  # champ vidé : suppression, rien à vérifier
            canonique = _role_canonique(updates[champ], noms)
            if canonique is None:
                return (f"{_libelle(champ)} choisi n'existe plus sur "
                        "le serveur, choisis-en un autre dans la "
                        "liste.")
            updates[champ] = canonique
        if ("role_ping_annonces" in updates
                and updates["role_ping_annonces"]
                and str(updates["role_ping_annonces"]) not in ids_roles):
            return ("Le rôle pingé aux annonces choisi n'existe plus "
                    "sur le serveur, choisis-en un autre dans la "
                    "liste.")
    salons = {str(c.id): c for c in getattr(guild, "channels", []) or []
              if _id_valide(getattr(c, "id", None))}
    if salons:
        for champ in ("salon_annonces", "salon_logs", "salon_posts"):
            if champ not in updates or not updates[champ]:
                continue  # champ vidé : suppression, rien à vérifier
            salon = salons.get(str(updates[champ]))
            if salon is None:
                return (f"{_libelle(champ)} choisi n'existe plus sur "
                        "le serveur, choisis-en un autre dans la "
                        "liste.")
            type_brut = getattr(getattr(salon, "type", None), "name", "")
            types_ok = ("text", "news", "forum") \
                if champ == "salon_posts" else ("text", "news")
            if type_brut and type_brut not in types_ok:
                return (f"Pour {_libelle(champ).lower()}, choisis un "
                        "salon où l'on peut écrire des messages.")
    return None


async def api_guild(request):
    _session_ok, guild_id, guild, config = await _autoriser(request)

    def lire(content):
        users = [u for u in content["userdata"] if isinstance(u, dict)]
        total_cash = sum(_solde(u.get("cash")) for u in users)
        total_bank = sum(_solde(u.get("bank")) for u in users)
        return {
            "users": len(users),
            "total_cash": total_cash,
            "total_bank": total_bank,
            "total": total_cash + total_bank,
            "items": len(_items_valides(content)),
            "income_roles": len(_income_roles_valides(content)),
        }, False

    stats = await _avec_base(request, guild_id, lire)
    guild_oauth = next((g for g in _session_ok["guilds"]
                        if str(g.get("id")) == guild_id), {})
    return _json({
        "guild": {
            "id": guild_id,
            "name": getattr(guild, "name", guild_oauth.get("name")),
            "icon_url": _icone_url(guild_id, guild_oauth.get("icon")),
            "member_count": getattr(guild, "member_count", None),
        },
        "config": _config_publique(config, guild),
        "stats": stats,
    })


async def api_post_config(request):
    _s, guild_id, guild, config = await _autoriser(request)
    payload = await _corps_json(request)
    updates, erreur = valider_config(payload)
    if erreur:
        raise ErreurApi(400, erreur)
    erreur = _valider_choix_structure(guild, updates)
    if erreur:
        raise ErreurApi(400, erreur)
    if "modules" in updates:
        # Fusion : un envoi partiel ne réinitialise pas les autres modules.
        fusion = _config_publique(config, guild)["modules"]
        fusion.update(updates["modules"])
        updates["modules"] = fusion
    nouvelle = _set_config(guild_id, updates)
    return _json({"ok": True,
                  "config": _config_publique(nouvelle, guild)})


async def api_users(request):
    _s, guild_id, guild, _c = await _autoriser(request)

    def lire(content):
        lignes = []
        for user in content["userdata"]:
            if not isinstance(user, dict) or not (
                    _id_valide(user.get("user_id"))
                    or anonymisation.est_pseudonyme(
                        str(user.get("user_id")))):
                continue
            cash, bank = _solde(user.get("cash")), _solde(user.get("bank"))
            items = user.get("items")
            lignes.append({
                "user_id": str(user["user_id"]),
                "cash": cash,
                "bank": bank,
                "total": cash + bank,
                "items_count": len(items) if isinstance(items, list) else 0,
            })
        lignes.sort(key=lambda u: (u["total"], u["cash"]), reverse=True)
        return lignes[:100], False

    users = await _avec_base(request, guild_id, lire)
    # Pseudonyme -> membre à la volée ; pseudo/avatar jamais stockés.
    # Cache incomplet (membres non chargés) : chunk() remplit le cache
    # via l'intent Server Members, sinon les pseudos restent u_….
    def indexer():
        index = {}
        for membre in getattr(guild, "members", []) or []:
            index[anonymisation.pseudonyme(membre.id)] = membre
            index[str(membre.id)] = membre
        bot = request.app.get("bot")
        for membre in getattr(bot, "users", []) or []:
            index.setdefault(anonymisation.pseudonyme(membre.id), membre)
            index.setdefault(str(membre.id), membre)
        return index

    membres = indexer()
    if any(u["user_id"] not in membres for u in users) and \
            hasattr(guild, "chunk"):
        try:
            await guild.chunk()
            membres = indexer()
        except Exception:
            logger.info("Dashboard : chunk membres impossible serveur %s",
                        guild_id)
    for ligne in users:
        membre = membres.get(ligne["user_id"])
        ligne["username"] = getattr(membre, "name", None) if membre else None
        ligne["display_name"] = _pseudo_discord_global(membre)
        avatar = getattr(getattr(membre, "display_avatar", None) or getattr(membre, "avatar", None), "url", None) \
            if membre else None
        ligne["avatar_url"] = _url_cdn_taille(avatar, 128)
        ligne["solde_negatif"] = ligne["cash"] < 0 or ligne["bank"] < 0
    return _json({"users": users})


def _nouvel_utilisateur(user_id):
    # Format exact de database.find_index_in_db (y compris « last-adventure »).
    return {
        "user_id": anonymisation.pseudonyme(user_id),
        "cash": 0,
        "bank": 0,
        "items": "none",
        "used_items": "none",
        "last_slut": "none",
        "last_work": "none",
        "last_crime": "none",
        "last_rob": "none",
        "last-adventure": "none",
    }


async def api_adjust(request):
    _s, guild_id, _g, _c = await _autoriser(request)
    brut = request.match_info.get("user_id", "")
    if anonymisation.est_pseudonyme(brut):
        user_id = brut
    elif _id_valide(brut):
        user_id = anonymisation.pseudonyme(brut)
    else:
        raise ErreurApi(400, "Choisis un membre dans la liste.")
    payload = await _corps_json(request)
    inconnus = set(payload) - {"cash_delta", "bank_delta"}
    if inconnus:
        raise ErreurApi(400, "Certains réglages envoyés ne sont "
                             "pas reconnus, recharge la page puis "
                             "réessaie.")
    if not payload:
        raise ErreurApi(400, "Indique de combien ajuster le cash "
                         "et/ou la banque.")
    deltas = {}
    for champ in ("cash_delta", "bank_delta"):
        if champ in payload:
            valeur, erreur = _entier_borne(payload[champ], champ,
                                           -10 ** 12, 10 ** 12)
            if erreur:
                raise ErreurApi(400, erreur)
            deltas[champ] = valeur

    def ajuster(content):
        user = next((u for u in content["userdata"]
                     if isinstance(u, dict)
                     and anonymisation.pseudonyme(u.get("user_id"))
                     == user_id), None)
        if user is not None:
            user["user_id"] = user_id  # migration douce au passage
        cree = user is None
        if cree:
            user = _nouvel_utilisateur(user_id)
            content["userdata"].append(user)
        clamped = False
        for champ, cle in (("cash_delta", "cash"), ("bank_delta", "bank")):
            nouveau = _solde(user.get(cle)) + deltas.get(champ, 0)
            if nouveau < 0:  # clamp documenté : jamais de solde négatif,
                nouveau, clamped = 0, True  # même préexistant/autre champ
            user[cle] = nouveau
        return {
            "ok": True,
            "created": cree,
            "clamped": clamped,
            "user": {
                "user_id": user_id,
                "cash": _solde(user.get("cash")),
                "bank": _solde(user.get("bank")),
                "total": _solde(user.get("cash")) + _solde(user.get("bank")),
            },
        }, True

    return _json(await _avec_base(request, guild_id, ajuster))


# ---------------------------------------------------------------------------
# API : boutique, salaires, modules (variables), annonce
# ---------------------------------------------------------------------------

def _valider_roles_id(valeur, champ):
    """Liste d'IDs de rôles, ou ["none"] (format historique de la base)."""
    if valeur is None:
        return ["none"], None
    if not isinstance(valeur, list) or len(valeur) > 25:
        return None, (f"{_libelle(champ)} : 25 rôles maximum.")
    resultat = []
    for element in valeur:
        if element == "none":
            resultat.append("none")
            continue
        role_id = _id_valide(element)
        if role_id is None:
            return None, (f"Un des rôles de « {_libelle(champ)[4:]} » "
                          "n'est pas reconnu, choisis-le dans la liste.")
        resultat.append(role_id)
    return resultat or ["none"], None


def _valider_item(payload):
    """Valide un POST /items au format exact de create_new_item."""
    autorises = {"name", "display_name", "price", "cost", "description",
                 "duration", "stock", "amount_in_stock", "max_amount",
                 "required_roles", "given_roles", "removed_roles",
                 "excluded_roles", "maximum_balance", "reply_message",
                 "item_img_url", "vendeur"}
    inconnus = set(payload) - autorises
    if inconnus:
        return None, ("Certains réglages envoyés ne sont pas "
                      "reconnus, recharge la page puis réessaie.")
    nom = payload.get("name")
    if not isinstance(nom, str) or not _NOM_ITEM_RE.match(nom.strip()):
        return None, ("Le nom de l'article est requis : un seul "
                      "mot, 100 caractères maximum (tirets et "
                      "underscores acceptés).")
    nom = nom.strip()
    display_name, erreur = _texte(payload.get("display_name", nom), 1, 200,
                                  "display_name")
    if erreur:
        return None, erreur
    prix = payload.get("price", payload.get("cost"))
    prix, erreur = _entier_borne(prix, "price", 0, 10 ** 12)
    if erreur:
        return None, erreur
    description, erreur = _texte(payload.get("description", ""), 0, 1000,
                                 "description")
    if erreur:
        return None, erreur
    duration, erreur = _entier_borne(payload.get("duration", 99999),
                                     "duration", 0, 99999)
    if erreur:
        return None, erreur

    def stock_ou_illimite(valeur, champ):
        if valeur == "unlimited":
            return "unlimited", None
        return _entier_borne(valeur, champ, 0, 10 ** 9)

    stock, erreur = stock_ou_illimite(
        payload.get("stock", payload.get("amount_in_stock", "unlimited")),
        "stock")
    if erreur:
        return None, erreur
    max_amount, erreur = stock_ou_illimite(
        payload.get("max_amount", "unlimited"), "max_amount")
    if erreur:
        return None, erreur
    roles = {}
    for champ in ("required_roles", "given_roles", "removed_roles",
                  "excluded_roles"):
        roles[champ], erreur = _valider_roles_id(payload.get(champ), champ)
        if erreur:
            return None, erreur
    max_bal = payload.get("maximum_balance", "none")
    if max_bal != "none":
        max_bal, erreur = _entier_borne(max_bal, "maximum_balance",
                                        0, 10 ** 12)
        if erreur:
            return None, erreur
    reply_message, erreur = _texte(
        payload.get("reply_message", "Merci d'avoir acheter cet article."),
        0, 500, "reply_message")
    if erreur:
        return None, erreur
    item_img_url = payload.get("item_img_url", "EMPTY")
    if item_img_url != "EMPTY":
        item_img_url, erreur = _texte(item_img_url, 1, 500, "item_img_url")
        if erreur or not item_img_url.startswith("https://"):
            return None, ("L'image de l'article doit être un lien "
                          "qui commence par https://")
    vendeur, erreur = _texte(payload.get("vendeur", "none"), 1, 100,
                             "vendeur")
    if erreur:
        return None, erreur
    expiration = datetime.now() + timedelta(days=duration)
    return {
        "name": nom,
        "display_name": display_name,
        "price": prix,
        "description": description,
        "duration": duration,
        "amount_in_stock": stock,
        "max_amount": max_amount,
        "required_roles": roles["required_roles"],
        "given_roles": roles["given_roles"],
        "removed_roles": roles["removed_roles"],
        "excluded_roles": roles["excluded_roles"],
        "maximum_balance": max_bal,
        "reply_message": reply_message,
        "expiration_date": str(expiration),
        "item_img_url": item_img_url,
        "vendeur": vendeur,
    }, None


async def api_items(request):
    _s, guild_id, _g, _c = await _autoriser(request)

    def lire(content):
        items = _items_valides(content)
        # Réparation persistée sans perte si un texte stocké était en
        # mojibake : seuls les champs réparés changent.
        repare = items != [i for i in content["items"]
                           if isinstance(i, dict) and i.get("name")]
        if repare:
            content["items"] = items
        return items, repare

    items = await _avec_base(request, guild_id, lire)
    return _json({"items": items})


async def api_post_item(request):
    _s, guild_id, guild, _c = await _autoriser(request)
    payload = await _corps_json(request)
    item, erreur = _valider_item(payload)
    if erreur:
        raise ErreurApi(400, erreur)
    ids_roles = {str(r.id) for r in getattr(guild, "roles", []) or []
                 if _id_valide(getattr(r, "id", None))}
    if ids_roles:
        for champ in ("required_roles", "given_roles", "removed_roles",
                      "excluded_roles"):
            for role_id in item[champ]:
                if role_id != "none" and role_id not in ids_roles:
                    raise ErreurApi(
                        400, f"Un des rôles de "
                             f"« {_libelle(champ)[4:]} » n'existe plus "
                             "sur le serveur, choisis-en un autre.")

    def creer(content):
        existants = _items_valides(content)
        if any(i["name"] == item["name"] for i in existants):
            raise ErreurApi(409, "Un item portant ce nom existe déjà.")
        content["items"] = existants + [item]  # retire le placeholder {}
        return {"ok": True, "item": item}, True

    return _json(await _avec_base(request, guild_id, creer), 201)


async def api_delete_item(request):
    _s, guild_id, _g, _c = await _autoriser(request)
    nom = request.match_info.get("nom", "")
    if not _NOM_ITEM_RE.match(nom):
        raise ErreurApi(400, "Le nom de cet article n'est pas reconnu.")

    def supprimer(content):
        existants = _items_valides(content)
        restants = [i for i in existants if i["name"] != nom]
        if len(restants) == len(existants):
            raise ErreurApi(404, "Cet article n'existe plus dans la boutique.")
        content["items"] = restants
        # Comme remove_item : retirer aussi des inventaires des membres.
        for user in content["userdata"]:
            if isinstance(user, dict) and isinstance(user.get("items"), list):
                user["items"] = [
                    entree for entree in user["items"]
                    if not (isinstance(entree, (list, tuple)) and entree
                            and entree[0] == nom)]
        return {"ok": True, "deleted": nom}, True

    return _json(await _avec_base(request, guild_id, supprimer))


async def api_income_roles(request):
    _s, guild_id, guild, _c = await _autoriser(request)
    roles = await _avec_base(
        request, guild_id,
        lambda content: (_income_roles_valides(content), False))
    # Cache des rôles incomplet : fetch_roles en repli pour résoudre
    # le nom au lieu d'afficher l'ID brut.
    roles_bot = {}
    for role_bot in getattr(guild, "roles", []) or []:
        roles_bot[str(getattr(role_bot, "id", ""))] = role_bot
    if any(str(r["role_id"]) not in roles_bot for r in roles) and \
            hasattr(guild, "fetch_roles"):
        try:
            for role_bot in await guild.fetch_roles():
                roles_bot[str(getattr(role_bot, "id", ""))] = role_bot
        except Exception:
            logger.info("Dashboard : fetch_roles impossible serveur %s",
                        guild_id)
    resultat = []
    for role in roles:
        role_id = str(role["role_id"])
        role_bot = roles_bot.get(role_id)
        if role_bot is None and _id_valide(role_id) and \
                hasattr(guild, "get_role"):
            role_bot = guild.get_role(int(role_id))
        resultat.append({
            "role_id": role_id,
            "role_name": getattr(role_bot, "name", None),
            "role_income": _solde(role.get("role_income")),
            "last_updated": role.get("last_updated"),
        })
    return _json({"income_roles": resultat})


async def api_post_income_role(request):
    _s, guild_id, guild, _c = await _autoriser(request)
    payload = await _corps_json(request)
    inconnus = set(payload) - {"role_id", "role_income", "income"}
    if inconnus:
        raise ErreurApi(400, "Certains réglages envoyés ne sont "
                             "pas reconnus, recharge la page puis "
                             "réessaie.")
    role_id = _id_valide(payload.get("role_id"))
    if role_id is None:
        raise ErreurApi(400, "Choisis le rôle du salaire dans la "
                             "liste.")
    revenu, erreur = _entier_borne(
        payload.get("role_income", payload.get("income")),
        "role_income", 1, 10 ** 12)
    if erreur:
        raise ErreurApi(400, erreur)
    if hasattr(guild, "get_role") and guild.get_role(int(role_id)) is None:
        raise ErreurApi(400, "Le rôle choisi pour ce salaire n'existe "
                         "plus sur le serveur, choisis-en un autre.")

    def creer(content):
        existants = _income_roles_valides(content)
        if any(str(r["role_id"]) == role_id for r in existants):
            raise ErreurApi(409, "Ce rôle a déjà un salaire.")
        # Format exact de new_income_role ; role_id en chaîne, comme le
        # chemin interne (les comparaisons de la base le tolèrent,
        # int(role_id) est utilisé partout où un nombre est requis).
        nouveau = {
            "role_id": role_id,
            "role_income": revenu,
            "last_single_called": {},
            "last_updated": str(datetime.now()),
        }
        content["income_roles"] = existants + [nouveau]
        return {"ok": True, "income_role": {
            "role_id": role_id, "role_income": revenu,
            "last_updated": nouveau["last_updated"]}}, True

    return _json(await _avec_base(request, guild_id, creer), 201)


async def api_delete_income_role(request):
    _s, guild_id, _g, _c = await _autoriser(request)
    role_id = _id_valide(request.match_info.get("role_id", ""))
    if role_id is None:
        raise ErreurApi(400, "Choisis un rôle dans la liste.")

    def supprimer(content):
        existants = _income_roles_valides(content)
        restants = [r for r in existants if str(r["role_id"]) != role_id]
        if len(restants) == len(existants):
            raise ErreurApi(404, "Ce salaire n'existe plus.")
        content["income_roles"] = restants
        return {"ok": True, "deleted": role_id}, True

    return _json(await _avec_base(request, guild_id, supprimer))


def _module_variables(content, nom):
    """Dict variables du module ``nom`` dans la base, ou None."""
    for module in content["variables"]:
        if isinstance(module, dict) and module.get("name") == nom:
            return module
    index = _MODULES_VARIABLES.index(nom) \
        if nom in _MODULES_VARIABLES else None
    if index is not None and index < len(content["variables"]) and \
            isinstance(content["variables"][index], dict):
        return content["variables"][index]
    return None


async def api_modules(request):
    _s, guild_id, _g, _c = await _autoriser(request)

    def lire(content):
        modules = []
        for nom in _MODULES_VARIABLES:
            module = _module_variables(content, nom) or {}
            variables = {
                cle: valeur for cle, valeur in module.items()
                if cle != "name" and isinstance(valeur, (int, float))
                and not isinstance(valeur, bool)}
            modules.append({"name": nom, "variables": variables})
        return modules, False

    modules = await _avec_base(request, guild_id, lire)
    return _json({"modules": modules})


async def api_post_module(request):
    _s, guild_id, _g, _c = await _autoriser(request)
    nom = request.match_info.get("nom", "")
    if nom not in _MODULES_VARIABLES:
        raise ErreurApi(400, "Cette activité n'est pas proposée, "
                             "choisis-en une dans la liste.")
    payload = await _corps_json(request)
    inconnus = set(payload) - {"variable", "valeur"}
    if inconnus:
        raise ErreurApi(400, "Certains réglages envoyés ne sont "
                             "pas reconnus, recharge la page puis "
                             "réessaie.")
    variable = payload.get("variable")
    if not isinstance(variable, str) or not variable or len(variable) > 64:
        raise ErreurApi(400, "Choisis le réglage à modifier.")
    from variables_modules import valider_variable
    valeur, erreur = valider_variable(variable, payload.get("valeur"))
    if erreur:
        raise ErreurApi(400, erreur)

    def modifier(content, valeur=valeur):
        module = _module_variables(content, nom)
        # Une ancienne valeur stockée en chaîne reste corrigeable ici.
        if module is None or variable not in module or \
                isinstance(module[variable], bool) or \
                not isinstance(module[variable], (int, float, str)):
            raise ErreurApi(400, "Ce réglage n'existe pas pour "
                                 "cette activité.")
        from variables_modules import valider_variable
        valeur, erreur = valider_variable(variable, valeur, module)
        if erreur:
            raise ErreurApi(400, erreur)
        ancienne = module[variable]
        module[variable] = valeur
        return {"ok": True, "module": nom, "variable": variable,
                "ancienne_valeur": ancienne, "valeur": valeur}, True

    return _json(await _avec_base(request, guild_id, modifier))


async def api_announce(request):
    session, _guild_id, guild, config = await _autoriser(request)
    payload = await _corps_json(request)
    inconnus = set(payload) - {"titre", "message"}
    if inconnus:
        raise ErreurApi(400, "Certains réglages envoyés ne sont "
                             "pas reconnus, recharge la page puis "
                             "réessaie.")
    titre, erreur = _texte(payload.get("titre"), 1, 256, "titre")
    if erreur:
        raise ErreurApi(400, erreur)
    message, erreur = _texte(payload.get("message"), 1, 4000, "message")
    if erreur:
        raise ErreurApi(400, erreur)
    salon_id = _id_valide(config.get("salon_annonces"))
    channel = None
    if salon_id is not None:
        channel = guild.get_channel(int(salon_id)) \
            if hasattr(guild, "get_channel") else None
        if channel is None and request.app["bot"] is not None:
            channel = request.app["bot"].get_channel(int(salon_id))
    if channel is None:
        raise ErreurApi(400, "Aucun salon d'annonces n'est réglé "
                             "pour ce serveur : choisis-le dans "
                             "Configuration, puis réessaie.")
    from presentation import creer_embed, harmoniser, set_contexte_serveur
    set_contexte_serveur(config, getattr(guild, "name", None))
    embed = harmoniser(creer_embed("annonce", titre=titre,
                                   description=message))
    kwargs = {}
    try:
        import discord
        # Aucune mention ne doit partir depuis le dashboard, même si le
        # texte contient @everyone (dans un embed il ne pinguerait pas,
        # ceinture et bretelles).
        kwargs["allowed_mentions"] = discord.AllowedMentions.none()
    except Exception:
        pass
    try:
        envoye = await channel.send(embed=embed, **kwargs)
    except Exception as erreur_envoi:
        logger.warning("Dashboard : envoi d'annonce refusé (%s)",
                       type(erreur_envoi).__name__)
        raise ErreurApi(502, "Discord a refusé l'envoi de "
                             "l'annonce : vérifie que BoukiBot peut "
                             "écrire dans le salon d'annonces.")
    logger.info("Dashboard : annonce publiée sur le serveur %s par %s",
                _guild_id, session["user"]["id"])
    return _json({"ok": True,
                  "message_id": str(getattr(envoye, "id", "")) or None,
                  "channel_id": salon_id})


# ---------------------------------------------------------------------------
# API : présence (« joue à ») — globale au bot, serveur historique seul
# ---------------------------------------------------------------------------

async def _autoriser_presence(request):
    """Comme _autoriser, plus : serveur historique uniquement.

    La présence est globale au compte du bot (limite Discord) : un
    gérant d'un autre serveur ne doit pas changer le statut vu par
    tout le monde.
    """
    session, guild_id, guild, config = await _autoriser(request)
    if not _est_serveur_historique(guild_id):
        raise ErreurApi(
            403, "La présence (« joue à ») est globale au bot : Discord "
                 "ne permet pas un statut par serveur. Elle se règle "
                 "uniquement depuis le serveur historique du bot.")
    return session, guild_id, guild, config


async def api_presence(request):
    # Lecture ouverte à tout gérant (présence globale et publique) :
    # pas de toast d'erreur sur un serveur générique, juste lecture
    # seule. L'écriture reste réservée au serveur historique.
    _s, guild_id, _g, _c = await _autoriser(request)
    from presence_config import charger_textes
    textes = charger_textes()
    return _json({"textes": textes, "personnalisee": bool(textes),
                  "modifiable": _est_serveur_historique(guild_id),
                  "placeholders": ["{serveurs}", "{monnaie}"],
                  "types": ["playing", "watching", "listening",
                            "competing"]})


async def api_post_presence(request):
    await _autoriser_presence(request)
    payload = await _corps_json(request)
    inconnus = set(payload) - {"textes"}
    if inconnus:
        raise ErreurApi(400, "Certains réglages envoyés ne sont "
                             "pas reconnus, recharge la page puis "
                             "réessaie.")
    from presence_config import charger_textes, enregistrer_textes
    deja_defaut = not charger_textes() and not payload.get("textes")
    try:
        textes = enregistrer_textes(payload.get("textes"))
    except ValueError as erreur:
        raise ErreurApi(400, str(erreur))
    # Réveil immédiat de la rotation (sinon effet après l'intervalle).
    evenement = getattr(request.app.get("bot"),
                        "_presence_a_recharger", None)
    if evenement is not None:
        evenement.set()
    return _json({"ok": True, "textes": textes,
                  "personnalisee": bool(textes),
                  "deja_defaut": deja_defaut})


# ---------------------------------------------------------------------------
# OAuth2 Discord : /login, /auth/callback, /logout
# ---------------------------------------------------------------------------

# --- Assets statiques : cache long versionné, gzip, ETag ---------------
# Les pages référencent /static/...?v=<empreinte du contenu> : au F5 le
# navigateur réutilise son cache (immutable), et tout changement de CSS/JS
# change l'URL. Sans version, revalidation par ETag (304 si inchangé).
def _empreinte(contenu):
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()[:12]


def _asset(chemin, contenu):
    if chemin.endswith(".css"):
        contenu = _minifier_css(contenu)
    return f"{chemin}?v={_empreinte(contenu)}"



def _minifier_css(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\s+", " ", css)
    css = re.sub(r"\s*([{}:;,>])\s*", r"\1", css)
    return css.replace(";}", "}").replace(" !important", "!important").strip()


def _reponse_statique(request, contenu, type_contenu):
    if type_contenu == "text/css":
        contenu = _minifier_css(contenu)
    corps = contenu.encode("utf-8")
    etag = '"' + _empreinte(contenu) + '"'
    entetes = {"ETag": etag, "Vary": "Accept-Encoding"}
    if request.query.get("v") == _empreinte(contenu):
        entetes["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        entetes["Cache-Control"] = "public, max-age=3600"
    if request.headers.get("If-None-Match") == etag:
        return web.Response(status=304, headers=entetes)
    if "gzip" in request.headers.get("Accept-Encoding", ""):
        entetes["Content-Encoding"] = "gzip"
        return web.Response(body=gzip.compress(corps, 6),
                            content_type=type_contenu, charset="utf-8",
                            headers=entetes)
    return web.Response(body=corps, content_type=type_contenu,
                        charset="utf-8", headers=entetes)


# --- Widget GitHub de la vitrine (open source) ---------------------------
# Stars/forks du dépôt public, récupérés côté serveur et mis en cache
# une heure dans l'app : la page n'attend jamais GitHub. Le
# rafraîchissement part en arrière-plan quand le cache expire ; en cas
# d'échec (GitHub injoignable, rate limit 403/429…), on garde les
# dernières valeurs connues et on réessaie plus tard — sans valeur
# connue, la vitrine affiche le lien du dépôt sans compteur, jamais
# d'erreur. Aucun JS externe, aucune ressource lourde côté visiteur.
# Actif uniquement au vrai démarrage (demarrer_dashboard) pour que les
# tests et le dev local ne fassent aucun appel réseau ; coupable par
# BOUKIBOT_GITHUB_STATS=0.
_DEPOT_GITHUB_URL = "https://github.com/BryanDrouet/BoukiBot"
_API_GITHUB_DEPOT = "https://api.github.com/repos/BryanDrouet/BoukiBot"
_CACHE_GITHUB_DUREE = 3600        # 1 h entre deux appels à l'API GitHub
_CACHE_GITHUB_REESSAI = 900       # 15 min après un échec, avant réessai


def _github_stats_active(env):
    """False si BOUKIBOT_GITHUB_STATS vaut 0/false/non/off."""
    valeur = (env.get("BOUKIBOT_GITHUB_STATS") or "").strip().lower()
    return valeur not in ("0", "false", "non", "off")


def _stats_github_valides(donnees):
    """(stars, forks) si la réponse API est saine, sinon None."""
    if not isinstance(donnees, dict):
        return None
    stars = donnees.get("stargazers_count")
    forks = donnees.get("forks_count")
    for valeur in (stars, forks):
        if isinstance(valeur, bool) or not isinstance(valeur, int) \
                or valeur < 0:
            return None
    return stars, forks


async def _rafraichir_stats_github(app):
    """Met à jour le cache stars/forks ; échec = anciennes valeurs."""
    cache = app["github_stats"]
    if cache["en_cours"]:
        return
    cache["en_cours"] = True
    try:
        entetes = {"Accept": "application/vnd.github+json",
                   "User-Agent": "BoukiBot (boukibot.example.com)"}
        async with ClientSession(
                timeout=ClientTimeout(total=3),
                headers=entetes) as http:
            async with http.get(_API_GITHUB_DEPOT) as reponse:
                if reponse.status != 200:
                    # Rate limit : attendre le reset annoncé si présent.
                    reset = reponse.headers.get("X-RateLimit-Reset", "")
                    if reponse.status in (403, 429) and reset.isdigit():
                        cache["expire"] = min(
                            max(int(reset),
                                time.time() + _CACHE_GITHUB_REESSAI),
                            time.time() + _CACHE_GITHUB_DUREE)
                    else:
                        cache["expire"] = (time.time()
                                           + _CACHE_GITHUB_REESSAI)
                    return
                stats = _stats_github_valides(await reponse.json())
        if stats is None:
            cache["expire"] = time.time() + _CACHE_GITHUB_REESSAI
            return
        cache["stars"], cache["forks"] = stats
        cache["expire"] = time.time() + _CACHE_GITHUB_DUREE
    except asyncio.CancelledError:
        raise
    except Exception:
        # GitHub injoignable : repli silencieux, réessai différé.
        cache["expire"] = time.time() + _CACHE_GITHUB_REESSAI
    finally:
        cache["en_cours"] = False


def _stats_github(app):
    """(stars, forks) en cache ou None, sans jamais attendre le réseau.

    Déclenche le rafraîchissement en arrière-plan si le cache est
    expiré et que le widget est actif (vrai démarrage uniquement).
    """
    cache = app.get("github_stats") if app is not None else None
    if not cache:
        return None
    if app.get("github_stats_actif") and not cache["en_cours"] \
            and time.time() >= cache["expire"]:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            asyncio.create_task(_rafraichir_stats_github(app))
    if cache["stars"] is None:
        return None
    return cache["stars"], cache["forks"]


async def page_accueil(request):
    """Racine selon l'hôte : dashboard sur admin, vitrine sinon."""
    if type_hote(request.host, request.app["env"]) == "admin":
        return await page_admin(request)
    return await page_publique(request)


async def page_admin(request):
    # Sans session, pas de page de connexion intermédiaire : direction
    # Discord via /login. Exception : le retour d'une connexion
    # annulée ou échouée (?erreur=…) affiche le panel avec le message
    # en grand public et le bouton pour réessayer, sans boucle.
    if "erreur" not in request.query and _session(request) is None:
        raise web.HTTPFound(
            "/login" + _suffixe_langue(_langue_requete(request)))
    nom_bot, icone = _nom_bot_et_icone()
    return _reponse_html(request, _page_html(
        nom_bot, icone, _langue_requete(request), request.path,
        url_accueil=_url_accueil_public(
            request.app["env"], _langue_requete(request),
            langue_explicite=True)))


async def page_publique(request):
    nom_bot, icone = _nom_bot_et_icone()
    env = request.app["env"]
    return _reponse_html(request, _page_publique_html(
        nom_bot, icone, lien_invitation(env), _url_admin(request),
        _langue_requete(request, automatique=True), request.path,
        langue_explicite=bool(_code_langue_valide(
            request.query.get("lang"))),
        stats_github=_stats_github(request.app),
        url_accueil=_url_accueil_public(
            env, _langue_requete(request, automatique=True),
            langue_explicite=bool(_code_langue_valide(
                request.query.get("lang"))))),
        memoriser=False)


async def page_statut(request):
    """Panel statut public : état, shards, latences, uptime.

    Aucune donnée de serveur ni de joueur, seulement des compteurs.
    """
    nom_bot, icone = _nom_bot_et_icone()
    etat = statut_bot.etat_bot(request.app.get("bot"))
    etat["historique_latence"] = statut_bot.lire_historique()
    return _reponse_html(request, _page_statut_html(
        nom_bot, icone, etat, _url_admin(request),
        _langue_requete(request, automatique=True), request.path,
        langue_explicite=bool(_code_langue_valide(
            request.query.get("lang"))),
        url_accueil=_url_accueil_public(
            request.app["env"],
            _langue_requete(request, automatique=True),
            langue_explicite=bool(_code_langue_valide(
                request.query.get("lang"))))),
        memoriser=False)


async def commandes_details(request):
    """Détails des commandes pour la modal du site public.

    Chargés en JSON au premier clic plutôt qu'embarqués dans la page :
    l'accueil reste léger, le détail arrive en une requête cachée.
    """
    langue = _langue_requete(request, automatique=True)
    reponse = _json({
        commande: _texte_web("web.public.commande_detail." + slug,
                             langue, (dfr, den))
        for commande, slug, _fr, _en, dfr, den in _COMMANDES_PUBLIQUES})
    reponse.headers["Cache-Control"] = "public, max-age=3600"
    return reponse


async def static_public_css(request):
    return _reponse_statique(request, _CSS_PUBLIC, "text/css")


async def static_css(request):
    return _reponse_statique(request, _CSS, "text/css")


async def static_js(request):
    return _reponse_statique(request, _JS, "application/javascript")


async def healthz(request):
    return _json({"ok": True})


async def login(request):
    env = request.app["env"]
    if not dashboard_active(env):
        # Page d'erreur stylée en grand public, pas de JSON technique.
        raise web.HTTPServiceUnavailable()
    if _session(request) is not None:
        # Déjà connecté : le bouton « Panel de gestion » (et tout lien
        # /login) mène directement au panel, sans repasser par Discord.
        retour = "/admin" if type_hote(request.host, env) == "local" \
            else "/"
        raise web.HTTPFound(
            retour + _suffixe_langue(_langue_requete(request)))
    _purger_expires(request.app)
    etat = secrets.token_urlsafe(32)
    request.app["oauth_states"][etat] = time.time() + _DUREE_STATE_OAUTH
    parametres = urlencode({
        "client_id": env["DISCORD_CLIENT_ID"],
        "redirect_uri": f"{_base_url(env)}/auth/callback",
        "response_type": "code",
        "scope": "identify guilds",
        "state": etat,
    })
    redirection = web.HTTPFound(f"{_DISCORD_OAUTH}?{parametres}")
    code_langue = _code_langue_valide(request.query.get("lang"))
    if code_langue:
        # La langue choisie sur le site public survit au passage par
        # Discord : cookie posé avant la redirection.
        redirection.set_cookie(
            _COOKIE_LANGUE, code_langue, max_age=_DUREE_COOKIE_LANGUE,
            path="/", samesite="Lax", secure=_contexte_https(request))
    raise redirection


async def auth_callback(request):
    env = request.app["env"]
    retour = "/admin" if type_hote(request.host, env) == "local" else "/"
    _purger_expires(request.app)
    etat = request.query.get("state", "")
    # State à usage unique : retiré qu'il soit valide ou non.
    expiration = request.app["oauth_states"].pop(etat, None)
    if request.query.get("error") == "access_denied":
        # Annulation sur Discord : retour propre, message simple,
        # pas de relance automatique de la connexion.
        raise web.HTTPFound(f"{retour}?erreur=annulation")
    code = request.query.get("code", "")
    if not etat or expiration is None or not code:
        raise web.HTTPFound(f"{retour}?erreur=connexion")
    donnees_token = {
        "client_id": env["DISCORD_CLIENT_ID"],
        "client_secret": env["DISCORD_CLIENT_SECRET"],
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": f"{_base_url(env)}/auth/callback",
    }
    try:
        async with ClientSession(
                timeout=ClientTimeout(total=15)) as http:
            async with http.post(f"{_DISCORD_API}/oauth2/token",
                                 data=donnees_token) as reponse:
                if reponse.status != 200:
                    raise web.HTTPFound(f"{retour}?erreur=connexion")
                token = (await reponse.json()).get("access_token")
            if not token:
                raise web.HTTPFound(f"{retour}?erreur=connexion")
            entetes = {"Authorization": f"Bearer {token}"}
            async with http.get(f"{_DISCORD_API}/users/@me",
                                headers=entetes) as reponse:
                if reponse.status != 200:
                    raise web.HTTPFound(f"{retour}?erreur=connexion")
                user = await reponse.json()
            async with http.get(f"{_DISCORD_API}/users/@me/guilds",
                                headers=entetes) as reponse:
                if reponse.status != 200:
                    raise web.HTTPFound(f"{retour}?erreur=connexion")
                guilds = await reponse.json()
            # Le token n'est ni stocké ni journalisé : il meurt ici.
    except web.HTTPFound:
        raise
    except Exception as erreur:
        logger.warning("Dashboard : échec OAuth (%s)",
                       type(erreur).__name__)
        raise web.HTTPFound(f"{retour}?erreur=connexion")
    if not isinstance(user, dict) or not _id_valide(user.get("id")) \
            or not isinstance(guilds, list):
        raise web.HTTPFound(f"{retour}?erreur=connexion")
    session_id = secrets.token_urlsafe(32)
    # Minimisation : ni pseudo ni avatar stockés en session, guilds
    # réduites aux champs nécessaires aux droits et à l'affichage.
    request.app["sessions"][_empreinte_session(session_id)] = {
        "user": {"id": str(user["id"])},
        "guilds": [{"id": str(g["id"]), "name": g.get("name"),
                    "icon": g.get("icon"),
                    "permissions": g.get("permissions"),
                    "owner": bool(g.get("owner"))}
                   for g in guilds if isinstance(g, dict)
                   and _id_valide(g.get("id"))],
        "csrf": secrets.token_urlsafe(32),
        "expires": time.time() + _DUREE_SESSION,
        "auth_time": time.time(),
    }
    request.app.setdefault("sessions_revoquees", set()).discard(
        _empreinte_session(session_id))
    _sauver_sessions(request.app)
    reponse = web.HTTPFound(retour)
    _poser_cookie_session(reponse, session_id, env)
    logger.info("Dashboard : connexion de l'utilisateur %s",
                anonymisation.pseudonyme_court(user["id"]))
    raise reponse


def _revoquer_session(request):
    """Révoque la session du cookie et prépare la réponse JSON."""
    sid = verifier_session(request.cookies.get(_COOKIE_SESSION),
                           request.app["env"]["SESSION_SECRET"])
    if sid:
        # Révocation définitive : la fusion à la sauvegarde ne doit pas
        # ressusciter cette session depuis le fichier.
        request.app.setdefault("sessions_revoquees", set()).add(
            _empreinte_session(sid))
        request.app["sessions"].pop(_empreinte_session(sid), None)
        request.app["sessions"].pop(sid, None)
        _sauver_sessions(request.app)
    reponse = _json({"ok": True})
    # Mêmes attributs que la pose, Secure inclus en https, pour que le
    # navigateur supprime bien le cookie posé.
    reponse.del_cookie(_COOKIE_SESSION, path="/", httponly=True,
                       samesite="Lax",
                       secure=_cookie_secure(request.app["env"]))
    return reponse


async def logout(request):
    session = _exiger_session(request)
    _exiger_csrf(request, session)
    return _revoquer_session(request)


def _origine_publique_autorisee(request):
    """Origine de la requête si c'est le site public (ou le local)."""
    origine = (request.headers.get("Origin") or "").rstrip("/")
    if not origine:
        return None
    if origine == _public_base_url(request.app["env"]):
        return origine
    # Développement local : même hôte que la requête.
    if type_hote(request.host, request.app["env"]) == "local" and \
            _normaliser_hote(urlparse(origine).netloc) == \
            _normaliser_hote(request.host):
        return origine
    return None


def _entetes_cors_public(request, reponse):
    origine = _origine_publique_autorisee(request)
    if origine:
        reponse.headers["Access-Control-Allow-Origin"] = origine
        reponse.headers["Access-Control-Allow-Credentials"] = "true"
        reponse.headers["Vary"] = "Origin"
    return reponse


async def api_session_deconnexion(request):
    """Déconnexion depuis le site public (bouton à côté du panel).

    Protection anti-CSRF sans jeton : origine strictement limitée au
    site public configuré (ou au même hôte en local) et en-tête
    personnalisé exigé, ce qui force un préflight CORS qu'un site
    tiers ne peut pas satisfaire.
    """
    if request.method == "OPTIONS":
        reponse = web.Response(status=204)
        if _origine_publique_autorisee(request):
            _entetes_cors_public(request, reponse)
            reponse.headers["Access-Control-Allow-Methods"] = "POST"
            reponse.headers["Access-Control-Allow-Headers"] = \
                "X-BoukiBot-Public"
            reponse.headers["Access-Control-Max-Age"] = "600"
        return reponse
    if not _origine_publique_autorisee(request) or \
            request.headers.get("X-BoukiBot-Public") != "1":
        raise ErreurApi(403, "Cette demande n'est pas autorisée, "
                         "recharge la page puis réessaie.")
    _exiger_session(request)
    return _entetes_cors_public(request, _revoquer_session(request))


# ---------------------------------------------------------------------------
# Pages légales : servies à l'identique sur l'hôte public et l'hôte admin
# (le routage par hôte ne bloque que l'API/auth sur le public et le CSS
# public sur l'admin ; /static/legal.css passe donc sur les deux).
# Textes rédigés pour un éditeur particulier en France, contact Discord
# uniquement (Bryan_Drouet), hébergement OVHcloud.
#
# Design : système unique partagé par le site public, le dashboard et les
# pages légales. _CSS_BASE (défini plus bas, avant _CSS_LEGAL) porte les
# variables, composants, motion et accessibilité ; chaque feuille servie
# (_CSS_LEGAL, _CSS_PUBLIC, _CSS) le compose avec ses règles propres.
# Aucun CDN, aucune police externe : typographie système, CSP 'self'.
# ---------------------------------------------------------------------------

def _bouton_gerants(admin, langue="fr"):
    """Bouton « Connexion » de l'en-tête public/statut.

    Style connexion, accueillant : icône utilisateur Lucide
    (circle-user-round) en SVG inline, bordure verte du thème,
    jamais rouge (le rouge évoque une zone de danger). Secondaire
    face au bouton principal « Ajouter à Discord » du héros.
    """
    return (
        f'<a class="bouton secondaire bouton-gerants" href="{admin}" '
        'data-panel>'
        '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
        'stroke-linejoin="round" aria-hidden="true">'
        '<path d="M18 20a6 6 0 0 0-12 0"/><circle cx="12" cy="10" r="4"/>'
        '<circle cx="12" cy="12" r="10"/></svg>'
        f'<span>'
        f'{_t_html("web.commun.espace_gerants", langue)}</span></a>'
        f'<button type="button" class="bouton deconnexion" '
        f'data-deconnexion hidden '
        f'aria-label="{_t_html("web.admin.deconnexion", langue)}">'
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" aria-hidden="true">'
        '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>'
        '<polyline points="16 17 21 12 16 7"/>'
        '<line x1="21" x2="9" y1="12" y2="12"/></svg></button>')


def _pied_de_page_html(nom_echappe, langue="fr", chemin=None,
                       langue_explicite=False):
    """Petit bouton rond info en bas à droite : liens légaux et statut.

    ``chemin`` donné = public/statut/légal : langue automatique
    (navigateur ou ?lang=), pas de sélecteur. L'admin garde son
    sélecteur dans Mon compte.
    """
    toujours = chemin is not None and langue_explicite
    return f"""<details class="bouton-info">
  <summary aria-label="Informations et liens légaux"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/></svg></summary>
  <div class="bouton-info-panneau">
    {_liens_legaux(langue, toujours, separateurs=False)}
    <a href="/statut{_suffixe_langue(langue, toujours)}">{_t_html("web.commun.statut_bot", langue)}</a>
  </div>
</details>"""


def _page_legale_html(titre, corps, nom_bot, langue="fr", chemin="/",
                      langue_explicite=False, url_accueil=None):
    nom = html.escape(nom_bot)
    titre_echappe = html.escape(titre)
    # Liens internes des textes légaux : garder la langue courante
    # (pas de cookie côté public pour la porter d'une page à l'autre).
    if langue_explicite:
        for chemin_legal in ("/confidentialite", "/conditions",
                             "/mentions-legales"):
            corps = corps.replace(f'href="{chemin_legal}"',
                                  f'href="{chemin_legal}?lang={langue}"')
            corps = corps.replace(f'href="{chemin_legal}?lang=en"',
                                  f'href="{chemin_legal}?lang={langue}"')
    pied = _pied_de_page_html(nom, langue=langue, chemin=chemin,
                              langue_explicite=langue_explicite)
    return f"""<!doctype html>
<html {_attributs_html(langue)}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0a100b">
<title>{titre_echappe} — {nom}</title>
<link rel="stylesheet" href="{_asset('/static/legal.css', _CSS_LEGAL)}">
<script src="{_asset('/static/langue.js', _JS_LANGUE)}" defer></script>
</head>
<body>
<a class="lien-evitement" href="#contenu">{_t_html("web.commun.aller_contenu", langue)}</a>
<header class="barre">
  <a class="marque" href="{html.escape(url_accueil or _url_accueil_public(langue=langue, langue_explicite=langue_explicite), quote=True)}">{nom}</a>
</header>
<main id="contenu" tabindex="-1">
<article aria-labelledby="titre-page">
<h1 id="titre-page">{titre_echappe}</h1>
<p class="maj texte-secondaire">{_t_html("web.legal.maj", langue, date=_texte_web("web.legal.date_maj", langue, _DATE_MAJ_LEGAL))}</p>
{corps}
</article>
</main>
{pied}
</body>
</html>
"""


def _corps_confidentialite_fr():
    return f"""
<p>Cette politique explique quelles données personnelles sont traitées par
le bot Discord BoukiBot, son site public et son dashboard de gestion,
pourquoi, combien de temps, et comment exercer tes droits. Elle est
rédigée en langage clair ; les références au RGPD (règlement (UE)
2016/679) sont données quand elles aident à s'y retrouver.</p>

<h2>1. Responsable du traitement et contact</h2>
<p>Le responsable du traitement est <strong>Bryan Drouet</strong>,
particulier établi en France, éditeur du bot à titre non professionnel.
Aucun délégué à la protection des données n'est désigné (ce n'est pas
obligatoire pour ce service) : pour toute question sur tes données ou
pour exercer tes droits, contacte-le <strong>{_CONTACT_DISCORD}</strong>.
Aucune adresse e-mail ni adresse postale n'est publiée pour ce service.
Tu peux aussi exercer directement tes droits d'accès et d'effacement
depuis Discord (commande <code>/donnees</code>) et depuis la section
« Mes données » du dashboard, sans passer par un message (voir § 7).</p>

<h2>2. Données traitées</h2>
<ul>
<li><strong>Identité Discord</strong> : ton identifiant Discord (ID),
ton pseudo et, le cas échéant, ton avatar, récupérés lors de la
connexion au dashboard via OAuth2 Discord (autorisations
<code>identify</code> et <code>guilds</code> : identité et liste de tes
serveurs). Le jeton d'accès Discord ne sert que le temps de la connexion
puis est oublié : il n'est ni conservé, ni journalisé.</li>
<li><strong>Données d'économie, par serveur</strong> : pour chaque
serveur Discord où le bot est présent et où tu joues, tes soldes (cash
et banque) en monnaie virtuelle du serveur, ton inventaire d'objets et
tes délais d'attente (cooldowns) des commandes. Chaque serveur a sa base
isolée : tes données d'un serveur ne sont pas mélangées à celles d'un
autre.</li>
<li><strong>Configuration des serveurs</strong> : réglages choisis par
les gérants de chaque serveur (monnaie, modules, salons et rôles
désignés par leurs identifiants Discord, etc.), et contenus publiés via
le bot (annonces, posts).</li>
<li><strong>Session du dashboard</strong> : un identifiant de session
aléatoire, ton identité Discord, la liste de tes serveurs au moment de
la connexion et un jeton anti-CSRF, conservés côté serveur le temps de
la session (30 jours glissants : chaque visite prolonge la
session de 30 jours, déconnexion possible à tout moment).</li>
<li><strong>Logs techniques</strong> : journaux d'erreurs et
d'événements techniques du bot et du site (par exemple connexions au
dashboard, erreurs), pour la sécurité et le débogage. Les identifiants
d'utilisateurs y sont anonymisés (remplacés par une empreinte, voir
ci-dessous) ; l'adresse IP peut en revanche apparaître dans les
journaux techniques de l'hébergeur et du relais DNS (voir § 4).</li>
</ul>
<p><strong>Pseudonymisation des données stockées.</strong> Dans les
bases de données du bot (économie, inventaires, délais), ton
identifiant Discord n'est pas stocké en clair : il est remplacé par une
empreinte calculée avec une clé secrète (HMAC), qui permet au bot de
retrouver tes données sans conserver ton identifiant tel quel. Les logs
techniques appliquent le même principe : les identifiants y sont
remplacés par des empreintes. C'est une mesure de protection, pas une
anonymisation complète : ces données restent des données personnelles
au sens du RGPD, tes droits (§ 7) s'appliquent exactement de la même
façon, et l'export comme la suppression restent possibles via ton
compte Discord connecté. La session du dashboard, elle, contient ton
identité Discord le temps de la connexion (30 jours glissants, voir
ci-dessus), et Discord connaît évidemment ton compte sur sa
plateforme.</p>
<p>La monnaie du jeu est <strong>purement virtuelle, sans aucune valeur
monétaire réelle</strong> : elle ne peut ni être achetée, ni convertie,
ni remboursée. Il n'y a ni paiement, ni publicité, ni outil de mesure
d'audience (analytics) sur le site ou le dashboard. Aucune donnée
sensible au sens de l'article 9 du RGPD n'est demandée ni traitée
volontairement : ne mets pas ce type d'information dans tes pseudos,
annonces ou posts.</p>

<h2>3. Finalités et bases légales (article 6 du RGPD)</h2>
<ul>
<li><strong>Faire fonctionner l'économie du jeu</strong> (soldes,
inventaires, cooldowns, classement) et la configuration de chaque
serveur : exécution du service que tu demandes en utilisant le bot,
dans le cadre des <a href="/conditions">conditions d'utilisation</a>
(article 6, § 1, b).</li>
<li><strong>Te connecter au dashboard</strong> et y gérer ton serveur
ou tes données : ton consentement, recueilli sur l'écran d'autorisation
Discord (article 6, § 1, a), et exécution du service demandé
(article 6, § 1, b). Retirer ton consentement (te déconnecter, ou
retirer l'autorisation dans les réglages Discord) ne remet pas en cause
les traitements déjà effectués.</li>
<li><strong>Sécurité, prévention des abus et débogage</strong> (logs
techniques, sessions, vérification des droits de gérant) : intérêt
légitime à protéger le service et ses utilisateurs (article 6, § 1, f).</li>
<li><strong>Répondre à tes demandes d'exercice de droits</strong> :
respect des obligations légales du responsable du traitement
(article 6, § 1, c).</li>
</ul>

<h2>4. Destinataires</h2>
<p>Tes données ne sont ni vendues, ni cédées, ni utilisées à des fins
publicitaires. Elles ne sont accessibles qu'aux destinataires techniques
nécessaires au fonctionnement du service :</p>
<ul>
<li><strong>Discord</strong> : la plateforme sur laquelle le bot
fonctionne (commandes, connexion OAuth2, avatars et icônes servis par
son CDN). Discord traite tes données de compte selon sa propre
politique de confidentialité, en tant que responsable de traitement
indépendant pour sa plateforme.</li>
<li><strong>L'hébergeur du serveur (VPS)</strong> sur lequel tournent
le bot, le site et le dashboard, ainsi que ses sauvegardes techniques :
{_HEBERGEUR}.</li>
<li><strong>Cloudflare</strong> : résolution DNS et relais (proxy) du
trafic vers le site et le dashboard, qui voit donc les requêtes web
(adresse IP, URL demandées).</li>
<li><strong>Les gérants de chaque serveur</strong> : dans le dashboard,
les administrateurs et gérants d'un serveur voient les données
d'économie des membres de <em>leur</em> serveur (soldes, inventaires),
comme dans le classement affiché par le bot. Ils n'ont accès ni aux
données des autres serveurs, ni à tes sessions.</li>
</ul>

<h2>5. Transferts hors de l'Union européenne</h2>
<p>Discord et Cloudflare sont des entreprises américaines : l'utilisation
du bot et la consultation du site peuvent donc impliquer des transferts
de données hors de l'Union européenne, notamment vers les États-Unis,
dans le cadre des garanties mises en place par ces prestataires (par
exemple clauses contractuelles types ou cadre de protection des données
UE–États-Unis, selon le prestataire). En utilisant Discord, tu es déjà
soumis à ses conditions et à sa politique de confidentialité.</p>

<h2>6. Durées de conservation</h2>
<ul>
<li><strong>Données d'économie</strong> : conservées tant que ton
compte et le serveur sont actifs et que le bot y est présent, pour que
tu retrouves tes soldes et ton inventaire d'une session de jeu à
l'autre. Suppression à tout moment sur ta demande (voir § 7).</li>
<li><strong>Serveur quitté par le bot</strong> : les données du serveur
concerné sont purgées au plus tard <strong>30 jours</strong> après le
retrait du bot.</li>
<li><strong>Sessions du dashboard</strong> : <strong>30 jours
glissants</strong> (chaque visite prolonge la session de 30 jours),
puis expiration automatique sans visite (reconnexion Discord
nécessaire), ou révocation immédiate à la déconnexion.
L'état temporaire de connexion OAuth expire après 10 minutes.</li>
<li><strong>Logs techniques</strong> : <strong>30 jours</strong>
maximum.</li>
<li><strong>Sauvegardes techniques</strong> de l'hébergement : les
suppressions y prennent effet lors de leur rotation ; elles ne servent
qu'à restaurer le service en cas d'incident, pas à conserver des
données supprimées.</li>
</ul>

<h2>7. Tes droits et comment les exercer</h2>
<p>Conformément aux articles 15 à 22 du RGPD, tu disposes des droits
suivants sur tes données : <strong>accès</strong>,
<strong>rectification</strong>, <strong>effacement</strong>,
<strong>portabilité</strong> (recevoir tes données dans un format
structuré, ici du JSON), <strong>opposition</strong> aux traitements
fondés sur l'intérêt légitime, et <strong>limitation</strong> du
traitement dans les cas prévus par le RGPD.</p>
<ul>
<li><strong>Accès et portabilité</strong> : commande
<code>/donnees</code> dans Discord, ou section « Mes données » du
dashboard (après connexion Discord) pour télécharger l'export JSON de
tes données, serveur par serveur.</li>
<li><strong>Effacement</strong> : même commande et même section, avec
confirmation explicite. La suppression concerne tes données du serveur
choisi ; répète-la pour chaque serveur si besoin. Elle est définitive :
soldes et inventaire du serveur concerné sont perdus.</li>
<li><strong>Rectification, opposition, limitation</strong>, ou toute
demande que les outils ci-dessus ne couvrent pas (par exemple un serveur
que le bot a quitté) : contacte le responsable du traitement
{_CONTACT_DISCORD}.</li>
</ul>
<p>Ton identité est vérifiée par ton compte Discord connecté (c'est lui
qui prouve que les données sont les tiennes) : aucune pièce d'identité
n'est demandée. Une réponse est apportée dans un délai d'un mois à
compter de la demande (article 12 du RGPD), prolongeable dans les cas
prévus par le texte en t'en informant.</p>
<p>Si tu estimes, après nous avoir contactés, que tes droits ne sont pas
respectés, tu peux introduire une réclamation auprès de la
<strong>CNIL</strong> (Commission nationale de l'informatique et des
libertés), via son site cnil.fr.</p>

<h2>8. Cookies</h2>
<p>Le site public ne dépose aucun cookie : sa langue suit celle de ton
navigateur, ou le paramètre <code>?lang=</code> de l'adresse si tu en
utilises un. Il vérifie seulement, auprès du dashboard, si ta session
est déjà ouverte, pour afficher « Panel de gestion » au lieu de
« Connexion » ; aucune donnée personnelle n'est transmise pour ça. Le dashboard dépose un cookie de préférence,
<code>boukibot_langue</code> (ta langue choisie dans Mon compte
uniquement, <code>SameSite=Lax</code>, attribut <code>Secure</code>
quand le site est en https, 1 an), la même préférence dans le stockage
local de ton navigateur, et un cookie de session,
<code>boukibot_session</code>, strictement nécessaire à ta
connexion : il contient un identifiant de session signé, est en
<code>HttpOnly</code> et <code>SameSite=Lax</code>, avec l'attribut
<code>Secure</code> quand le dashboard est en https, et expire après
30 jours sans visite (chaque visite le renouvelle pour 30 jours).
Étant strictement nécessaires au service ou à la préférence
que tu demandes, ces cookies sont exemptés de consentement (article 82
de la loi Informatique et Libertés) : il n'y a donc pas de bandeau
cookies. Aucun cookie de
mesure d'audience, de publicité ou de traçage tiers n'est utilisé.
Lors de la connexion, Discord peut déposer ses propres cookies sur son
domaine, selon sa politique.</p>

<h2>9. Mineurs</h2>
<p>Le bot s'utilise dans Discord et suppose un compte Discord conforme
aux <a href="/conditions">conditions d'utilisation</a> de Discord, qui
fixent un âge minimum selon les pays. Le service n'est pas destiné aux
enfants en dessous de cet âge. Si tu es parent et penses que ton enfant
a utilisé le bot en dessous de l'âge requis, contacte le responsable du
traitement {_CONTACT_DISCORD} pour faire supprimer ses données.</p>

<h2>10. Sécurité</h2>
<p>Mesures mises en œuvre : sessions conservées côté serveur dans le
volume du bot, sous forme d'empreinte de l'identifiant (le cookie ne
contient qu'un identifiant signé en HMAC-SHA256), jeton anti-CSRF sur
toute modification, droits de gérant revérifiés à chaque requête,
isolation des données par serveur, pseudonymisation des identifiants
stockés par HMAC et logs anonymisés (§ 2), en-têtes de sécurité web
(CSP, nosniff, anti-iframe, HSTS en https), jeton Discord non conservé,
validation stricte des entrées et erreurs sans détail technique. Aucun
système n'est infaillible : en cas de violation de données présentant un
risque pour tes droits, les obligations de notification prévues par le
RGPD (articles 33 et 34) s'appliquent.</p>

<h2>11. Modifications</h2>
<p>Cette politique peut évoluer avec le service ; la date en haut de
page indique la dernière mise à jour. En cas de changement important
(nouvelle finalité, nouveau destinataire), l'information sera portée à
la connaissance des utilisateurs par un moyen adapté (site, serveur
Discord du bot) avant son entrée en vigueur.</p>
"""


def _corps_mentions_legales_fr():
    return f"""
<p>Mentions légales du site public, du dashboard et du bot Discord
BoukiBot, conformément à l'article 6 de la loi n° 2004-575 du 21 juin
2004 pour la confiance dans l'économie numérique (LCEN).</p>

<h2>Éditeur</h2>
<ul>
<li><strong>Éditeur et directeur de la publication</strong> :
Bryan Drouet, particulier éditeur à titre non professionnel, établi en
France.</li>
<li><strong>Contact</strong> : {_CONTACT_DISCORD}. Aucune adresse
e-mail ni adresse postale n'est publiée pour ce service.</li>
<li><strong>Adresse de l'éditeur</strong> : aucune adresse personnelle
n'est publiée pour ce service édité à titre non professionnel ; le
contact se fait uniquement via Discord (ci-dessus). L'hébergeur est
identifié ci-dessous.</li>
</ul>

<h2>Hébergement</h2>
<p>Le bot, le site et le dashboard sont hébergés sur un serveur privé
virtuel (VPS) chez {_HEBERGEUR}. La résolution DNS et le relais du
trafic web sont assurés par Cloudflare.</p>

<h2>Objet du service</h2>
<p>BoukiBot est un bot Discord d'économie virtuelle multi-serveurs
(banque, salaires, boutique, jeux, classement), accompagné d'un site de
présentation et d'un dashboard de gestion réservé aux gérants de chaque
serveur. La monnaie du jeu est purement virtuelle, sans valeur
monétaire réelle. L'utilisation du service est régie par les
<a href="/conditions">conditions d'utilisation</a> ; le traitement des
données personnelles est décrit dans la
<a href="/confidentialite">politique de confidentialité</a>.</p>

<h2>Propriété intellectuelle</h2>
<p>Le code, les textes et les éléments graphiques propres à BoukiBot
appartiennent à son éditeur, sauf mention contraire ; toute
reproduction non autorisée est interdite. Discord, son logo et ses
marques appartiennent à Discord Inc. : BoukiBot est un service tiers,
non affilié à Discord et non approuvé par Discord. Les noms, monnaies
et contenus configurés par chaque serveur appartiennent à leurs auteurs
respectifs, qui en sont responsables.</p>

<h2>Données personnelles et cookies</h2>
<p>Voir la <a href="/confidentialite">politique de confidentialité</a>
(responsable du traitement, droits RGPD, identifiants stockés
pseudonymisés par HMAC et logs anonymisés, cookie de session et cookie
de préférence de langue exemptés de consentement, aucun traçage).</p>

<h2>Droit applicable</h2>
<p>Le service et les présentes mentions sont régis par le droit
français.</p>
"""


def _corps_conditions_fr():
    return f"""
<p>Conditions d'utilisation du bot Discord BoukiBot, de son site public
et de son dashboard de gestion. En utilisant le bot sur un serveur, en
l'ajoutant à ton serveur ou en te connectant au dashboard, tu acceptes
ces conditions. Elles complètent les conditions d'utilisation de
Discord, qui s'appliquent à ton compte et à la plateforme et priment
pour tout ce qui concerne Discord lui-même.</p>

<h2>1. Objet du service</h2>
<p>BoukiBot fournit une économie virtuelle par serveur Discord (soldes,
banque, salaires, boutique, inventaires, jeux, classement, modules
activables), un site public de présentation et un dashboard web
permettant aux gérants de chaque serveur de le configurer, et à chaque
membre d'exporter ou supprimer ses propres données. Le service est
fourni gratuitement à titre non professionnel par Bryan Drouet,
particulier établi en France ; contact {_CONTACT_DISCORD}.</p>

<h2>2. Accès</h2>
<ul>
<li>Il faut un compte Discord conforme aux conditions de Discord
(âge minimum inclus).</li>
<li>Ajouter le bot à un serveur suppose d'y avoir les droits
d'administration requis par Discord ; l'administrateur du serveur est
responsable de la configuration du bot sur son serveur et de
l'information de ses membres.</li>
<li>Le dashboard de gestion est réservé, pour chaque serveur, à ses
administrateurs, aux membres ayant la permission « Gérer le serveur »
et au rôle gérant configuré. La section « Mes données » est ouverte à
tout membre connecté, pour ses seules données.</li>
</ul>

<h2>3. Monnaie virtuelle</h2>
<p>La monnaie du jeu, les objets et les soldes sont <strong>purement
virtuels, sans aucune valeur monétaire réelle</strong>. Ils ne peuvent
être ni achetés, ni vendus, ni convertis en argent ou en biens réels,
et ne donnent lieu à <strong>aucun remboursement</strong> ni à aucun
droit de propriété. Les gérants de chaque serveur peuvent ajuster les
soldes de leur serveur ; l'éditeur peut corriger, réinitialiser ou
supprimer des soldes ou objets en cas de bug, d'abus ou d'évolution du
jeu, sans compensation.</p>

<h2>4. Règles d'utilisation et abus</h2>
<p>Il est interdit notamment : d'exploiter un bug ou un contournement
des délais (cooldowns) pour s'enrichir, d'automatiser le jeu (self-bot,
scripts), de spammer les commandes, d'usurper l'identité d'un autre
membre, de publier via le bot un contenu illicite ou contraire aux
conditions de Discord, et de tenter d'accéder aux données ou à la
configuration d'un serveur que tu ne gères pas.</p>
<p>En cas d'abus, des sanctions proportionnées peuvent être appliquées :
correction ou réinitialisation du solde, exclusion du jeu sur un
serveur, blocage de l'accès au dashboard, retrait du bot d'un serveur.
Les gérants de chaque serveur restent responsables de la modération de
leur communauté.</p>

<h2>5. Disponibilité et évolution</h2>
<p>Le service est fourni « en l'état », <strong>sans garantie de
disponibilité ni de continuité</strong> : interruptions, maintenance,
pannes de Discord ou de l'hébergement, perte de données de jeu et
évolutions des fonctionnalités peuvent survenir. L'éditeur peut faire
évoluer, suspendre ou arrêter le service, en s'efforçant d'en informer
les utilisateurs par un moyen adapté quand c'est raisonnablement
possible. Pense à exporter tes données (section « Mes données ») si tu
veux en garder une copie.</p>

<h2>6. Responsabilité</h2>
<p>Dans les limites permises par la loi, l'éditeur n'est pas
responsable des dommages indirects liés à l'utilisation ou à
l'indisponibilité du service, ni de la perte de monnaie ou d'objets
virtuels, ni des contenus publiés par les utilisateurs ou configurés
par les gérants de chaque serveur, ni des interruptions imputables à
Discord, à Cloudflare ou à l'hébergeur. Rien dans ces conditions
n'exclut la responsabilité qui ne peut légalement être exclue
(notamment en cas de faute lourde ou dolosive).</p>

<h2>7. Données personnelles</h2>
<p>Le traitement de tes données est décrit dans la
<a href="/confidentialite">politique de confidentialité</a>, qui fait
partie de ces conditions : données traitées, pseudonymisation des
identifiants stockés par HMAC et logs anonymisés, bases légales,
durées de conservation et exercice de tes droits (commande
<code>/donnees</code> et section « Mes données » du dashboard).</p>

<h2>8. Modifications des conditions</h2>
<p>Ces conditions peuvent évoluer avec le service ; la date en haut de
page indique la dernière mise à jour. Continuer à utiliser le bot après
une modification vaut acceptation des nouvelles conditions ; en cas de
désaccord, tu peux cesser d'utiliser le bot, le retirer de ton serveur
et supprimer tes données.</p>

<h2>9. Droit applicable et litiges</h2>
<p>Ces conditions sont régies par le <strong>droit français</strong>.
En cas de différend, cherche d'abord une solution amiable en contactant
l'éditeur {_CONTACT_DISCORD} ; à défaut, les juridictions françaises
compétentes selon les règles applicables pourront être saisies.</p>
"""


def _corps_legal_catalogue(cle, langue):
    """Corps légal depuis le catalogue (web.legal.corps_*), sinon None.

    Jetons {contact} et {hebergeur} remplacés s'ils sont présents.
    """
    if _i18n is None:
        return None
    try:
        # Même garde que _texte_web : pas de repli français du
        # catalogue pour une page EN (corps EN intégré prioritaire).
        if cle not in _i18n.catalogue(langue):
            return None
        texte = _i18n.traduire(cle, langue)
    except Exception:
        return None
    if not isinstance(texte, str) or not texte or texte == cle:
        return None
    return texte.replace("{contact}", _CONTACT_DISCORD) \
        .replace("{hebergeur}", _HEBERGEUR)


def _corps_confidentialite(langue="fr"):
    return _corps_legal_catalogue("web.legal.corps_confidentialite",
                                  langue) or (
        _corps_confidentialite_en() if langue == "en"
        else _corps_confidentialite_fr())


def _corps_mentions_legales(langue="fr"):
    return _corps_legal_catalogue("web.legal.corps_mentions_legales",
                                  langue) or (
        _corps_mentions_legales_en() if langue == "en"
        else _corps_mentions_legales_fr())


def _corps_conditions(langue="fr"):
    return _corps_legal_catalogue("web.legal.corps_conditions",
                                  langue) or (
        _corps_conditions_en() if langue == "en"
        else _corps_conditions_fr())


def _corps_confidentialite_en():
    return f"""
<p>This policy explains what personal data is processed by the
BoukiBot Discord bot, its public website and its management
dashboard, why, for how long, and how to exercise your rights. It is
written in plain language; references to the GDPR (Regulation (EU)
2016/679) are given where they help.</p>

<h2>1. Data controller and contact</h2>
<p>The data controller is <strong>Bryan Drouet</strong>, an individual
based in France who publishes the bot on a non-professional basis. No
data protection officer is appointed (not required for this service):
for any question about your data or to exercise your rights, contact
him <strong>via Discord (Bryan_Drouet)</strong>. No e-mail or postal
address is published for this service. You can also exercise your
access and erasure rights directly from Discord (the
<code>/donnees</code> command) and from the “My data” section of the
dashboard, without sending a message (see § 7).</p>

<h2>2. Data processed</h2>
<ul>
<li><strong>Discord identity</strong>: your Discord ID, username and,
where applicable, avatar, retrieved when you sign in to the dashboard
through Discord OAuth2 (<code>identify</code> and <code>guilds</code>
scopes: identity and list of your servers). The Discord access token
is only used during sign-in and then forgotten: it is neither stored
nor logged.</li>
<li><strong>Economy data, per server</strong>: for each Discord
server where the bot is present and you play, your balances (cash and
bank) in the server's virtual currency, your item inventory and your
command cooldowns. Each server has its own isolated database: your
data on one server is not mixed with another's.</li>
<li><strong>Server configuration</strong>: settings chosen by each
server's managers (currency, modules, channels and roles designated
by their Discord IDs, etc.) and content published through the bot
(announcements, posts).</li>
<li><strong>Dashboard session</strong>: a random session ID, your
Discord identity, the list of your servers at sign-in time and an
anti-CSRF token, kept server-side for the session (30 rolling days:
each visit extends the session by 30 days, sign-out at any time).</li>
<li><strong>Technical logs</strong>: error and technical event logs
of the bot and website (for example dashboard sign-ins, errors), for
security and debugging. User IDs are anonymised there (replaced by a
fingerprint, see below); your IP address may however appear in the
hosting provider's and DNS relay's technical logs (see § 4).</li>
</ul>
<p><strong>Pseudonymisation of stored data.</strong> In the bot's
databases (economy, inventories, cooldowns), your Discord ID is not
stored in plain text: it is replaced by a fingerprint computed with a
secret key (HMAC), which lets the bot find your data without keeping
your ID as is. Technical logs apply the same principle. This is a
protective measure, not full anonymisation: the data remains personal
data under the GDPR, your rights (§ 7) apply in exactly the same way,
and export and deletion remain possible through your signed-in Discord
account. The dashboard session does contain your Discord identity for
the duration of the sign-in (30 rolling days, see above), and Discord of
course knows your account on its platform.</p>
<p>The game currency is <strong>purely virtual, with no real monetary
value</strong>: it cannot be bought, converted or refunded. There is
no payment, no advertising and no analytics tool on the website or
dashboard. No special-category data within the meaning of Article 9
GDPR is knowingly requested or processed: do not put such information
in your usernames, announcements or posts.</p>

<h2>3. Purposes and legal bases (Article 6 GDPR)</h2>
<ul>
<li><strong>Running the game economy</strong> (balances, inventories,
cooldowns, leaderboard) and each server's configuration: performance
of the service you request by using the bot, under the
<a href="/conditions?lang=en">terms of use</a> (Article 6(1)(b)).</li>
<li><strong>Signing you in to the dashboard</strong> to manage your
server or your data: your consent, given on the Discord authorisation
screen (Article 6(1)(a)), and performance of the requested service
(Article 6(1)(b)). Withdrawing consent (signing out, or revoking the
authorisation in Discord settings) does not affect processing already
carried out.</li>
<li><strong>Security, abuse prevention and debugging</strong>
(technical logs, sessions, manager-rights checks): legitimate
interest in protecting the service and its users
(Article 6(1)(f)).</li>
<li><strong>Answering your rights requests</strong>: compliance with
the controller's legal obligations (Article 6(1)(c)).</li>
</ul>

<h2>4. Recipients</h2>
<p>Your data is not sold, transferred or used for advertising. It is
only accessible to the technical recipients needed to run the
service:</p>
<ul>
<li><strong>Discord</strong>: the platform the bot runs on (commands,
OAuth2 sign-in, avatars and icons served by its CDN). Discord
processes your account data under its own privacy policy, as an
independent controller for its platform.</li>
<li><strong>The server (VPS) hosting provider</strong> running the
bot, website and dashboard, and its technical backups: OVHcloud, 2 rue
Kellermann, 59100 Roubaix, France, tel. 1007 (OVHcloud SAS).</li>
<li><strong>Cloudflare</strong>: DNS resolution and relay (proxy) of
traffic to the website and dashboard, which therefore sees web
requests (IP address, requested URLs).</li>
<li><strong>Each server's managers</strong>: in the dashboard, a
server's administrators and managers see the economy data of
<em>their</em> server's members (balances, inventories), as in the
leaderboard shown by the bot. They have no access to other servers'
data or to your sessions.</li>
</ul>

<h2>5. Transfers outside the European Union</h2>
<p>Discord and Cloudflare are US companies: using the bot and visiting
the website may therefore involve transfers of data outside the
European Union, in particular to the United States, under the
safeguards put in place by those providers (for example standard
contractual clauses or the EU–US Data Privacy Framework, depending on
the provider). By using Discord, you are already subject to its terms
and privacy policy.</p>

<h2>6. Retention periods</h2>
<ul>
<li><strong>Economy data</strong>: kept while your account and the
server are active and the bot is present, so you find your balances
and inventory from one game session to the next. Deletion at any time
on request (see § 7).</li>
<li><strong>Server left by the bot</strong>: that server's data is
purged at the latest <strong>30 days</strong> after the bot is
removed.</li>
<li><strong>Dashboard sessions</strong>: <strong>30 rolling
days</strong> (each visit extends the session by 30 days), then
automatic expiry without a visit (Discord sign-in required again),
or immediate revocation on sign-out. The
temporary OAuth sign-in state expires after 10 minutes.</li>
<li><strong>Technical logs</strong>: <strong>30 days</strong>
max.</li>
<li><strong>Hosting technical backups</strong>: deletions take effect
there when they rotate; they only serve to restore the service after
an incident, not to keep deleted data.</li>
</ul>

<h2>7. Your rights and how to exercise them</h2>
<p>Under Articles 15 to 22 GDPR, you have the following rights over
your data: <strong>access</strong>, <strong>rectification</strong>,
<strong>erasure</strong>, <strong>portability</strong> (receive your
data in a structured format, here JSON), <strong>objection</strong> to
processing based on legitimate interest, and <strong>restriction</strong>
of processing in the cases provided for by the GDPR.</p>
<ul>
<li><strong>Access and portability</strong>: the
<code>/donnees</code> command in Discord, or the “My data” section of
the dashboard (after Discord sign-in) to download a JSON export of
your data, server by server.</li>
<li><strong>Erasure</strong>: same command and same section, with
explicit confirmation. Deletion covers your data on the chosen
server; repeat it for each server if needed. It is final: balances
and inventory on that server are lost.</li>
<li><strong>Rectification, objection, restriction</strong>, or any
request the above tools do not cover (for example a server the bot
has left): contact the controller via Discord (Bryan_Drouet).</li>
</ul>
<p>Your identity is verified through your signed-in Discord account
(it proves the data is yours): no identity document is requested. A
reply is given within one month of the request (Article 12 GDPR),
extendable in the cases provided for by the text, with notice to
you.</p>
<p>If you believe, after contacting us, that your rights are not
respected, you may lodge a complaint with the <strong>CNIL</strong>
(Commission nationale de l'informatique et des libertés), via its
website cnil.fr.</p>

<h2>8. Cookies</h2>
<p>The public website sets no cookie: its language follows your
browser's, or the <code>?lang=</code> parameter in the address if you
use one. It only checks with the dashboard whether your session is
already open, to show “Management panel” instead of “Login”; no
personal data is sent for this. The dashboard sets a preference cookie,
<code>boukibot_langue</code> (your language chosen in My account only,
<code>SameSite=Lax</code>, <code>Secure</code> when the site is on
https, 1 year), the same preference in your browser's local storage,
and a session cookie,
<code>boukibot_session</code>, strictly necessary for sign-in: it
contains a signed session ID, is <code>HttpOnly</code> and
<code>SameSite=Lax</code>, with the <code>Secure</code> attribute when
the dashboard is on https, and expires after 30 days without a visit
(each visit renews it for 30 days). Being strictly
necessary for the service or preference you request, these cookies are
exempt from consent (Article 82 of the French Data Protection Act):
there is therefore no cookie banner. No analytics, advertising or
third-party tracking cookie is used. During sign-in, Discord may set
its own cookies on its domain, under its own policy.</p>

<h2>9. Minors</h2>
<p>The bot is used within Discord and assumes a Discord account that
complies with Discord's <a href="/conditions?lang=en">terms of
use</a>, which set a minimum age depending on the country. The service
is not intended for children below that age. If you are a parent and
believe your child used the bot below the required age, contact the
controller via Discord (Bryan_Drouet) to have their data deleted.</p>

<h2>10. Security</h2>
<p>Measures in place: sessions kept server-side in the bot's volume,
as a fingerprint of the ID (the cookie only contains an
HMAC-SHA256-signed ID), anti-CSRF token on every change, manager
rights re-checked on every request, per-server data isolation,
HMAC pseudonymisation of stored IDs and anonymised logs (§ 2), web
security headers (CSP, nosniff, anti-iframe, HSTS on https), Discord
token not stored, strict input validation and errors without
technical detail. No system is infallible: in the event of a data
breach posing a risk to your rights, the GDPR notification obligations
(Articles 33 and 34) apply.</p>

<h2>11. Changes</h2>
<p>This policy may evolve with the service; the date at the top of the
page shows the last update. In the event of a significant change (new
purpose, new recipient), users will be informed by appropriate means
(website, the bot's Discord server) before it takes effect.</p>
"""


def _corps_mentions_legales_en():
    return f"""
<p>Legal notice for the BoukiBot public website, dashboard and Discord
bot, in accordance with Article 6 of French Law No. 2004-575 of
21 June 2004 on confidence in the digital economy (LCEN).</p>

<h2>Publisher</h2>
<ul>
<li><strong>Publisher and publication director</strong>: Bryan
Drouet, an individual publishing on a non-professional basis, based
in France.</li>
<li><strong>Contact</strong>: via Discord (Bryan_Drouet). No e-mail
or postal address is published for this service.</li>
<li><strong>Publisher's address</strong>: no personal address is
published for this non-professional service; contact is via Discord
only (above). The hosting provider is identified below.</li>
</ul>

<h2>Hosting</h2>
<p>The bot, website and dashboard are hosted on a virtual private
server (VPS) at OVHcloud, 2 rue Kellermann, 59100 Roubaix, France,
tel. 1007 (OVHcloud SAS). DNS resolution and web traffic relay are
provided by Cloudflare.</p>

<h2>Purpose of the service</h2>
<p>BoukiBot is a multi-server Discord virtual-economy bot (bank,
salaries, shop, games, leaderboard), with a presentation website and a
management dashboard reserved for each server's managers. The game
currency is purely virtual, with no real monetary value. Use of the
service is governed by the <a href="/conditions?lang=en">terms of
use</a>; personal data processing is described in the
<a href="/confidentialite?lang=en">privacy policy</a>.</p>

<h2>Intellectual property</h2>
<p>The code, texts and graphic elements specific to BoukiBot belong to
its publisher unless stated otherwise; any unauthorised reproduction
is prohibited. Discord, its logo and trademarks belong to Discord
Inc.: BoukiBot is a third-party service, not affiliated with or
endorsed by Discord. Names, currencies and content configured by each
server belong to their respective authors, who are responsible for
them.</p>

<h2>Personal data and cookies</h2>
<p>See the <a href="/confidentialite?lang=en">privacy policy</a>
(data controller, GDPR rights, HMAC-pseudonymised stored IDs and
anonymised logs, single session cookie and language-preference cookie
exempt from consent, no tracking).</p>

<h2>Applicable law</h2>
<p>The service and this notice are governed by French law.</p>
"""


def _corps_conditions_en():
    return f"""
<p>Terms of use for the BoukiBot Discord bot, its public website and
its management dashboard. By using the bot on a server, adding it to
your server or signing in to the dashboard, you accept these terms.
They supplement Discord's terms of use, which apply to your account
and the platform and prevail for everything concerning Discord
itself.</p>

<h2>1. Purpose of the service</h2>
<p>BoukiBot provides a virtual economy per Discord server (balances,
bank, salaries, shop, inventories, games, leaderboard, switchable
modules), a public presentation website and a web dashboard letting
each server's managers configure it, and each member export or delete
their own data. The service is provided free of charge on a
non-professional basis by Bryan Drouet, an individual based in
France; contact via Discord (Bryan_Drouet).</p>

<h2>2. Access</h2>
<ul>
<li>You need a Discord account that complies with Discord's terms
(minimum age included).</li>
<li>Adding the bot to a server requires the administration rights
Discord demands there; the server administrator is responsible for
the bot's configuration on their server and for informing its
members.</li>
<li>The management dashboard is reserved, for each server, to its
administrators, members with the “Manage server” permission and the
configured manager role. The “My data” section is open to any
signed-in member, for their own data only.</li>
</ul>

<h2>3. Virtual currency</h2>
<p>The game currency, items and balances are <strong>purely virtual,
with no real monetary value</strong>. They cannot be bought, sold or
converted into money or real goods, and give rise to <strong>no
refund</strong> and no property right. Each server's managers may
adjust their server's balances; the publisher may correct, reset or
delete balances or items in the event of a bug, abuse or game changes,
without compensation.</p>

<h2>4. Rules of use and abuse</h2>
<p>In particular, it is prohibited to: exploit a bug or bypass
cooldowns to get rich, automate the game (self-bot, scripts), spam
commands, impersonate another member, publish through the bot any
unlawful content or content contrary to Discord's terms, and attempt
to access the data or configuration of a server you do not manage.</p>
<p>In the event of abuse, proportionate sanctions may be applied:
balance correction or reset, exclusion from the game on a server,
blocking dashboard access, removing the bot from a server. Each
server's managers remain responsible for moderating their
community.</p>

<h2>5. Availability and changes</h2>
<p>The service is provided “as is”, <strong>with no guarantee of
availability or continuity</strong>: interruptions, maintenance,
Discord or hosting outages, loss of game data and feature changes may
occur. The publisher may change, suspend or stop the service,
endeavouring to inform users by appropriate means where reasonably
possible. Consider exporting your data (“My data” section) if you want
to keep a copy.</p>

<h2>6. Liability</h2>
<p>Within the limits permitted by law, the publisher is not liable for
indirect damage connected with using or being unable to use the
service, nor for the loss of virtual currency or items, nor for
content published by users or configured by each server's managers,
nor for interruptions attributable to Discord, Cloudflare or the
hosting provider. Nothing in these terms excludes liability that
cannot legally be excluded (in particular in the event of gross
negligence or wilful misconduct).</p>

<h2>7. Personal data</h2>
<p>Processing of your data is described in the
<a href="/confidentialite?lang=en">privacy policy</a>, which forms
part of these terms: data processed, HMAC pseudonymisation of stored
IDs and anonymised logs, legal bases, retention periods and exercise
of your rights (the <code>/donnees</code> command and the dashboard's
“My data” section).</p>

<h2>8. Changes to the terms</h2>
<p>These terms may evolve with the service; the date at the top of the
page shows the last update. Continuing to use the bot after a change
counts as acceptance of the new terms; if you disagree, you may stop
using the bot, remove it from your server and delete your data.</p>

<h2>9. Applicable law and disputes</h2>
<p>These terms are governed by <strong>French law</strong>. In the
event of a dispute, first seek an amicable solution by contacting the
publisher via Discord (Bryan_Drouet); failing that, the competent
French courts under the applicable rules may be seized.</p>
"""


async def page_confidentialite(request):
    nom_bot, _icone = _nom_bot_et_icone()
    langue = _langue_requete(request, automatique=True)
    return _reponse_html(request, _page_legale_html(
        _texte_web("web.legal.titre_confidentialite", langue),
        _corps_confidentialite(langue), nom_bot, langue, request.path,
        langue_explicite=bool(_code_langue_valide(
            request.query.get("lang"))),
        url_accueil=_url_accueil_public(
            request.app["env"], langue,
            langue_explicite=bool(_code_langue_valide(
                request.query.get("lang"))))),
        memoriser=False)


async def page_mentions_legales(request):
    nom_bot, _icone = _nom_bot_et_icone()
    langue = _langue_requete(request, automatique=True)
    return _reponse_html(request, _page_legale_html(
        _texte_web("web.legal.titre_mentions", langue),
        _corps_mentions_legales(langue), nom_bot, langue, request.path,
        langue_explicite=bool(_code_langue_valide(
            request.query.get("lang"))),
        url_accueil=_url_accueil_public(
            request.app["env"], langue,
            langue_explicite=bool(_code_langue_valide(
                request.query.get("lang"))))),
        memoriser=False)


async def page_conditions(request):
    nom_bot, _icone = _nom_bot_et_icone()
    langue = _langue_requete(request, automatique=True)
    return _reponse_html(request, _page_legale_html(
        _texte_web("web.legal.titre_conditions", langue),
        _corps_conditions(langue), nom_bot, langue, request.path,
        langue_explicite=bool(_code_langue_valide(
            request.query.get("lang"))),
        url_accueil=_url_accueil_public(
            request.app["env"], langue,
            langue_explicite=bool(_code_langue_valide(
                request.query.get("lang"))))),
        memoriser=False)


async def static_legal_css(request):
    return _reponse_statique(request, _CSS_LEGAL, "text/css")


# Système de design unique (public + admin + légal) : mêmes variables,
# composants, motion et règles d'accessibilité partout. Contrastes
# vérifiés WCAG 2.2 AA (texte ≥ 4,5:1, limites ≥ 3:1) :
# texte/fond 17,3 · texte/panneau 16,0 · muet/panneau 9,2 ·
# vert/panneau 8,0 · vert-clair/panneau 10,8 · rouge/panneau 6,4 ·
# sombre/vert 8,7 · erreur/panneau 7,8 · succès/panneau 10,6 ·
# bord-fort/fond 6,0.
_CSS_BASE = r"""
:root {
  color-scheme: dark;
  --fond:#0a100b; --panneau:#111a12; --panneau2:#1a281c;
  --vert:#35c759; --vert-clair:#6fe08a; --vert-survol:#6fe08a;
  --vert-fonce:#2a9d4a; --rouge:#ff6b5e; --rouge-fonce:#e5483c;
  --texte:#f0f4ee; --muet:#aebfae; --sombre:#071008;
  --bord:#2a3d2c; --bord-fort:#6f9a72;
  --erreur:#ff8a7a; --erreur-fond:#331512;
  --succes:#5ee08a; --succes-fond:#12351c;
  --police:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",
    Arial,sans-serif;
  --espace-1:.25rem; --espace-2:.5rem; --espace-3:.75rem;
  --espace-4:1rem; --espace-5:1.25rem; --espace-6:1.5rem;
  --espace-7:2rem; --espace-8:2.5rem; --espace-9:3rem;
  --espace-10:3.5rem;
  --gouttiere:var(--espace-4); --gap-bloc:var(--espace-4);
  --padding-carte:var(--espace-4); --rayon-xs:4px; --rayon-s:8px; --rayon-m:12px; --rayon-l:16px;
  --rayon-rond:999px; --cible:44px;
  --largeur:1080px; --largeur-texte:860px; --largeur-carte:560px;
  --texte-tag:.7rem; --texte-xs:.85rem; --texte-s:.92rem;
  --texte-m:1.125rem; --texte-l:1.25rem;
  --police-mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --blanc:#fff; --bord-vert:color-mix(in srgb,var(--vert) 45%,transparent);
  --bord-vert-doux:color-mix(in srgb,var(--vert) 35%,transparent);
  --panneau-voile:color-mix(in srgb,var(--panneau2) 50%,transparent);
  --ombre:0 10px 30px rgba(0,0,0,.35);
  --transition:160ms ease;
  --scrollbar-epaisseur:.55rem; --menu-z:45;
  --menu-hauteur:min(18rem,60dvh);
  --scrollbar-pouce:color-mix(in srgb,var(--vert-fonce) 75%,transparent);
  --scrollbar-pouce-survol:var(--vert);
}
* { box-sizing:border-box;
  -webkit-tap-highlight-color:transparent; }
h1, h2, h3, h4, p, ul, ol, figure { margin:0; }
[hidden] { display:none !important; }
html { scroll-behavior:smooth; }
/* Défilement fluide uniformisé sur les zones défilantes (sauf saisie). */
.tableau-contenu, .modale-contenu, .selecteur-liste-contenu,
.liste-options-contenu, .panneau-emojis-contenu,
.liste-repli, .onglets-contenu, .rail-contenu,
.selecteur-contenu {
  scroll-behavior:smooth; }
body { margin:0; color:var(--texte); background:var(--fond);
  font-family:var(--police); line-height:1.55; font-size:1rem;
  display:flex; flex-direction:column; min-height:100dvh;
  overflow-x:clip; }
img { max-width:100%; height:auto; }
h1, h2, h3 { overflow-wrap:break-word; }
a { color:var(--vert); text-underline-offset:.15em; }
a:hover { color:var(--rouge); }
code { background:var(--panneau2); border:1px solid var(--bord);
  border-radius:var(--rayon-xs); padding:var(--espace-1) var(--espace-2); color:var(--vert);
  overflow-wrap:anywhere; }
/* Pas d'encart bleu navigateur au clic/tap ; au clavier, anneau vert
   qui suit l'arrondi propre de chaque élément (aucun rayon imposé),
   en fondu fluide à l'apparition comme à la disparition. */
a, button, input, textarea, select, summary, [tabindex] {
  outline:3px solid transparent; outline-offset:2px;
  transition:outline-color var(--transition); }
:focus:not(:focus-visible) { outline-color:transparent; }
:focus-visible { outline-color:var(--vert); }
.visuellement-cache { position:absolute; width:1px; height:1px;
  margin:-1px; padding:0; overflow:hidden; clip:rect(0 0 0 0);
  white-space:nowrap; border:0; }
.lien-evitement { position:absolute; left:var(--espace-4); top:-4rem;
  z-index:20; display:inline-flex; align-items:center; min-height:var(--cible);
  padding:var(--espace-2) var(--espace-4); background:var(--vert); color:var(--sombre);
  font-weight:700; border-radius:0 0 var(--rayon-s) var(--rayon-s);
  transition:top var(--transition); }
.lien-evitement:focus-visible { top:0; color:var(--sombre); }
.barre { position:sticky; top:0; z-index:10; display:flex;
  align-items:center; gap:var(--espace-3) var(--espace-6); flex-wrap:wrap;
  padding:var(--espace-2) var(--gouttiere); background:var(--panneau);
  justify-content:flex-start;
  border-bottom:1px solid var(--bord-vert); }
.marque { display:inline-flex; align-items:center; gap:var(--espace-3);
  min-height:var(--cible); color:var(--vert-clair); font-weight:700; font-size:var(--texte-l);
  text-decoration:none; }
.marque:hover { color:var(--vert-survol); }
.logo { width:42px; height:42px; border-radius:50%; flex:none; }
.barre nav { display:flex; gap:var(--espace-1) var(--espace-2); flex-wrap:wrap; min-width:0;
  justify-content:flex-start; align-items:center; }
.barre nav a { display:inline-flex; align-items:center; min-height:var(--cible);
  padding:0 var(--espace-4); color:var(--texte); text-decoration:none;
  border-radius:var(--rayon-rond); white-space:nowrap;
  transition:color var(--transition), background-color var(--transition),
    outline-color var(--transition); }
.barre nav a:hover { color:var(--vert-clair); background:var(--panneau2); }
.barre nav a[aria-current="page"] { background:var(--vert);
  color:var(--sombre); font-weight:700; }
.liens-legaux { display:flex; flex-wrap:wrap; align-items:center;
  gap:var(--espace-1); }
.liens-legaux a { display:inline-flex; align-items:center;
  min-height:var(--cible); padding:0 var(--espace-4);
  border-radius:var(--rayon-rond); white-space:nowrap;
  color:var(--texte); text-decoration:none; }
.liens-legaux a:hover { background:var(--panneau2);
  color:var(--vert-clair); }
.liens-legaux a[aria-current="page"] { background:var(--vert);
  color:var(--sombre); font-weight:700; }
.langue { display:flex; align-items:center; gap:var(--espace-2);
  width:100%; }
.langue-etiquette { color:var(--muet); font-weight:600; flex:none; }
.langue .liste-deroulante { flex:1; min-width:0; }
@media (min-width:721px) {
  .langue { width:auto; margin-left:auto; }
  [dir="rtl"] .langue { margin-left:0; margin-right:auto; }
  .langue .liste-deroulante { flex:none; min-width:12rem; }
}
[dir="rtl"] .barre nav, [dir="rtl"] .barre .liens-legaux {
  margin-left:0; margin-right:auto; }
[dir="rtl"] .lien-evitement { left:auto; right:var(--espace-4); }
[dir="rtl"] .toast-conteneur { right:auto; left:var(--espace-4); }
[dir="rtl"] th, [dir="rtl"] td, [dir="rtl"] caption { text-align:right; }
.bouton-info { position:fixed; right:var(--espace-4);
  bottom:var(--espace-4); z-index:48; }
[dir="rtl"] .bouton-info { right:auto; left:var(--espace-4); }
.bouton-info summary { width:var(--cible); height:var(--cible);
  display:grid; place-items:center; border-radius:50%;
  background:var(--panneau2); color:var(--vert-clair);
  border:1px solid var(--bord-fort); cursor:pointer;
  list-style:none; box-shadow:var(--ombre); }
.bouton-info summary::-webkit-details-marker { display:none; }
.bouton-info summary:hover {
  border-color:var(--vert); }
.bouton-info-panneau { position:absolute; right:0;
  bottom:calc(var(--cible) + var(--espace-2));
  display:flex; flex-direction:column; gap:var(--espace-1);
  min-width:12rem; max-width:calc(100vw - 2 * var(--espace-4));
  max-height:calc(100dvh - var(--cible) - 2 * var(--espace-4));
  overflow:hidden auto; padding:var(--espace-2);
  background:var(--panneau); border:1px solid var(--bord-fort);
  border-radius:var(--rayon-m); box-shadow:var(--ombre); }
[dir="rtl"] .bouton-info-panneau {
  right:auto; left:0; }
.bouton-info-panneau .liens-legaux { flex-direction:column;
  align-items:stretch; gap:var(--espace-1); }
.bouton-info-panneau .liens-legaux span { display:none; }
.bouton-info-panneau a { display:flex; align-items:center;
  justify-content:flex-start; width:100%; box-sizing:border-box;
  min-height:var(--cible); padding:0 var(--espace-3);
  border-radius:var(--rayon-s); color:var(--texte);
  text-decoration:none; white-space:nowrap; }
.bouton-info-panneau a:hover { background:var(--panneau2);
  color:var(--vert-clair); }
main { flex:1; width:100%; max-width:var(--largeur); margin:0 auto;
  padding:var(--gap-bloc) var(--gouttiere) var(--espace-9);
  overflow-wrap:break-word; }
main:focus { outline:none; }
.carte { background:var(--panneau); border:1px solid var(--bord);
  border-radius:var(--rayon-l); padding:var(--padding-carte);
  display:flex; flex-direction:column; gap:var(--espace-4);
  align-items:stretch; }
.carte.centre { align-items:center; }
.grille { display:grid; gap:var(--gap-bloc);
  grid-template-columns:minmax(0,1fr); }
.grille > * { min-width:0; }
.muet { color:var(--muet); }
/* Modèle texte partout : principal clair, secondaire d'une ligne
   maximum (tronqué proprement plutôt qu'en pavé, même en 390 px). */
.texte-principal { color:var(--texte); font-weight:700;
  line-height:1.25; overflow-wrap:break-word; }
.texte-secondaire { color:var(--muet); font-size:var(--texte-s);
  line-height:1.35; max-width:100%; min-width:0; overflow:hidden;
  text-overflow:ellipsis; white-space:nowrap; }
span.texte-secondaire { display:block; }
.emoji-discord { width:1.25em; height:1.25em; vertical-align:-0.25em; }
.centre { text-align:center; }
button, .bouton { display:inline-flex; align-items:center;
  justify-content:center; gap:var(--espace-2); min-height:var(--cible);
  padding:var(--espace-2) var(--espace-4); background:var(--panneau2); color:var(--texte);
  border:1px solid var(--bord-fort); border-radius:var(--rayon-rond);
  cursor:pointer; font:inherit; font-weight:600; text-decoration:none;
  transition:background-color var(--transition),
    border-color var(--transition), color var(--transition),
    transform var(--transition), outline-color var(--transition); }
button:hover, .bouton:hover { border-color:var(--vert); color:var(--vert); }
button:active, .bouton:active { transform:translateY(1px); }
.bouton.principal, button.principal {
  background:var(--vert);
  color:var(--sombre); border-color:var(--vert); }
.bouton.principal:hover, button.principal:hover {
  background:var(--vert-clair); color:var(--sombre);
  border-color:var(--vert-clair); }
.bouton.secondaire { background:var(--panneau); color:var(--texte);
  border-color:var(--bord-fort); }
.bouton.secondaire:hover { border-color:var(--vert); color:var(--vert); }
button.danger { border-color:var(--erreur); color:var(--erreur);
  background:var(--panneau2); }
button.danger:hover { background:var(--erreur-fond); color:var(--erreur); }
button:disabled, .bouton[aria-disabled="true"] { cursor:not-allowed;
  opacity:.6; transform:none; }
button[aria-busy="true"] { cursor:progress; }
/* Boutons d'action : empilés pleine largeur sur mobile, côte à côte
   sur PC tant que le texte tient, sinon passage à la ligne propre. */
.actions, .actions-ligne, .modeles { display:flex; flex-direction:column;
  align-items:stretch; gap:var(--espace-3); width:100%; margin:0; }
.actions > *, .actions-ligne > *, .modeles > button { width:100%; }
form > button, form > .bouton { width:100%; }
@media (min-width:721px) {
  :root { --gouttiere:var(--espace-6);
    --padding-carte:var(--espace-5); }
  .actions, .actions-ligne, .modeles { flex-direction:row;
    flex-wrap:wrap; align-items:center; width:auto; }
  .actions > *, .actions-ligne > *, .modeles > button {
    width:auto; flex:0 1 auto; max-width:100%; }
  form > button, form > .bouton { width:auto; align-self:flex-start;
    justify-self:start; }
}
form { display:flex; flex-direction:column; gap:var(--espace-4); }
form label { display:flex; flex-direction:column; gap:var(--espace-1); margin:0; color:var(--texte);
  font-weight:600; }
input, textarea { font:inherit; font-size:1rem; color:var(--texte);
  background:var(--fond); border:1px solid var(--bord-fort);
  border-radius:var(--rayon-s); padding:var(--espace-2) var(--espace-3); max-width:100%;
  transition:border-color var(--transition),
    outline-color var(--transition); }
input { min-height:var(--cible); }
form input, form textarea { display:block; width:100%;
  margin:0; font-weight:400; }
textarea { line-height:1.5; resize:vertical; }
::placeholder { color:var(--muet); opacity:1; }
input:hover, textarea:hover { border-color:var(--muet); }
input:focus, textarea:focus { border-color:var(--vert); }
input:user-invalid, textarea:user-invalid,
[aria-invalid="true"] { border-color:var(--erreur);
  box-shadow:inset 0 0 0 1px var(--erreur); }
fieldset { border:1px solid var(--bord); border-radius:var(--rayon-s);
  margin:0; padding:var(--espace-3) var(--espace-4); }
legend { color:var(--texte); font-weight:600; padding:0 var(--espace-2); }
label.case { display:inline-flex; flex-direction:row; align-items:center; gap:var(--espace-2);
  min-height:var(--cible); margin:0 var(--espace-5) 0 0; color:var(--texte);
  font-weight:400; cursor:pointer; }
label.case input { appearance:none; -webkit-appearance:none;
  display:inline-block; width:2.75rem; height:1.5rem; min-height:0;
  margin:0; flex:none; border-radius:var(--rayon-rond); cursor:pointer;
  background:var(--fond); border:1px solid var(--bord-fort);
  position:relative; transition:background-color var(--transition),
    border-color var(--transition), outline-color var(--transition); }
label.case input::after { content:""; position:absolute; top:2px;
  left:2px; width:1.1rem; height:1.1rem; border-radius:50%;
  background:var(--muet); transition:transform var(--transition),
    background-color var(--transition); }
label.case input:checked { background:var(--vert);
  border-color:var(--vert); }
label.case input:checked::after { transform:translateX(1.25rem);
  background:var(--sombre); }
/* Tableau uniforme : mère opaque à bordure intacte, seul le
   contenu fils défile (x et y) et porte le fondu. */
.tableau { background:var(--panneau); border:1px solid var(--bord);
  border-radius:var(--rayon-m); overflow:hidden; }
.tableau-contenu { overflow:auto; -webkit-overflow-scrolling:touch;
  scroll-padding-inline:var(--espace-3);
  scroll-padding-block:var(--espace-2); }
.tableau-contenu table { min-width:min(520px,100%); }
.tableau thead th { position:sticky; top:0; z-index:1;
  background:var(--panneau); }
table { width:100%; border-collapse:collapse; }
caption { text-align:left; }
th, td { text-align:left; padding:var(--espace-2);
  border-bottom:1px solid var(--bord); }
th { color:var(--vert); }
tbody tr { transition:background-color var(--transition); }
tbody tr:hover { background:var(--panneau2); }
.liste { list-style:none; padding:0; margin:0; display:flex;
  flex-direction:column; gap:var(--espace-1); }
.liste li { display:flex; flex-direction:column; gap:var(--espace-3);
  align-items:stretch; padding:var(--espace-2) 0;
  border-bottom:1px solid var(--bord); }
.liste li > button { width:100%; }
@media (min-width:721px) {
  .liste li { flex-direction:row; align-items:center; flex-wrap:wrap; }
  .liste li > button { width:auto; flex:0 1 auto; }
}
.liste .grandit { flex:1; min-width:0; }
.etat-vide, .etat-chargement { color:var(--muet); padding:var(--espace-4);
  border:1px dashed var(--bord-fort); border-radius:var(--rayon-m);
  text-align:center; }
.toast-conteneur { position:fixed; left:var(--espace-4);
  right:var(--espace-4); bottom:calc(var(--espace-4) + 3.5rem);
  z-index:60; display:flex; flex-direction:column;
  gap:var(--espace-3); pointer-events:none; }
.toast { --toast-accent:var(--vert); position:relative;
  display:grid; grid-template-columns:auto 1fr auto;
  align-items:start; gap:var(--espace-3);
  padding:var(--espace-3) var(--espace-3) var(--espace-4);
  border-radius:var(--rayon-m); border:1px solid var(--bord-fort);
  background:var(--panneau2); color:var(--texte);
  box-shadow:var(--ombre); overflow:hidden; pointer-events:auto;
  animation:entree-toast 300ms cubic-bezier(.22,1,.36,1) both; }
.toast.erreur { --toast-accent:var(--erreur); }
.toast.succes { --toast-accent:var(--succes); }
.toast.attention { --toast-accent:#e8b93e; }
.toast-icone { display:inline-flex; align-items:center;
  justify-content:center; width:2.5rem; height:2.5rem; flex:none;
  border-radius:var(--rayon-s); background:var(--toast-accent);
  color:#0a100b; }
.toast-icone svg { width:1.375rem; height:1.375rem; }
.toast-contenu { display:flex; flex-direction:column;
  gap:var(--espace-1); min-width:0; }
.toast-titre { margin:0; font-size:var(--texte-s); font-weight:800;
  text-transform:uppercase; letter-spacing:.04em;
  color:var(--toast-accent); }
.toast { cursor:pointer; outline:2px solid transparent;
  outline-offset:2px; transition:outline-color var(--transition); }
.toast:focus-visible { outline-color:var(--vert); }
.toast-texte { margin:0; font-weight:600; white-space:nowrap;
  overflow:hidden; text-overflow:ellipsis; }
.toast.agrandie .toast-texte { white-space:normal;
  overflow:visible; text-overflow:clip; font-size:1.0625rem;
  line-height:1.55; overflow-wrap:anywhere; }
.toast.agrandie .toast-titre { font-size:var(--texte-m); }
.toast-fermer { flex:none; min-width:var(--cible);
  min-height:var(--cible); padding:var(--espace-2);
  background:transparent; color:var(--muet); }
.toast-progression { position:absolute; left:0; bottom:0;
  height:4px; width:100%; background:var(--toast-accent);
  transform-origin:left center;
  animation:progression-toast linear forwards; }
.toast.en-pause .toast-progression { animation-play-state:paused; }
.toast.sortie { animation:sortie-toast 260ms ease-in both; }
@keyframes progression-toast {
  from { transform:scaleX(1); } to { transform:scaleX(0); } }
@keyframes sortie-toast {
  from { opacity:1; transform:translateY(0); }
  to { opacity:0; transform:translateY(10px); } }
@keyframes apparition {
  from { opacity:0; transform:translateY(6px); }
  to { opacity:1; transform:translateY(0); }
}
@keyframes entree-toast {
  from { opacity:0; transform:translateY(10px); }
  to { opacity:1; transform:translateY(0); }
}


/* Barres de défilement : invisibles au tactile (le geste suffit,
   aucun encombrement permanent sur mobile), fines et dans le thème
   à la souris. Le pouce est arrondi et détaché des bords par une
   bordure transparente ; la piste s'arrête avant les coins arrondis
   des panneaux pour ne jamais les traverser. */
/* Aucune barre visible par défaut, sur aucun élément : mobile et
   tactile n'en montrent jamais, le fondu de débordement signale
   qu'il reste du contenu. Les barres fines du thème ne reviennent
   qu'à la souris sur écran large (bloc ci-dessous). */
*, html, body {
  scrollbar-width:none; -ms-overflow-style:none; }
*::-webkit-scrollbar, html::-webkit-scrollbar,
body::-webkit-scrollbar {
  width:0; height:0; display:none; }
html, textarea, .tableau-contenu, .modale-contenu, .selecteur-liste-contenu,
.liste-options-contenu, .panneau-emojis-contenu, .liste-repli,
  .onglets-contenu, .rail-contenu, .bouton-info-panneau,
.modale-confirmation, .modale-c, .selecteur-contenu {
  overscroll-behavior:contain; }
/* Mobile/tactile : barre fine et discrète, invisible au repos,
   visible seulement pendant le défilement (classe posée par le JS
   partagé), disparition rapide en fondu fluide juste après.
   Jamais de barre permanente. */
html, body, textarea, .tableau-contenu, .modale-contenu, .selecteur-liste-contenu,
.liste-options-contenu, .panneau-emojis-contenu, .liste-repli,
  .onglets-contenu, .rail-contenu, .bouton-info-panneau,
.modale-confirmation, .modale-c, .selecteur-contenu {
  scrollbar-width:thin; scrollbar-color:transparent transparent; }
html::-webkit-scrollbar, body::-webkit-scrollbar,
textarea::-webkit-scrollbar, .tableau-contenu::-webkit-scrollbar, .modale-contenu::-webkit-scrollbar,
.selecteur-liste-contenu::-webkit-scrollbar,
.liste-options-contenu::-webkit-scrollbar,
.panneau-emojis-contenu::-webkit-scrollbar,
.liste-repli::-webkit-scrollbar, .onglets-contenu::-webkit-scrollbar,
.rail-contenu::-webkit-scrollbar,
.bouton-info-panneau::-webkit-scrollbar,
.modale-confirmation::-webkit-scrollbar, .modale-c::-webkit-scrollbar,
.selecteur-contenu::-webkit-scrollbar::-webkit-scrollbar::-webkit-scrollbar {
  width:3px; height:3px; display:block; background:transparent; }
html::-webkit-scrollbar-track, body::-webkit-scrollbar-track,
textarea::-webkit-scrollbar-track,
.tableau-contenu::-webkit-scrollbar-track, .modale-contenu::-webkit-scrollbar-track,
.selecteur-liste-contenu::-webkit-scrollbar-track,
.liste-options-contenu::-webkit-scrollbar-track,
.panneau-emojis-contenu::-webkit-scrollbar-track,
.liste-repli::-webkit-scrollbar-track,
.onglets-contenu::-webkit-scrollbar-track,
.rail-contenu::-webkit-scrollbar-track,
.bouton-info-panneau::-webkit-scrollbar-track,
.modale-confirmation::-webkit-scrollbar-track,
.modale-c::-webkit-scrollbar-track,
.selecteur-contenu::-webkit-scrollbar-track::-webkit-scrollbar-track::-webkit-scrollbar-track { background:transparent; }
html::-webkit-scrollbar-thumb, body::-webkit-scrollbar-thumb,
textarea::-webkit-scrollbar-thumb,
.tableau-contenu::-webkit-scrollbar-thumb, .modale-contenu::-webkit-scrollbar-thumb,
.selecteur-liste-contenu::-webkit-scrollbar-thumb,
.liste-options-contenu::-webkit-scrollbar-thumb,
.panneau-emojis-contenu::-webkit-scrollbar-thumb,
.liste-repli::-webkit-scrollbar-thumb,
.onglets-contenu::-webkit-scrollbar-thumb,
.rail-contenu::-webkit-scrollbar-thumb,
.bouton-info-panneau::-webkit-scrollbar-thumb,
.modale-confirmation::-webkit-scrollbar-thumb,
.modale-c::-webkit-scrollbar-thumb,
.selecteur-contenu::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb {
  background:transparent; border-radius:var(--rayon-rond);
  transition:background-color 350ms ease; }
html.en-defilement, body.en-defilement, textarea.en-defilement,
.tableau-contenu.en-defilement, .modale-contenu.en-defilement,
.selecteur-liste-contenu.en-defilement,
.liste-options-contenu.en-defilement,
.panneau-emojis-contenu.en-defilement, .liste-repli.en-defilement,
.onglets-contenu.en-defilement, .rail-contenu.en-defilement,
.bouton-info-panneau.en-defilement,
.modale-confirmation.en-defilement, .modale-c.en-defilement,
.selecteur-contenu.en-defilement {
  scrollbar-color:var(--scrollbar-pouce) transparent; }
html.en-defilement::-webkit-scrollbar-thumb,
body.en-defilement::-webkit-scrollbar-thumb,
textarea.en-defilement::-webkit-scrollbar-thumb,
.tableau-contenu.en-defilement::-webkit-scrollbar-thumb, .modale-contenu.en-defilement::-webkit-scrollbar-thumb,
.selecteur-liste-contenu.en-defilement::-webkit-scrollbar-thumb,
.liste-options-contenu.en-defilement::-webkit-scrollbar-thumb,
.panneau-emojis-contenu.en-defilement::-webkit-scrollbar-thumb,
.liste-repli.en-defilement::-webkit-scrollbar-thumb,
.onglets-contenu.en-defilement::-webkit-scrollbar-thumb,
.rail-contenu.en-defilement::-webkit-scrollbar-thumb,
.bouton-info-panneau.en-defilement::-webkit-scrollbar-thumb,
.modale-confirmation.en-defilement::-webkit-scrollbar-thumb,
.modale-c.en-defilement::-webkit-scrollbar-thumb,
.selecteur-contenu.en-defilement::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb {
  background:var(--scrollbar-pouce); }
@media (prefers-reduced-motion:reduce) {
  html::-webkit-scrollbar-thumb, body::-webkit-scrollbar-thumb,
  textarea::-webkit-scrollbar-thumb,
  .tableau-contenu::-webkit-scrollbar-thumb, .modale-contenu::-webkit-scrollbar-thumb,
  .selecteur-liste-contenu::-webkit-scrollbar-thumb,
  .liste-options-contenu::-webkit-scrollbar-thumb,
  .panneau-emojis-contenu::-webkit-scrollbar-thumb,
  .liste-repli::-webkit-scrollbar-thumb,
  .onglets-contenu::-webkit-scrollbar-thumb,
  .rail-contenu::-webkit-scrollbar-thumb,
  .bouton-info-panneau::-webkit-scrollbar-thumb,
  .modale-confirmation::-webkit-scrollbar-thumb,
  .modale-c::-webkit-scrollbar-thumb,
  .selecteur-contenu::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb { transition:none; } }
@media (hover:hover) and (pointer:fine) and (min-width:721px) {
  html, body, textarea, .tableau-contenu, .modale-contenu, .selecteur-liste-contenu,
  .liste-options-contenu, .panneau-emojis-contenu, .liste-repli,
    .onglets-contenu, .rail-contenu, .bouton-info-panneau,
  .modale-confirmation, .modale-c {
    scrollbar-width:thin;
    scrollbar-color:var(--scrollbar-pouce) transparent; }
  /* Gouttière réservée : le contenu ne saute pas quand la barre
     apparaît, et reste espacé d'elle. */
  textarea, .selecteur-liste-contenu, .liste-options-contenu,
  .panneau-emojis-contenu, .bouton-info-panneau,
  .modale-confirmation, .modale-c,
  .liste-repli, .onglets-contenu { scrollbar-gutter:stable; }
  html::-webkit-scrollbar, body::-webkit-scrollbar,
  textarea::-webkit-scrollbar,
  .tableau-contenu::-webkit-scrollbar, .modale-contenu::-webkit-scrollbar,
  .selecteur-liste-contenu::-webkit-scrollbar,
  .liste-options-contenu::-webkit-scrollbar,
  .panneau-emojis-contenu::-webkit-scrollbar, .liste-repli::-webkit-scrollbar,
  .onglets-contenu::-webkit-scrollbar,
  .bouton-info-panneau::-webkit-scrollbar,
  .modale-confirmation::-webkit-scrollbar,
  .modale-c::-webkit-scrollbar::-webkit-scrollbar::-webkit-scrollbar,
  .rail-contenu::-webkit-scrollbar {
    width:var(--scrollbar-epaisseur);
    height:var(--scrollbar-epaisseur); display:block; }
  html::-webkit-scrollbar-track, body::-webkit-scrollbar-track,
  textarea::-webkit-scrollbar-track,
  .tableau-contenu::-webkit-scrollbar-track, .modale-contenu::-webkit-scrollbar-track,
  .selecteur-liste-contenu::-webkit-scrollbar-track,
  .liste-options-contenu::-webkit-scrollbar-track,
  .panneau-emojis-contenu::-webkit-scrollbar-track,
  .liste-repli::-webkit-scrollbar-track,
  .onglets-contenu::-webkit-scrollbar-track,
  .bouton-info-panneau::-webkit-scrollbar-track,
  .modale-confirmation::-webkit-scrollbar-track,
  .modale-c::-webkit-scrollbar-track::-webkit-scrollbar-track::-webkit-scrollbar-track,
  .rail-contenu::-webkit-scrollbar-track {
    background:transparent; border-radius:var(--rayon-rond); }
  /* Piste verticale : marge haute/basse = rayon du panneau. */
  textarea::-webkit-scrollbar-track,
  .selecteur-liste-contenu::-webkit-scrollbar-track,
  .liste-options-contenu::-webkit-scrollbar-track,
  .panneau-emojis-contenu::-webkit-scrollbar-track,
  .liste-repli::-webkit-scrollbar-track,
  .bouton-info-panneau::-webkit-scrollbar-track,
  .modale-confirmation::-webkit-scrollbar-track,
  .modale-c::-webkit-scrollbar-track::-webkit-scrollbar-track::-webkit-scrollbar-track,
  .onglets-contenu::-webkit-scrollbar-track {
    margin-block:var(--rayon-m); }
  /* Piste horizontale : marge gauche/droite = rayon du panneau. */
  .tableau-contenu::-webkit-scrollbar-track, .modale-contenu::-webkit-scrollbar-track,
  .rail-contenu::-webkit-scrollbar-track { margin-inline:var(--rayon-l); }
  html::-webkit-scrollbar-thumb, body::-webkit-scrollbar-thumb,
  textarea::-webkit-scrollbar-thumb,
  .tableau-contenu::-webkit-scrollbar-thumb, .modale-contenu::-webkit-scrollbar-thumb,
  .selecteur-liste-contenu::-webkit-scrollbar-thumb,
  .liste-options-contenu::-webkit-scrollbar-thumb,
  .panneau-emojis-contenu::-webkit-scrollbar-thumb,
  .liste-repli::-webkit-scrollbar-thumb,
  .onglets-contenu::-webkit-scrollbar-thumb,
  .bouton-info-panneau::-webkit-scrollbar-thumb,
  .modale-confirmation::-webkit-scrollbar-thumb,
  .modale-c::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb::-webkit-scrollbar-thumb,
  .rail-contenu::-webkit-scrollbar-thumb {
    background:var(--scrollbar-pouce);
    border:2px solid transparent; background-clip:padding-box;
    border-radius:var(--rayon-rond); min-height:2.5rem; min-width:2.5rem; }
  html::-webkit-scrollbar-thumb:hover,
  body::-webkit-scrollbar-thumb:hover,
  textarea::-webkit-scrollbar-thumb:hover,
  .tableau-contenu::-webkit-scrollbar-thumb:hover, .modale-contenu::-webkit-scrollbar-thumb:hover,
  .selecteur-liste-contenu::-webkit-scrollbar-thumb:hover,
  .liste-options-contenu::-webkit-scrollbar-thumb:hover,
  .panneau-emojis-contenu::-webkit-scrollbar-thumb:hover,
  .liste-repli::-webkit-scrollbar-thumb:hover,
  .onglets-contenu::-webkit-scrollbar-thumb:hover,
  .bouton-info-panneau::-webkit-scrollbar-thumb:hover,
  .modale-confirmation::-webkit-scrollbar-thumb:hover,
  .modale-c::-webkit-scrollbar-thumb:hover::-webkit-scrollbar-thumb:hover::-webkit-scrollbar-thumb:hover,
  .rail-contenu::-webkit-scrollbar-thumb:hover {
    background:var(--scrollbar-pouce-survol);
    background-clip:padding-box; }
  html::-webkit-scrollbar-corner, body::-webkit-scrollbar-corner,
  textarea::-webkit-scrollbar-corner,
  .tableau-contenu::-webkit-scrollbar-corner, .modale-contenu::-webkit-scrollbar-corner,
  .selecteur-liste-contenu::-webkit-scrollbar-corner,
  .liste-options-contenu::-webkit-scrollbar-corner,
  .panneau-emojis-contenu::-webkit-scrollbar-corner,
  .liste-repli::-webkit-scrollbar-corner,
  .onglets-contenu::-webkit-scrollbar-corner,
  .bouton-info-panneau::-webkit-scrollbar-corner,
  .modale-confirmation::-webkit-scrollbar-corner,
  .modale-c::-webkit-scrollbar-corner::-webkit-scrollbar-corner::-webkit-scrollbar-corner,
  .rail-contenu::-webkit-scrollbar-corner {
    background:transparent; }
}

/* Fondu de débordement : quand une zone défile et qu'il reste du
   contenu au-delà d'un bord, ce bord s'estompe en transparent
   (mask-image). Le JS partagé pose .fondu-haut/bas/gauche/droite
   selon la position réelle : aucun fondu quand tout tient ou
   quand on est arrivé au bout. Sans JS, aucun masque, le contenu
   reste entièrement lisible. */
@property --f-haut { syntax:"<length>"; inherits:false;
  initial-value:0px; }
@property --f-bas { syntax:"<length>"; inherits:false;
  initial-value:0px; }
@property --f-gauche { syntax:"<length>"; inherits:false;
  initial-value:0px; }
@property --f-droite { syntax:"<length>"; inherits:false;
  initial-value:0px; }
.fondu-debordement {
  --fondu:2rem; --f-haut:0px; --f-bas:0px;
  --f-gauche:0px; --f-droite:0px;
  transition:--f-haut 240ms ease, --f-bas 240ms ease,
    --f-gauche 240ms ease, --f-droite 240ms ease;
  -webkit-mask-image:
    linear-gradient(to bottom, transparent 0,
      #000 var(--f-haut), #000 calc(100% - var(--f-bas)),
      transparent 100%),
    linear-gradient(to right, transparent 0,
      #000 var(--f-gauche), #000 calc(100% - var(--f-droite)),
      transparent 100%);
  -webkit-mask-composite:source-in;
  mask-image:
    linear-gradient(to bottom, transparent 0,
      #000 var(--f-haut), #000 calc(100% - var(--f-bas)),
      transparent 100%),
    linear-gradient(to right, transparent 0,
      #000 var(--f-gauche), #000 calc(100% - var(--f-droite)),
      transparent 100%);
  mask-composite:intersect;
}
.fondu-debordement.fondu-haut { --f-haut:var(--fondu); }
.fondu-debordement.fondu-bas { --f-bas:var(--fondu); }
.fondu-debordement.fondu-gauche { --f-gauche:var(--fondu); }
.fondu-debordement.fondu-droite { --f-droite:var(--fondu); }
@media (forced-colors: active) {
  .fondu-debordement { -webkit-mask-image:none; mask-image:none; }
}
@media (prefers-reduced-motion: reduce) {
  .fondu-debordement { transition:none; }
}

/* Sélecteurs rôles/salons façon panel : recherche, chips, couleurs. */
.champ-selecteur { position:relative; display:flex;
  flex-direction:column; gap:var(--espace-1); min-width:0; }
.champ-selecteur:focus-within, .champ-liste:focus-within { z-index:46; }
.etiquette-selecteur { color:var(--texte); font-weight:600; }
.selecteur { position:relative; display:flex; flex-direction:column;
  gap:var(--espace-1); min-width:0; }
/* Mère opaque, bordure intacte, rien ne dépasse : seul le
   contenu fils défile à l'intérieur et porte le fondu. */
.selecteur-boite { display:flex; min-width:0;
  height:calc(var(--cible) + var(--espace-4));
  overflow:hidden;
  background:var(--fond); border:1px solid var(--bord-fort);
  border-radius:var(--rayon-s); }
.selecteur-boite { outline:3px solid transparent; outline-offset:2px;
  transition:outline-color var(--transition); }
.selecteur-boite:focus-within { outline-color:var(--vert); }
.selecteur-contenu { display:flex; flex-wrap:nowrap;
  gap:var(--espace-2); align-items:center; flex:1; min-width:0;
  overflow-x:auto; overflow-y:hidden;
  scroll-padding-inline:var(--espace-2);
  padding:var(--espace-2); }
.selecteur-recherche { flex:1 0 8rem; min-width:8rem; border:0 !important;
  background:transparent !important; padding:var(--espace-1) !important;
  min-height:calc(var(--cible) - var(--espace-2)) !important; }
.selecteur-recherche:focus-visible { outline:none; }
.chip { display:inline-flex; align-items:center; gap:var(--espace-2);
  flex:none; height:var(--cible); white-space:nowrap;
  padding:0 var(--espace-2) 0 var(--espace-3);
  background:var(--panneau2); border:1px solid var(--bord-vert);
  border-radius:var(--rayon-rond); color:var(--texte);
  font-size:var(--texte-s); font-weight:600; }
.chip.introuvable { border-color:var(--rouge); color:var(--erreur); }
.chip-retirer { min-height:var(--cible); min-width:var(--cible);
  height:var(--cible); width:var(--cible); flex:none; padding:0;
  border:0; background:transparent; color:var(--muet);
  border-radius:var(--rayon-rond); font-weight:800; }
.chip-retirer:hover { color:var(--rouge); }
.pastille-role { width:.8rem; height:.8rem; border-radius:50%; flex:none;
  background:var(--muet); border:1px solid var(--bord-fort); }
.icone-salon { flex:none; color:var(--vert-clair); font-weight:700; }
/* Mère opaque, bordure intacte, overflow hidden : seul le
   contenu fils défile et porte le fondu (jamais la mère, sinon
   le masque rend le panneau transparent et le texte derrière
   transparaît). Même règle pour tous les menus/panneaux. */
.selecteur-liste { position:absolute; z-index:var(--menu-z);
  top:calc(100% + var(--espace-1)); left:0; right:0;
  max-height:var(--menu-hauteur); overflow:hidden; margin:0;
  display:flex; flex-direction:column;
  background:var(--panneau);
  border:1px solid var(--bord-fort); border-radius:var(--rayon-m);
  box-shadow:var(--ombre); }
.selecteur-liste-contenu { flex:1; min-height:0; overflow-y:auto;
  margin:0; padding:var(--espace-2); list-style:none;
  scroll-padding-block:var(--espace-2); }
.selecteur-liste[hidden] { display:none; }
.selecteur-option { display:flex; align-items:center; gap:var(--espace-2);
  height:var(--cible); min-height:var(--cible);
  padding:0 var(--espace-3); border-radius:var(--rayon-s);
  cursor:pointer; white-space:nowrap; overflow-wrap:anywhere; }
.selecteur-option[aria-selected="true"] { background:var(--panneau2);
  color:var(--vert-clair); }
.selecteur-option > span { min-width:0; overflow:hidden;
  text-overflow:ellipsis; white-space:nowrap; }
.selecteur-option .muet { font-size:var(--texte-xs); flex:0 1 auto; }
.selecteur-option .avertissement { flex:none; }
.selecteur-option .avertissement { color:var(--erreur);
  font-size:var(--texte-xs); font-weight:700; }
.selecteur-vide { padding:var(--espace-3); color:var(--muet); }
.selecteur-alerte { color:var(--erreur); font-size:var(--texte-s);
  font-weight:600; }
.alerte-hierarchie { grid-column:1 / -1; padding:var(--espace-3);
  background:var(--erreur-fond); border:1px solid var(--rouge);
  border-radius:var(--rayon-m); color:var(--texte); }
.alerte-hierarchie[hidden] { display:none; }
/* Listes déroulantes maison : bouton + options dans le thème,
   aucun contrôle natif. */
.champ-liste { position:relative; display:flex;
  flex-direction:column; gap:var(--espace-1); min-width:0; }
.liste-deroulante { position:relative; min-width:0; }
.liste-bouton { width:100%; height:var(--cible);
  justify-content:space-between; padding:0 var(--espace-3);
  border-radius:var(--rayon-s); background:var(--fond);
  border-color:var(--bord-fort); font-weight:400; text-align:left; }
.liste-bouton:hover { color:var(--texte); border-color:var(--muet); }
.liste-bouton[aria-expanded="true"] { border-color:var(--vert); }
.liste-bouton:disabled { opacity:.6; }
.liste-valeur { display:flex; align-items:center; gap:var(--espace-2);
  min-width:0; overflow:hidden; text-overflow:ellipsis;
  white-space:nowrap; }
.liste-valeur > span:last-child { overflow:hidden;
  text-overflow:ellipsis; }
.drapeau-langue { flex:none; width:24px; height:16px;
  border-radius:3px; overflow:hidden; color:var(--vert-clair);
  box-shadow:inset 0 0 0 1px rgba(255,255,255,.28); }
.drapeau-langue svg { display:block; width:100%; height:100%; }
/* Automatique : même cadre 24×16 que les drapeaux, globe rétréci
   avec une marge propre, jamais collé au cadre. */
.drapeau-langue-auto { padding:2.5px 5px;
  background:var(--panneau2); }
.liste-fleche { flex:none; color:var(--vert-clair);
  transition:transform var(--transition); }
.liste-bouton[aria-expanded="true"] .liste-fleche {
  transform:rotate(180deg); }
.liste-options { position:absolute; z-index:var(--menu-z);
  top:calc(100% + var(--espace-1)); left:0; right:0;
  max-height:var(--menu-hauteur); overflow:hidden;
  display:flex; flex-direction:column;
  background:var(--panneau); border:1px solid var(--bord-fort);
  border-radius:var(--rayon-m); box-shadow:var(--ombre); }
.liste-options-contenu { flex:1; min-height:0; overflow-y:auto;
  display:flex; flex-direction:column; gap:var(--espace-1);
  padding:var(--espace-2);
  scroll-padding-block:var(--espace-2); }
.liste-options[hidden] { display:none; }
.liste-options.vers-haut, .selecteur-liste.vers-haut {
  top:auto; bottom:calc(100% + var(--espace-1)); }
.liste-option { width:100%; height:var(--cible); min-height:var(--cible);
  padding:0 var(--espace-3); justify-content:space-between;
  border:0; background:transparent; border-radius:var(--rayon-s);
  font-weight:400; text-align:left; }
.liste-option:hover, .liste-option:focus-visible {
  background:var(--panneau2); color:var(--vert-clair); }
.liste-option[aria-selected="true"] { background:var(--panneau2);
  color:var(--vert-clair); font-weight:700; }
.liste-option .liste-coche { visibility:hidden; color:var(--vert);
  font-weight:800; flex:none; }
.liste-option[aria-selected="true"] .liste-coche { visibility:visible; }
.liste-option-texte { display:flex; align-items:center;
  gap:var(--espace-2); min-width:0; overflow-wrap:anywhere; }
/* Sélecteur d'emojis : natifs Discord + personnalisés du serveur. */
.champ-emoji { display:flex; gap:var(--espace-2); align-items:stretch;
  height:var(--cible); }
.champ-emoji input { flex:1; min-width:0; height:var(--cible); }
.bouton-emoji svg { display:block; }
.bouton-emoji { flex:none; width:var(--cible); height:var(--cible);
  padding:0;
  font-size:var(--texte-l); border-radius:var(--rayon-s); }
.apercu-emoji { display:inline-flex; align-items:center;
  justify-content:center; flex:none; width:var(--cible);
  height:var(--cible);
  font-size:var(--texte-l); }
.apercu-emoji img { width:28px; height:28px; object-fit:contain; }
.panneau-emojis { position:fixed; z-index:49;
  width:calc(100vw - 1rem); max-width:72rem;
  max-height:calc(100dvh - 1rem);
  overflow:hidden; display:flex; flex-direction:column;
  background:var(--panneau); border:1px solid var(--bord-fort);
  border-radius:var(--rayon-m); box-shadow:var(--ombre); }
.panneau-emojis-entete { flex:none; padding:var(--espace-3)
  var(--espace-3) var(--espace-2); }
.panneau-emojis-entete input { width:100%; min-height:var(--cible); }
.panneau-emojis-contenu { flex:1; min-height:0; overflow-y:auto;
  overscroll-behavior:contain; display:flex; flex-direction:column;
  gap:var(--espace-3); padding:var(--espace-1) var(--espace-3)
  var(--espace-3); scroll-padding-block:var(--espace-3); }
.panneau-emojis[hidden] { display:none; }
.panneau-emojis h3 { color:var(--muet); font-size:var(--texte-xs);
  text-transform:uppercase; letter-spacing:.04em; }
.grille-emojis { display:grid; gap:var(--espace-1);
  grid-template-columns:repeat(auto-fill,minmax(var(--cible),1fr)); }
.grille-emojis button { height:var(--cible); min-height:var(--cible);
  padding:var(--espace-1); border:0;
  background:transparent; border-radius:var(--rayon-s);
  font-size:1.4rem; }
.grille-emojis button:hover, .grille-emojis button:focus-visible {
  background:var(--panneau2); }
.grille-emojis img { width:28px; height:28px; object-fit:contain;
  display:block; margin:auto; }
/* Confirmation maison (remplace confirm natif). */
.voile-confirmation { position:fixed; inset:0; z-index:50;
  display:flex; align-items:center; justify-content:center;
  padding:var(--espace-4); background:rgba(0,0,0,.6); }
.voile-confirmation[hidden] { display:none; }
.modale-confirmation { width:100%; max-width:28rem;
  max-height:calc(100dvh - 2 * var(--espace-4));
  overflow:hidden auto;
  display:flex; flex-direction:column; gap:var(--espace-4);
  padding:var(--espace-5); background:var(--panneau);
  border:1px solid var(--bord-fort); border-radius:var(--rayon-l);
  box-shadow:var(--ombre); animation:apparition 200ms ease both; }
.modale-confirmation h2 { color:var(--vert-clair);
  font-size:var(--texte-l); }
@media (min-width:721px) {
  .barre { padding:var(--espace-2) var(--espace-6);
    justify-content:flex-start; }
  .barre nav { margin-left:auto; justify-content:flex-start; }
  [dir="rtl"] .barre nav { margin-left:0; margin-right:auto; }
  .grille {
    grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr)); }
  .toast-conteneur { left:auto; bottom:var(--espace-4);
    width:min(24rem,calc(100vw - 2rem)); }
  [dir="rtl"] .toast-conteneur { right:auto; left:var(--espace-4); }
}
@media (prefers-reduced-motion: reduce) {
  html, .tableau-contenu, .modale-contenu, .selecteur-liste-contenu,
  .liste-options-contenu,
  .panneau-emojis-contenu, .liste-repli, .onglets-contenu, .rail-contenu { scroll-behavior:auto; }
  *, *::before, *::after { animation:none !important;
    transition:none !important; }
}
@media (forced-colors: active) {
  button, .bouton, input, textarea, .carte, .toast {
    border:1px solid ButtonText; }
  :focus-visible { outline:3px solid Highlight; }
}
"""

_CSS_LEGAL_SPECIFIQUE = r"""
article { max-width:var(--largeur-texte); margin-inline:auto;
  display:flex; flex-direction:column; gap:var(--espace-4); }
article > * { margin:0; }
.barre { flex-wrap:wrap; gap:var(--espace-2) var(--espace-3);
  padding:var(--espace-2) var(--gouttiere); }
main { padding:var(--gap-bloc) var(--gouttiere) var(--espace-8);
  max-width:calc(var(--largeur-texte) + 2 * var(--gouttiere)); }
article { background:var(--panneau); border:1px solid var(--bord);
  border-radius:var(--rayon-l); padding:var(--padding-carte); }
h1 { color:var(--vert); line-height:1.2; }
h2 { color:var(--vert); margin-top:0; line-height:1.3; }
.maj { color:var(--muet); }
article li + li { margin-top:var(--espace-2); }
@media (min-width:721px) {
  .barre { padding:var(--espace-2) max(var(--gouttiere),
    calc((100% - var(--largeur-texte)) / 2)); }
  main { padding:var(--espace-6) var(--gouttiere) var(--espace-9); }
  article { padding:var(--padding-carte); }
}
@media print {
  body { background:#fff; color:#000; }
  .barre, .bouton-info, .lien-evitement {
    display:none; }
  article { background:#fff; border:none; }
  h1, h2, a, code { color:#000; }
  .maj { color:#333; }
}
"""

_CSS_LEGAL = _CSS_BASE + _CSS_LEGAL_SPECIFIQUE


# Commandes du site public : (commande, slug, description fr, en,
# détail fr, en). Descriptions : clés web.public.commande.<slug> et
# web.public.commande_detail.<slug>, repli (fr, en) intégré.
_COMMANDES_PUBLIQUES = (
    ("/banque solde", "banque_solde", "Ton solde, ou celui d'un membre",
     "Your balance, or a member's",
     "Cash, banque et total en un coup d'œil.", "Cash, bank and total at a glance."),
    ("/banque deposer", "banque_deposer",
     "Déposer ton cash à la banque", "Deposit your cash in the bank",
     "Mets ton cash à l'abri à la banque.", "Keep your cash safe in the bank."),
    ("/banque retirer", "banque_retirer",
     "Retirer de l'argent de ta banque",
     "Withdraw money from your bank",
     "Reprends du cash depuis ta banque.", "Take cash back out of your bank."),
    ("/banque donner", "banque_donner",
     "Donner de l'argent à un membre", "Give money to a member",
     "Envoie de l'argent à un autre membre.", "Send money to another member."),
    ("/banque stats", "banque_stats",
     "Statistiques économiques du serveur",
     "Server economy statistics",
     "Masse monétaire et membres du serveur.", "Server money supply and members."),
    ("/work", "work", "Travailler et gagner de l'argent",
     "Work and earn money",
     "Petit gain régulier, avec délai entre deux.", "Small regular gain, with a cooldown."),
    ("/adventure", "adventure",
     "Aventure : gain ou mésaventure",
     "Adventure: gain or mishap",
     "Récompense ou mésaventure, au hasard.", "Reward or mishap, at random."),
    ("/salaire recolter", "salaire_recolter",
     "Récolter le salaire de tes rôles",
     "Collect your roles' salary",
     "Un salaire par rôle, une fois par jour.", "One salary per role, once a day."),
    ("/salaire roles", "salaire_roles",
     "Les rôles à salaire du serveur", "The server's salary roles",
     "Montants et rôles concernés.", "Amounts and roles concerned."),
    ("/boutique catalogue", "boutique_catalogue",
     "La boutique du serveur", "The server shop",
     "Items, prix et stock du serveur.", "Server items, prices and stock."),
    ("/boutique acheter", "boutique_acheter",
     "Acheter un item", "Buy an item",
     "Payé en cash, ajouté à ton inventaire.", "Paid in cash, added to your inventory."),
    ("/boutique utiliser", "boutique_utiliser",
     "Utiliser un item de ton inventaire",
     "Use an item from your inventory",
     "Active l'effet d'un item possédé.", "Activate an owned item's effect."),
    ("/boutique inventaire", "boutique_inventaire",
     "Ton inventaire, ou celui d'un membre",
     "Your inventory, or a member's",
     "Tes items et leurs quantités.", "Your items and their quantities."),
    ("/boutique donner", "boutique_donner",
     "Donner un de tes items à un membre",
     "Give one of your items to a member",
     "Transfère un item à un autre membre.", "Transfer an item to another member."),
    ("/leaderboard", "leaderboard",
     "Classement des fortunes du serveur",
     "Server wealth leaderboard",
     "Les plus grosses fortunes en premier.", "Biggest fortunes first."),
    ("/blackjack", "blackjack", "Blackjack contre le croupier",
     "Blackjack against the dealer",
     "Mise de 5 à 100, proche de 21.", "Bet 5 to 100, get close to 21."),
    ("/roulette", "roulette", "Mise sur une case ou une couleur",
     "Bet on a number or a colour",
     "Mise de 5 à 100, numéro ou couleur.", "Bet 5 to 100 on a number or colour."),
    ("/crime", "crime", "Commettre un crime (rôle mafieux)",
     "Commit a crime (mafia role)",
     "Gain possible, perte plafonnée si raté.", "Possible gain, capped loss if it fails."),
    ("/rob", "rob", "Voler un membre (rôle mafieux)",
     "Rob a member (mafia role)",
     "Vole une partie du cash d'un membre.", "Steal part of a member's cash."),
    ("/slut", "slut", "Travail de nuit (rôle mafieux)",
     "Night work (mafia role)",
     "Gain ou perte, plafonnés des deux côtés.", "Gain or loss, capped both ways."),
    ("/config serveur", "config_serveur",
     "Mode, monnaie, rôles, salons",
     "Mode, currency, roles, channels",
     "Réglages principaux du serveur, gérants.", "Main server settings, managers."),
    ("/config modules", "config_modules",
     "Activer ou désactiver les modules",
     "Enable or disable modules",
     "Boutique, jeux, salaires, posts…", "Shop, games, salaries, posts…"),
    ("/config personnaliser", "config_personnaliser",
     "Nom, photo et description du bot",
     "Bot name, picture and description",
     "L'identité du bot sur ton serveur.", "The bot's identity on your server."),
    ("/config presence", "config_presence",
     "Textes « joue à » du bot", "Bot “playing” texts",
     "Statut affiché du bot, gérants.", "Bot displayed status, managers."),
    ("/admin monnaie", "admin_monnaie",
     "Nom, emoji et pluriel de la monnaie",
     "Currency name, emoji and plural",
     "Le nom de ta monnaie partout.", "Your currency name everywhere."),
    ("/admin apercu", "admin_apercu",
     "Aperçu démo générique (gérants)",
     "Generic demo preview (managers)",
     "Exemple générique, sans effet réel.", "Generic example, no real effect."),
    ("/annonce maintenance", "annonce_maintenance",
     "Annonces du bot (gérants)", "Bot announcements (managers)",
     "Prévient les membres, gérants uniquement.", "Warn members, managers only."),
    ("/post publier", "post_publier", "Créer un post RP/HRP",
     "Create an RP/OOC post",
     "Post propre dans le salon prévu.", "Clean post in the dedicated channel."),
    ("/help", "help",
     "Aide et commandes par catégorie",
     "Help and commands by category",
     "Toutes les commandes, par catégorie.", "Every command, by category."),
    ("/ping", "ping", "Latence du bot", "Bot latency",
     "Temps de réponse du bot en millisecondes.", "Bot response time in milliseconds."),
    ("/statuts", "statuts", "État du bot et de ses shards",
     "Bot and shard status",
     "Serveurs, shards et latence en direct.", "Servers, shards and live latency."),
    ("/donnees exporter", "donnees_exporter",
     "Exporter tes données personnelles",
     "Export your personal data",
     "Tes données en fichier JSON, en privé.", "Your data as a JSON file, privately."),
    ("/donnees supprimer", "donnees_supprimer",
     "Supprimer tes données personnelles",
     "Delete your personal data",
     "Efface tes données, avec confirmation.", "Erases your data, with confirmation."),
    )


def _page_publique_html(nom_bot, icone, url_invitation, url_admin,
                        langue="fr", chemin="/", langue_explicite=False,
                        stats_github=None, url_accueil=None):
    nom = html.escape(nom_bot)
    img = (f'<img class="logo" src="{html.escape(icone, quote=True)}" '
           f'alt="" width="42" height="42" decoding="async">') if icone else ""
    invitation = html.escape(url_invitation, quote=True)
    admin = html.escape(_avec_langue(url_admin, langue,
                                     toujours=langue_explicite),
                        quote=True)
    t = lambda cle, **v: _t_html(cle, langue, **v)  # noqa: E731
    brut = lambda cle, **v: _texte_web(cle, langue, **v)  # noqa: E731
    commandes = _COMMANDES_PUBLIQUES
    copier = _t_html("web.public.copier", langue)
    # Chaque commande est un bouton : au clic, modal avec description
    # (principale + détail d'une ligne) ; le bouton ⧉ copie directement.
    liste_commandes = "".join(
        f'<li><button type="button"><code>{commande}</code><span>'
        f'{_t_html("web.public.commande." + slug, langue, (fr, en))}'
        f'</span></button><button type="button" class="bouton-copier" '
        f'data-copier="{commande}">⧉</button></li>'
        for commande, slug, fr, en, _dfr, _den in commandes)
    # Widget GitHub : compteur seulement si le cache serveur a des
    # valeurs ; sinon lien et nom du dépôt seuls (repli propre).
    compteur_github = ""
    aria_github = ""
    if stats_github is not None:
        stars, forks = stats_github
        formater = lambda n: f"{n:,}".replace(",", " ")  # noqa: E731
        compteur_github = (
            f' · <span class="etoile" aria-hidden="true">★</span> '
            f'{formater(stars)} · ⑂ {formater(forks)}')
        aria_github = ' aria-label="{}"'.format(_t_html(
            "web.public.opensource_compteur", langue,
            stars=formater(stars), forks=formater(forks)))
    pied = _pied_de_page_html(nom, langue=langue, chemin=chemin,
                              langue_explicite=langue_explicite)
    return f"""<!doctype html>
<html {_attributs_html(langue)}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0a100b">
<meta name="panel" content="{t('web.commun.panel_gestion')}">
<meta name="description" content="{t('web.public.meta_description', nom=nom)}">
<title>{nom} — {t('web.public.titre')}</title>
<link rel="preload" as="style" href="{_asset('/static/public.css', _CSS_PUBLIC)}">
<link rel="stylesheet" href="{_asset('/static/public.css', _CSS_PUBLIC)}">
<script src="{_asset('/static/langue.js', _JS_LANGUE)}" defer></script>
<script src="{_asset('/static/public.js', _JS_PUBLIC)}" defer></script>
</head>
<body>
<a class="lien-evitement" href="#contenu">{t('web.commun.aller_contenu')}</a>
<header class="barre">
  <a class="marque" href="{html.escape(url_accueil or _url_accueil_public(langue=langue, langue_explicite=langue_explicite), quote=True)}">{img}<span>{nom}</span></a>
  {_bouton_gerants(admin, langue)}
</header>
<main id="contenu" tabindex="-1">
  <section class="hero" aria-labelledby="titre-hero">
    <h1 class="texte-principal" id="titre-hero">{brut('web.public.hero_titre')}</h1>
    <p class="accroche texte-secondaire">{t('web.public.hero_accroche')}</p>
    <p class="actions">
      <a class="bouton principal" href="{invitation}">{t('web.public.ajouter_serveur')}</a>
      <a class="bouton secondaire" href="{admin}" data-panel>{t('web.commun.espace_gerants')}</a>
    </p>
  </section>

  <section id="open-source" class="section github" aria-labelledby="titre-open-source">
    <h2 class="texte-principal" id="titre-open-source">{t('web.public.opensource_titre')}</h2>
    <p class="texte-secondaire">{t('web.public.opensource_texte')}</p>
    <p class="actions"><a class="bouton principal" href="{_DEPOT_GITHUB_URL}" rel="noopener">{t('web.public.opensource_star')}</a><span class="github-compteur"{aria_github}>BryanDrouet/BoukiBot{compteur_github}</span></p>
  </section>

  <section id="commandes" class="section" aria-labelledby="titre-commandes">
    <h2 class="texte-principal" id="titre-commandes">{t('web.commun.commandes')}</h2>
    <p class="muet texte-secondaire">{brut('web.public.commandes_intro')}</p>
    <label class="visuellement-cache" for="saisie-commande">{t('web.public.sim_label')}</label>
    <input class="recherche-commandes" id="saisie-commande" type="search"
           autocomplete="off" autocapitalize="off" spellcheck="false"
           placeholder="{t('web.public.sim_placeholder')}">
    <ul class="liste-repli" id="liste-commandes" data-l="{t('web.public.copier')}">
      {liste_commandes}
    </ul>
    <p class="muet texte-secondaire" id="commandes-aucune" hidden>{t('web.public.sim_aucune')}</p>
    <p class="visuellement-cache" id="copie-retour" role="status"
       data-copie="{t('web.public.copie')}"
       data-echec="{t('web.public.copie_echec')}"></p>
  </section>
</main>
<div id="mc" class="voile-c" hidden><div class="modale-c" role="dialog" aria-modal="true" aria-labelledby="mc-nom" aria-describedby="mc-desc">
<button type="button" class="mc-fermer" data-fermer aria-label="{t('web.public.fermer')}">×</button>
<h2 class="texte-principal"><code id="mc-nom"></code></h2>
<p class="texte-principal" id="mc-desc"></p>
<p class="texte-secondaire" id="mc-detail"></p>
<p class="mc-exemple"><span class="texte-secondaire">{t('web.public.exemple')}</span> <code id="mc-ex"></code></p>
<p class="actions"><button type="button" class="bouton principal" id="mc-copier" data-copier="">{t('web.public.copier')}</button></p>
</div></div>
{pied}
</body>
</html>
"""


def _graphique_latence_html(points, langue="fr"):
    """Mini-graphique SVG inline de la latence 24 h, sans bibliothèque."""
    titre = _t_html("web.statut.latence_24h", langue)
    if len(points) < 2:
        vide = _t_html("web.statut.latence_vide", langue)
        return (f'<h2 class="texte-principal">{titre}</h2><div class="statut-carte">'
                f'<p class="texte-secondaire">{vide}</p></div>')
    resume = statut_bot.resume_historique(points)
    # Pleine largeur de la carte : marge horizontale quasi nulle (juste
    # l'épaisseur du trait), marges égales via le padding de la carte.
    largeur, hauteur, marge_x, marge_y = 720, 180, 3, 10
    t_min, t_max = points[0]["t"], points[-1]["t"]
    ms_max = max(resume["max"], 1)
    def x(t):
        if t_max == t_min:
            return largeur / 2
        return marge_x + (t - t_min) / (t_max - t_min) * (largeur - 2 * marge_x)
    def y(ms):
        return hauteur - marge_y - ms / ms_max * (hauteur - 2 * marge_y)
    coords = " ".join(f"{x(p['t']):.1f},{y(p['ms']):.1f}" for p in points)
    aire = (f"{x(points[0]['t']):.1f},{hauteur - marge_y} " + coords +
            f" {x(points[-1]['t']):.1f},{hauteur - marge_y}")
    texte_resume = _t_html("web.statut.latence_resume", langue,
                           min=resume["min"], moy=resume["moy"],
                           max=resume["max"])
    aide = _t_html("web.statut.latence_aide", langue)
    donnees = html.escape(
        json.dumps([[round(p["t"]), p["ms"]] for p in points],
                   separators=(",", ":")), quote=True)
    return (
        f'<h2 class="texte-principal">{titre}</h2>'
        f'<div class="statut-carte statut-carte-graphique">'
        f'<figure class="graphique-latence" tabindex="0" '
        f'data-points="{donnees}" '
        f'aria-label="{html.escape(texte_resume + ". " + aide, quote=True)}">'
        f'<svg class="statut-graphique" viewBox="0 0 {largeur} {hauteur}" '
        f'preserveAspectRatio="none" aria-hidden="true">'
        f'<line class="axe" x1="{marge_x}" y1="{hauteur - marge_y}" '
        f'x2="{largeur - marge_x}" y2="{hauteur - marge_y}"></line>'
        f'<polygon class="aire" points="{aire}"></polygon>'
        f'<polyline class="ligne" points="{coords}"></polyline>'
        f'<line class="curseur-ligne" x1="0" y1="{marge_y}" x2="0" '
        f'y2="{hauteur - marge_y}" hidden></line>'
        f'<circle class="curseur-point" r="5" cx="0" cy="0" hidden></circle>'
        f'</svg>'
        f'<div class="graphique-infobulle" aria-live="polite" hidden></div>'
        f'</figure>'
        f'<p class="texte-secondaire">{texte_resume}</p>'
        f'<p class="texte-secondaire">{aide}</p></div>')


def _page_statut_html(nom_bot, icone, etat, url_admin, langue="fr",
                      chemin="/statut", langue_explicite=False,
                      url_accueil=None):
    nom = html.escape(nom_bot)
    img = (f'<img class="logo" src="{html.escape(icone, quote=True)}" '
           f'alt="" width="42" height="42" decoding="async">') if icone else ""
    admin = html.escape(_avec_langue(url_admin, langue,
                                     toujours=langue_explicite),
                        quote=True)
    t = lambda cle, **v: _t_html(cle, langue, **v)  # noqa: E731
    pied = _pied_de_page_html(nom, langue=langue, chemin=chemin,
                              langue_explicite=langue_explicite)
    partiel = "" if etat["etat"] == "en ligne" else " partiel"
    etats = {"en ligne": "web.statut.en_ligne",
             "partiellement en ligne": "web.statut.partiellement",
             "démarrage": "web.statut.demarrage"}
    etat_texte = _texte_web(etats[etat["etat"]], langue) \
        if etat["etat"] in etats else etat["etat"]
    lignes = []
    for shard in etat["shards"]:
        latence = (f"{shard['latence_ms']} ms"
                   if shard["latence_ms"] is not None else "—")
        etat_shard = _texte_web(
            "web.statut.connecte" if shard["connecte"]
            else "web.statut.deconnecte", langue)
        lignes.append(
            f'<div class="statut-carte"><p class="texte-principal">Shard {shard["id"]}</p>'
            f'<p class="valeur">{latence}</p>'
            f'<p class="texte-secondaire">{html.escape(etat_shard)}</p></div>')
    graphique = _graphique_latence_html(
        etat.get("historique_latence") or [], langue)
    version = (f'<div class="statut-carte"><p class="texte-principal">{t("web.statut.version")}</p>'
               f'<p class="valeur">{html.escape(etat["commit"])}</p></div>'
               if etat["commit"] else "")
    if langue == "en":
        verifie = etat["verifie_utc"].strftime("%d %B %Y, %H:%M UTC")
    else:
        verifie = etat["verifie_utc"].strftime("%d/%m/%Y à %H:%M UTC")
    try:
        duree = statut_bot.formater_duree(etat["uptime_secondes"], langue)
    except TypeError:  # ancienne signature sans langue
        duree = statut_bot.formater_duree(etat["uptime_secondes"])
    return f"""<!doctype html>
<html {_attributs_html(langue)}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0a100b">
<meta name="panel" content="{t('web.commun.panel_gestion')}">
<meta name="description" content="{t('web.statut.meta_description', nom=nom)}">
<title>{t('web.commun.statut')} — {nom}</title>
<link rel="preload" as="style" href="{_asset('/static/public.css', _CSS_PUBLIC)}">
<link rel="stylesheet" href="{_asset('/static/public.css', _CSS_PUBLIC)}">
<script src="{_asset('/static/langue.js', _JS_LANGUE)}" defer></script>
<script src="{_asset('/static/public.js', _JS_PUBLIC)}" defer></script>
</head>
<body>
<a class="lien-evitement" href="#contenu">{t('web.commun.aller_contenu')}</a>
<header class="barre">
  <a class="marque" href="{html.escape(url_accueil or _url_accueil_public(langue=langue, langue_explicite=langue_explicite), quote=True)}">{img}<span>{nom}</span></a>
  {_bouton_gerants(admin, langue)}
</header>
<main id="contenu" tabindex="-1">
  <section class="hero" aria-labelledby="titre-statut">
    <h1 class="texte-principal" id="titre-statut">{t('web.commun.statut')}</h1>
    <p class="statut-etat{partiel}"><span class="point" aria-hidden="true"></span>{_t_html('web.statut.phrase_etat', langue, nom=nom, etat=etat_texte)}</p>
    <div class="statut-grille">
      <div class="statut-carte"><p class="texte-principal">{t('web.statut.serveurs')}</p>
        <p class="valeur">{etat["serveurs"]}</p></div>
      <div class="statut-carte"><p class="texte-principal">Shards</p>
        <p class="valeur">{etat["shards_connectes"]}/{etat["nb_shards"]}</p></div>
      <div class="statut-carte"><p class="texte-principal">{t('web.statut.en_ligne_depuis')}</p>
        <p class="valeur">{html.escape(duree)}</p></div>
      {version}
    </div>
    <h2 class="texte-principal">Shards</h2>
    <div class="statut-grille">{''.join(lignes)}</div>
    {graphique}
    <p class="muet texte-secondaire">{_texte_web('web.statut.verifie', langue, date=verifie)}</p>
  </section>
</main>
{pied}
</body>
</html>
"""


_CSS_PUBLIC_SPECIFIQUE = r"""
/* Même langage que le dashboard : cartes arrondies, rien de brut
   ni de pleine largeur collé aux bords, surtout sur mobile.
   En-tête simple : marque à gauche, bouton « Connexion »
   style connexion à droite, bordure verte accueillante (jamais
   rouge), secondaire face au bouton principal du héros. */
.barre .bouton-gerants { margin-left:auto; flex:none;
  border-color:var(--bord-vert); color:var(--vert-clair);
  white-space:nowrap; }
[dir="rtl"] .barre .bouton-gerants { margin-left:0; margin-right:auto; }
.barre .bouton-gerants:hover { border-color:var(--vert);
  background:var(--succes-fond); color:var(--vert-clair); }
.barre .bouton-gerants svg { flex:none; }
.barre .deconnexion { flex:none; padding:0 var(--espace-3);
  background:var(--panneau); border-color:var(--bord);
  color:var(--muet); }
.barre .deconnexion:hover { border-color:var(--rouge);
  color:var(--rouge); }
.barre .deconnexion[hidden] { display:none; }
.barre .deconnexion svg { width:20px; height:20px; }
main { padding:var(--gap-bloc) var(--gouttiere) var(--espace-8);
  display:flex; flex-direction:column; gap:var(--gap-bloc); }
.hero { padding:var(--padding-carte);
  display:flex; flex-direction:column; gap:var(--espace-4);
  align-items:flex-start; background:var(--panneau);
  border:1px solid var(--bord); border-radius:var(--rayon-l); }
.hero .actions { width:100%; }
.hero h1 { font-size:clamp(1.9rem,5vw,2.9rem); line-height:1.12;
  margin:0; }
.hero .accent { color:var(--vert-clair); }
.hero > * { max-width:100%; min-width:0; }
.accroche { color:var(--muet); font-size:var(--texte-s);
  width:100%; max-width:42rem;
  margin:0; }
.actions .bouton { padding:var(--espace-3) var(--espace-6); }
.statut-etat { display:flex; align-items:center; gap:var(--espace-2);
  font-size:var(--texte-l); font-weight:700; margin:0; min-width:0;
  overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.statut-etat .point { flex:none; width:.7rem; height:.7rem;
  border-radius:50%; background:var(--vert); }
.statut-etat.partiel .point { background:var(--rouge); }
.statut-grille { display:grid; gap:var(--gap-bloc);
  grid-template-columns:minmax(0,1fr);
  margin:0; width:100%; }
.statut-carte { background:var(--fond); border:1px solid var(--bord);
  border-radius:var(--rayon-l); padding:var(--padding-carte);
  display:flex; flex-direction:column; gap:var(--espace-1); }
.statut-carte p { margin:0; color:var(--muet); }
.statut-carte .texte-principal { color:var(--texte); }
.statut-carte .valeur { color:var(--texte); font-size:1.5rem;
  font-weight:700; }
/* Open source / GitHub : bordure et bouton verts, étoile rouge en
   accent, compteur en pastille ; empilé pleine largeur sur mobile. */
.section.github { border-color:var(--bord-vert); }
.github-compteur { display:inline-flex; align-items:center;
  justify-content:center; gap:var(--espace-2); min-height:var(--cible);
  padding:var(--espace-2) var(--espace-4); background:var(--panneau2);
  border:1px solid var(--bord); border-radius:var(--rayon-rond);
  color:var(--muet); font-weight:700; white-space:nowrap;
  overflow:hidden; text-overflow:ellipsis; }
.github-compteur .etoile { color:var(--rouge); }
.section { padding:var(--padding-carte);
  scroll-margin-top:var(--espace-10);
  display:flex; flex-direction:column; gap:var(--espace-4);
  background:var(--panneau); border:1px solid var(--bord);
  border-radius:var(--rayon-l); }
.section h2 { margin:0; font-size:clamp(1.4rem,3vw,1.8rem); }
.recherche-commandes { width:100%; min-height:var(--cible);
  background:var(--panneau2); border:1px solid var(--bord);
  border-radius:var(--rayon-rond); padding:var(--espace-2) var(--espace-4); }
.liste-repli { list-style:none; margin:0; padding:0;
  display:grid; gap:var(--espace-2); max-height:22rem; overflow-y:auto;
  overscroll-behavior:contain; scroll-padding-block:var(--espace-2); }
.liste-repli li[hidden] { display:none; }
.liste-repli li { display:grid; gap:var(--espace-3);
  grid-template-columns:auto minmax(0,1fr) auto; align-items:center;
  padding:var(--espace-3); background:var(--panneau);
  border:1px solid var(--bord); border-radius:var(--rayon-l); }
.liste-repli code { white-space:nowrap; }
.liste-repli span { color:var(--muet); font-size:var(--texte-s);
  min-width:0; overflow:hidden; text-overflow:ellipsis;
  white-space:nowrap; }
.bouton-copier { margin-left:auto; flex:none; min-width:var(--cible);
  min-height:var(--cible); display:inline-flex; align-items:center;
  justify-content:center; background:var(--panneau2);
  border:1px solid var(--bord); border-radius:var(--rayon-l);
  color:var(--vert-clair); cursor:pointer; font-size:var(--texte-m); }
.bouton-copier:hover, .bouton-copier:focus-visible {
  border-color:var(--vert); background:var(--succes-fond); }
.bouton-copier.copie-ok { color:var(--vert); border-color:var(--vert); }
[dir="rtl"] .bouton-copier { margin-left:0; margin-right:auto; }

/* Commandes cliquables : les lignes de la liste ouvrent la modal
   de description. */
.liste-repli li { grid-template-columns:minmax(0,1fr) auto; }
.liste-repli li > button:first-child { display:grid;
  grid-template-columns:auto minmax(0,1fr); gap:var(--espace-3);
  align-items:center; justify-content:start; text-align:left;
  background:transparent; border:0; padding:0;
  border-radius:var(--rayon-l); min-width:0; }
.liste-repli li > button:first-child:hover span,
.liste-repli li > button:first-child:focus-visible span {
  color:var(--texte); }
.liste-repli li > button:first-child:hover code,
.liste-repli li > button:first-child:focus-visible code {
  border-color:var(--vert); }
/* Modal commande : voile + carte, fondu fluide à l'ouverture et à la
   fermeture (coupé en animations réduites par la base). */
.voile-c { position:fixed; inset:0; z-index:60; display:flex;
  align-items:center; justify-content:center;
  padding:var(--espace-4); background:rgb(0 0 0 / .6);
  opacity:0; transition:opacity 200ms ease; }
.voile-c[hidden] { display:none; }
.voile-c.visible { opacity:1; }
.modale-c { position:relative; width:100%; max-width:28rem; min-width:0;
  max-height:calc(100dvh - 2 * var(--espace-4));
  overflow:hidden auto;
  display:flex; flex-direction:column; gap:var(--espace-3);
  padding:var(--espace-5); background:var(--panneau);
  border:1px solid var(--bord-fort); border-radius:var(--rayon-l);
  box-shadow:var(--ombre); opacity:0;
  transform:translateY(var(--espace-2)) scale(.98);
  transition:opacity 200ms ease, transform 200ms ease; }
.voile-c.visible .modale-c { opacity:1; transform:none; }
.modale-c h2 { margin:0; padding-right:var(--cible); }
.modale-c p { margin:0; }
.mc-fermer { position:absolute; top:var(--espace-2);
  right:var(--espace-2); width:var(--cible); min-width:var(--cible);
  padding:0; font-size:var(--texte-l); line-height:1;
  background:var(--panneau2); }
[dir="rtl"] .mc-fermer { right:auto; left:var(--espace-2); }
.mc-fermer:hover { border-color:var(--rouge); color:var(--rouge); }
.mc-exemple { display:flex; flex-wrap:wrap; align-items:center;
  gap:var(--espace-2); }
.mc-exemple code { overflow-wrap:anywhere; }
.statut-carte-graphique { padding:var(--espace-3); width:100%;
  box-sizing:border-box; align-self:stretch; }
.graphique-latence { position:relative; margin:0; width:100%;
  touch-action:none; cursor:crosshair; border-radius:var(--rayon-l);
  outline:2px solid transparent; outline-offset:2px;
  transition:outline-color var(--transition); }
.graphique-latence:focus-visible { outline-color:var(--vert); }
.statut-graphique { width:100%; height:auto; display:block; }
.statut-graphique .ligne { fill:none; stroke:var(--vert);
  stroke-width:2.5; stroke-linejoin:round; stroke-linecap:round;
  vector-effect:non-scaling-stroke; }
.statut-graphique .aire { fill:var(--vert); opacity:.14; stroke:none; }
.statut-graphique .axe { stroke:var(--bord); stroke-width:1;
  vector-effect:non-scaling-stroke; }
.statut-graphique .curseur-ligne { stroke:var(--rouge); stroke-width:1.5;
  stroke-dasharray:4 3; vector-effect:non-scaling-stroke; }
.statut-graphique .curseur-point { fill:var(--rouge);
  stroke:var(--fond); stroke-width:2; vector-effect:non-scaling-stroke; }
.graphique-infobulle { position:absolute; z-index:2; pointer-events:none;
  opacity:0; transform:translate(-50%,calc(-100% - var(--espace-1)));
  transition:opacity 180ms ease,left 120ms ease-out,top 120ms ease-out,
    transform 180ms ease;
  background:var(--panneau2); border:1px solid var(--vert);
  border-radius:var(--rayon-l); color:var(--texte); font-weight:700;
  padding:var(--espace-1) var(--espace-3); white-space:nowrap;
  box-shadow:0 4px 16px rgb(0 0 0 / .45); }
.graphique-infobulle.visible { opacity:1;
  transform:translate(-50%,calc(-100% - var(--espace-2))); }
.graphique-infobulle[hidden] { display:none; }
.statut-graphique .curseur-ligne, .statut-graphique .curseur-point {
  transition:opacity 180ms ease; }
.statut-graphique [hidden] { display:none; }
/* Mobile : en-tête compact (marque + bouton gérants) pour que le
   bouton d'ajout du héros reste visible. */
.barre { gap:var(--espace-2) var(--espace-3);
  padding:var(--espace-2) var(--gouttiere); }
.barre .marque { min-width:0; }
.barre .bouton-gerants { padding-inline:var(--espace-3); }
.barre .deconnexion { padding:0 var(--espace-2); }
.barre .marque { font-size:var(--texte-m); }
.barre .logo { width:34px; height:34px; }
.section { scroll-margin-top:7.5rem; }
@media (min-width:721px) {
  .barre { gap:var(--espace-3) var(--espace-6);
    padding:var(--espace-2) max(var(--gouttiere),
      calc((100% - var(--largeur)) / 2 + var(--gouttiere))); }
  .barre .marque { font-size:var(--texte-l); }
  .barre .logo { width:42px; height:42px; }
  main { padding:var(--espace-5) var(--gouttiere) var(--espace-8);
    gap:var(--gap-bloc); }
  .hero, .section { padding:var(--padding-carte); }
  .section { scroll-margin-top:5.5rem; }
}
@media (min-width:561px) {
  .statut-grille {
    grid-template-columns:repeat(auto-fit,minmax(min(11rem,100%),1fr)); }
}
"""


_CSS_PUBLIC = _CSS_BASE + _CSS_PUBLIC_SPECIFIQUE




def _page_html(nom_bot, icone, langue="fr", chemin="/", url_accueil=None):
    nom = html.escape(nom_bot)
    img = (f'<img class="logo" src="{html.escape(icone, quote=True)}" '
           f'alt="" width="42" height="42" decoding="async">') if icone else ""
    t = lambda cle, **v: _t_html(cle, langue, **v)  # noqa: E731
    brut = lambda cle, **v: _texte_web(cle, langue, **v)  # noqa: E731
    suffixe = _suffixe_langue(langue)
    # Langue du serveur (guild_config "langue") : "" = automatique
    # (locale Discord de chacun), sinon code imposé à tout le serveur.
    options_langue_serveur = (
        [("", brut("web.config.langue_auto"), None, _drapeau_langue(""))]
        + [(code, infos[0], code, _drapeau_langue(code))
           for code, infos in _langues_web().items()])
    # Mode du serveur : normal (commandes en MP possibles) ou RP
    # (commandes sur le serveur uniquement).
    options_mode_serveur = [
        ("normal", brut("web.config.mode_normal")),
        ("rp", brut("web.config.mode_rp")),
    ]
    pied = _pied_de_page_html(nom, langue=langue)
    return f"""<!doctype html>
<html {_attributs_html(langue)}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0a100b">
<title>{nom} — Dashboard</title>
<link rel="preload" as="style" href="{_asset('/static/app.css', _CSS)}">
<link rel="stylesheet" href="{_asset('/static/app.css', _CSS)}">
<script src="{_asset('/static/langue.js', _JS_LANGUE)}" defer></script>
<script src="{_asset('/static/app.js', _JS)}" defer></script>
</head>
<body>
<a class="lien-evitement" href="#contenu">{t('web.commun.aller_contenu')}</a>
<header class="barre">
  <h1 class="marque-titre"><a class="marque" id="marque-accueil" href="{html.escape(url_accueil or _url_accueil_public(langue=langue, langue_explicite=True), quote=True)}">{img}<span>{nom}</span></a></h1>
  <p class="sous-titre texte-secondaire">{t('web.admin.sous_titre')}</p>
  <div class="header-droite">
    <button id="btn-compte" type="button" class="chip-utilisateur" hidden
            aria-label="{t('web.admin.mon_compte')}">
      <img id="avatar-utilisateur" alt="" width="36" height="36" decoding="async" hidden>
      <span id="avatar-initiales" aria-hidden="true"></span>
      <span id="utilisateur" aria-label="{t('web.admin.utilisateur_aria')}"></span>
    </button>
  </div>
</header>
<main id="contenu" tabindex="-1">
  <p id="chargement" class="etat-chargement" role="status">
    {t('web.admin.chargement')}</p>

  <section id="vue-login" class="carte centre" aria-labelledby="titre-login" hidden>
    <h2 class="texte-principal" id="titre-login">{t('web.admin.connexion_titre')}</h2>
    <p class="texte-secondaire">{t('web.admin.connexion_texte')}</p>
    <p><a class="bouton principal" href="/login{suffixe}">{t('web.admin.connexion_bouton')}</a></p>
  </section>

  <div id="coquille" class="coquille" hidden>
  <nav id="rail-serveurs" class="rail" aria-label="{t('web.admin.rail_aria')}">
   <div class="rail-contenu">
    <button id="rail-accueil" type="button" class="rail-bouton"
            title="{t('web.admin.rail_accueil')}"
            aria-label="{t('web.admin.rail_accueil')}">⌂</button>
    <span class="rail-separateur" aria-hidden="true"></span>
    <div id="rail-liste" class="rail-liste"></div>
    <a id="rail-ajouter" class="rail-bouton rail-plus" href="#"
       title="{t('web.admin.rail_ajouter')}"
       aria-label="{t('web.admin.rail_ajouter')}">+</a>
   </div>
  </nav>
  <div class="zone-panel sans-onglets">
    <nav id="barre-modules" class="onglets" role="tablist" hidden
                 aria-label="{t('web.admin.sections_aria')}">
     <div class="onglets-contenu">
      <details class="categorie" open>
        <summary>{t('web.admin.cat_serveur')}</summary>
        <div class="categorie-boutons">
      <button type="button" role="tab" id="onglet-btn-configuration"
              data-onglet="configuration" class="actif" aria-selected="true"
              aria-controls="onglet-configuration">{t('web.admin.onglet_configuration')}</button>
        </div>
      </details>
      <details class="categorie" open>
        <summary>{t('web.admin.cat_economie')}</summary>
        <div class="categorie-boutons">
      <button type="button" role="tab" id="onglet-btn-economie"
              data-onglet="economie" aria-selected="false" tabindex="-1"
              aria-controls="onglet-economie">{t('web.admin.onglet_economie')}</button>
      <button type="button" role="tab" id="onglet-btn-boutique"
              data-onglet="boutique" aria-selected="false" tabindex="-1"
              aria-controls="onglet-boutique">{t('web.admin.onglet_boutique')}</button>
      <button type="button" role="tab" id="onglet-btn-salaires"
              data-onglet="salaires" aria-selected="false" tabindex="-1"
              aria-controls="onglet-salaires">{t('web.admin.onglet_salaires')}</button>
        </div>
      </details>
      <details class="categorie" open>
        <summary>{t('web.admin.cat_animation')}</summary>
        <div class="categorie-boutons">
      <button type="button" role="tab" id="onglet-btn-annonce"
              data-onglet="annonce" aria-selected="false" tabindex="-1"
              aria-controls="onglet-annonce">{t('web.admin.onglet_annonce')}</button>
        </div>
      </details>
      <details class="categorie" open>
        <summary>{t('web.admin.cat_avance')}</summary>
        <div class="categorie-boutons">
      <button type="button" role="tab" id="onglet-btn-modules"
              data-onglet="modules" aria-selected="false" tabindex="-1"
              aria-controls="onglet-modules">{t('web.admin.onglet_modules')}</button>
        </div>
      </details>
     </div>
    </nav>
  <section id="vue-serveurs" aria-labelledby="titre-serveurs" hidden>
    <h2 class="texte-principal" id="titre-serveurs">{t('web.admin.serveurs_titre')}</h2>
    <div class="recherche-modules" id="bloc-recherche-serveur" hidden>
      <label class="visuellement-cache" for="recherche-serveur">{_t_html('web.admin.recherche_serveur', langue, ('Rechercher un serveur', 'Search for a server'))}</label>
      <input id="recherche-serveur" type="search" autocomplete="off"
             placeholder="{t('web.admin.recherche_placeholder')}">
    </div>
    <div id="liste-serveurs" class="grille"></div>
    <p id="aucun-serveur" class="etat-vide" hidden>{t('web.admin.aucun_serveur')}</p>
    <div id="bloc-sans-bot" hidden>
      <h3 class="texte-principal">{t('web.admin.sans_bot')}</h3>
      <div id="liste-sans-bot" class="grille"></div>
    </div>

  </section>

  <section id="vue-compte" aria-labelledby="titre-compte" hidden>
    <h2 class="texte-principal" id="titre-compte">{t('web.admin.mon_compte')}</h2>
    <div class="carte profil-compte">
      <h3 class="texte-principal">{t('web.admin.compte_profil')}</h3>
      <p class="profil-ligne">
        <img id="compte-avatar" alt="" width="64" height="64" decoding="async" hidden>
        <span id="compte-initiales" aria-hidden="true"></span>
        <span><strong id="compte-pseudo"></strong><br>
        <span class="muet texte-secondaire" id="compte-username"></span></span>
      </p>
      <p class="muet texte-secondaire">{t('web.admin.compte_brouillon')}</p>
      <p class="actions-ligne">
        <button id="btn-deconnexion" type="button" hidden>{t('web.admin.deconnexion')}</button>
      </p>
    </div>
    <div class="carte">
      <h3 class="texte-principal">{t('web.admin.compte_langue')}</h3>
      {_selecteur_langue(langue, chemin)}
    </div>
    <div id="vue-mes-donnees" class="carte">
      <h2 class="texte-principal" id="titre-mes-donnees">{t('web.admin.mes_donnees')}</h2>
      <p class="muet texte-secondaire" id="aide-mes-donnees">{t('web.admin.mes_donnees_aide')}
         <a href="/confidentialite{suffixe}">{t('web.commun.confidentialite')}</a>.</p>
      <div class="champ-liste">
        <span class="etiquette-selecteur" id="mes-donnees-serveur-etiquette">{t('web.admin.serveur')}</span><span class="aide-champ">{t('web.admin.aide_mes_donnees_serveur')}</span>
        {_liste_deroulante("mes-donnees-serveur", [], "",
                           "mes-donnees-serveur-etiquette")}
      </div>
      <p id="mes-donnees-aucun" class="etat-vide" hidden>{t('web.admin.mes_donnees_aucun')}</p>
      <p class="actions-ligne">
        <button id="btn-export-donnees" type="button">{t('web.admin.exporter')}</button>
        <button id="btn-supprimer-donnees" type="button" class="danger">{t('web.admin.supprimer')}</button>
      </p>
      <div id="confirmation-suppression" class="carte confirmation" hidden
           role="alertdialog" aria-labelledby="titre-confirmation"
           aria-describedby="texte-confirmation">
        <h3 class="texte-principal" id="titre-confirmation">{t('web.admin.confirmation_titre')}</h3>
        <p id="texte-confirmation">{t('web.admin.confirmation_avant')}
           <strong id="confirmation-serveur"></strong>
           {t('web.admin.confirmation_apres')}</p>
        <p>
          <label for="confirmation-saisie">{t('web.admin.confirmation_saisie')}<span class="aide-champ">{t('web.admin.aide_confirmation_saisie')}</span></label>
          <input id="confirmation-saisie" autocomplete="off"
                 autocapitalize="characters" spellcheck="false">
        </p>
        <p class="actions-ligne">
          <button id="btn-confirmer-suppression" type="button"
                  class="danger" disabled>{t('web.admin.supprimer_definitivement')}</button>
          <button id="btn-annuler-suppression" type="button">{t('web.admin.annuler')}</button>
        </p>
      </div>
    </div>
  </section>

  <section id="vue-dashboard" aria-labelledby="nom-serveur" hidden>
    <div class="barre-serveur">
      <h2 class="texte-principal" id="nom-serveur"></h2>
    </div>
    <div class="disposition">
    <div class="panneaux">
    <div id="onglet-configuration" class="panneau" role="tabpanel"
         aria-labelledby="onglet-btn-configuration" tabindex="0">
      <div class="entete-module">
        <div>
          <h3 class="texte-principal">{t('web.admin.onglet_configuration')}</h3>
          <p class="muet texte-secondaire">{t('web.admin.accroche_configuration')}</p>
        </div>
      </div>
      <form id="form-config" class="carte">
        <details class="section-repliable" open><summary>{t('web.admin.section_identite')}</summary>
        <div class="grille-champs">
        <div class="champ-liste"><span class="etiquette-selecteur" id="cfg-langue-etiquette">{t('web.config.langue_serveur')}</span><span class="aide-champ">{t('web.config.aide_langue')}</span>{_liste_deroulante("cfg-langue", options_langue_serveur, "", "cfg-langue-etiquette", brouillon=True)}</div>
        <label for="cfg-nom-serveur">{t('web.config.nom_serveur')}<span class="aide-champ">{t('web.config.aide_nom_serveur')}</span> <input id="cfg-nom-serveur" maxlength="100"></label>
        <div class="champ-liste"><span class="etiquette-selecteur" id="cfg-mode-etiquette">{t('web.config.mode')}</span><span class="aide-champ" id="cfg-mode-aide">{t('web.config.mode_aide')}</span>{_liste_deroulante("cfg-mode", options_mode_serveur, "normal", "cfg-mode-etiquette", brouillon=True)}</div>
        </div></details>
        <details class="section-repliable" open><summary>{t('web.admin.section_monnaie')}</summary>
        <div class="grille-champs">
        <label for="cfg-nom-monnaie">{t('web.config.nom_monnaie')}<span class="aide-champ">{t('web.config.aide_nom_monnaie')}</span> <input id="cfg-nom-monnaie" maxlength="30" placeholder="Pièce"></label>
        <label for="cfg-pluriel-monnaie">{t('web.config.pluriel_monnaie')}<span class="aide-champ">{t('web.config.aide_pluriel_monnaie')}</span>
          <input id="cfg-pluriel-monnaie" maxlength="30" placeholder="Pièces"></label>
        <div class="champ-liste"><span class="etiquette-selecteur" id="cfg-monnaie-etiquette">{brut('web.config.emoji_monnaie')}</span><span class="aide-champ">{t('web.config.aide_emoji_monnaie')}</span><div class="champ-emoji"><input id="cfg-monnaie" readonly maxlength="100" aria-labelledby="cfg-monnaie-etiquette"><button type="button" class="bouton-emoji" data-emoji-cible="cfg-monnaie" aria-haspopup="dialog" aria-expanded="false" aria-label="Choisir un emoji"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" x2="9.01" y1="9" y2="9"/><line x1="15" x2="15.01" y1="9" y2="9"/></svg></button></div></div>
        </div></details>
        <details class="section-repliable"><summary>{t('web.admin.section_roles')}</summary>
        <div class="grille-champs">
<p id="alerte-hierarchie" class="alerte-hierarchie" role="alert" hidden></p>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="cfg-role-gerant-etiquette">{t('web.config.role_gerant')}</span><span class="aide-champ">{t('web.config.aide_role_gerant')}</span><div class="selecteur" data-selecteur="role" data-cible="cfg-role-gerant" data-valeur="nom"><input type="hidden" id="cfg-role-gerant"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="cfg-role-mafieux-etiquette">{t('web.config.role_mafieux')}</span><span class="aide-champ">{t('web.config.aide_role_mafieux')}</span><div class="selecteur" data-selecteur="role" data-cible="cfg-role-mafieux" data-valeur="nom"><input type="hidden" id="cfg-role-mafieux"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="cfg-role-banque-etiquette">{t('web.config.role_banque')}</span><span class="aide-champ">{t('web.config.aide_role_banque')}</span><div class="selecteur" data-selecteur="role" data-cible="cfg-role-banque" data-valeur="nom"><input type="hidden" id="cfg-role-banque"></div></div>
        </div></details>
        <details class="section-repliable"><summary>{t('web.admin.section_salons')}</summary>
        <div class="grille-champs">
<div class="champ-selecteur"><span class="etiquette-selecteur" id="cfg-role-ping-etiquette">{t('web.config.role_ping')}</span><span class="aide-champ">{t('web.config.aide_role_ping')}</span><div class="selecteur" data-selecteur="role" data-cible="cfg-role-ping" data-valeur="id"><input type="hidden" id="cfg-role-ping"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="cfg-salon-annonces-etiquette">{t('web.config.salon_annonces')}</span><span class="aide-champ">{t('web.config.aide_salon_annonces')}</span><div class="selecteur" data-selecteur="salon" data-cible="cfg-salon-annonces" data-valeur="id" data-types="text,news"><input type="hidden" id="cfg-salon-annonces"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="cfg-salon-logs-etiquette">{t('web.config.salon_logs')}</span><span class="aide-champ">{t('web.config.aide_salon_logs')}</span><div class="selecteur" data-selecteur="salon" data-cible="cfg-salon-logs" data-valeur="id" data-types="text,news"><input type="hidden" id="cfg-salon-logs"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="cfg-salon-posts-etiquette">{t('web.config.salon_posts')}</span><span class="aide-champ">{t('web.config.aide_salon_posts')}</span><div class="selecteur" data-selecteur="salon" data-cible="cfg-salon-posts" data-valeur="id" data-types="text,news,forum"><input type="hidden" id="cfg-salon-posts"></div></div>
        <div class="champ-liste"><span class="etiquette-selecteur" id="cfg-emoji-succes-etiquette">{t('web.config.emoji_succes')}</span><span class="aide-champ">{t('web.config.aide_emoji_succes')}</span><div class="champ-emoji"><input id="cfg-emoji-succes" readonly maxlength="100" aria-labelledby="cfg-emoji-succes-etiquette"><button type="button" class="bouton-emoji" data-emoji-cible="cfg-emoji-succes" aria-haspopup="dialog" aria-expanded="false" aria-label="Choisir un emoji"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" x2="9.01" y1="9" y2="9"/><line x1="15" x2="15.01" y1="9" y2="9"/></svg></button></div></div>
        <div class="champ-liste"><span class="etiquette-selecteur" id="cfg-emoji-erreur-etiquette">{t('web.config.emoji_erreur')}</span><span class="aide-champ">{t('web.config.aide_emoji_erreur')}</span><div class="champ-emoji"><input id="cfg-emoji-erreur" readonly maxlength="100" aria-labelledby="cfg-emoji-erreur-etiquette"><button type="button" class="bouton-emoji" data-emoji-cible="cfg-emoji-erreur" aria-haspopup="dialog" aria-expanded="false" aria-label="Choisir un emoji"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" x2="9.01" y1="9" y2="9"/><line x1="15" x2="15.01" y1="9" y2="9"/></svg></button></div></div>
        </div></details>
        <details class="section-repliable" open><summary>{t('web.config.modules_actives')}</summary>
        <p class="muet texte-secondaire">{t('web.config.modules_aide')}</p>
        <div class="liste-modules-config">
          <label class="case module-carte" for="cfg-mod-crime"><span class="module-texte"><span class="texte-principal">{t('web.config.module_crime')}</span><span class="aide-champ">{t('web.config.module_crime_aide')}</span></span><span class="module-etat" data-etat-module="crime"></span><input type="checkbox" id="cfg-mod-crime"></label>
          <label class="case module-carte" for="cfg-mod-posts"><span class="module-texte"><span class="texte-principal">{t('web.config.module_posts')}</span><span class="aide-champ">{t('web.config.module_posts_aide')}</span></span><span class="module-etat" data-etat-module="posts"></span><input type="checkbox" id="cfg-mod-posts"></label>
          <label class="case module-carte" for="cfg-mod-boutique"><span class="module-texte"><span class="texte-principal">{t('web.config.module_boutique')}</span><span class="aide-champ">{t('web.config.module_boutique_aide')}</span></span><span class="module-etat" data-etat-module="boutique"></span><input type="checkbox" id="cfg-mod-boutique"></label>
          <label class="case module-carte" for="cfg-mod-salaires"><span class="module-texte"><span class="texte-principal">{t('web.config.module_salaires')}</span><span class="aide-champ">{t('web.config.module_salaires_aide')}</span></span><span class="module-etat" data-etat-module="salaires"></span><input type="checkbox" id="cfg-mod-salaires"></label>
          <label class="case module-carte" for="cfg-mod-jeux"><span class="module-texte"><span class="texte-principal">{t('web.config.module_jeux')}</span><span class="aide-champ">{t('web.config.module_jeux_aide')}</span></span><span class="module-etat" data-etat-module="jeux"></span><input type="checkbox" id="cfg-mod-jeux"></label>
          </div></details>
        <div class="barre-enregistrer" id="barre-enregistrer-config" hidden>
          <span class="etat-modifie" id="config-modifiee" hidden>{_t_html('web.admin.config_modifiee', langue, ('Non enregistré', 'Unsaved'))}</span>
          <button class="bouton principal" type="submit" aria-label="{t('web.config.enregistrer')}">{t('web.enregistrer')}</button>
        </div>
      </form>
    </div>

    <div id="onglet-economie" class="panneau" role="tabpanel"
         aria-labelledby="onglet-btn-economie" tabindex="0" hidden>
      <div class="entete-module">
        <div>
          <h3 class="texte-principal">{t('web.admin.onglet_economie')}</h3>
          <p class="muet texte-secondaire">{t('web.admin.accroche_economie')}</p>
        </div>
      </div>
      <div class="carte">
        <div class="entete-carte">
          <div>
            <h3 class="texte-principal">{t('web.admin.classement_titre')}</h3>
            <p class="muet texte-secondaire">{t('web.admin.classement_aide')}</p>
          </div>
          <button type="button" class="bouton principal"
                  data-ouvrir-modale="voile-solde">{t('web.admin.ajouter_solde')}</button>
        </div>
        <div class="tableau">
         <div class="tableau-contenu">
          <table>
            <caption class="visuellement-cache">{t('web.admin.classement_caption')}</caption>
            <thead><tr><th scope="col">#</th><th scope="col">{t('web.admin.membre')}</th>
            <th scope="col">Cash</th><th scope="col">{t('web.admin.banque')}</th>
            <th scope="col">Total</th><th scope="col">Items</th></tr></thead>
            <tbody id="table-users"></tbody>
          </table>
         </div>
        </div>
      </div>
    </div>

    <div id="onglet-boutique" class="panneau" role="tabpanel"
         aria-labelledby="onglet-btn-boutique" tabindex="0" hidden>
      <div class="entete-module">
        <div>
          <h3 class="texte-principal">{t('web.admin.onglet_boutique')}</h3>
          <p class="muet texte-secondaire">{t('web.admin.accroche_boutique')}</p>
        </div>
        <label class="case maitre" for="maitre-boutique"><input type="checkbox" id="maitre-boutique"> {t('web.admin.module_actif')} <span class="module-etat" data-etat-module="boutique"></span></label>
      </div>
      <div class="modeles" aria-label="{t('web.admin.modeles')}">
        <span class="muet">{t('web.admin.modeles')} :</span>
        <button type="button" id="modele-item">{t('web.admin.modele_item')}</button>
      </div>
      <div class="carte">
        <div class="entete-carte">
          <h3 class="texte-principal">{t('web.admin.items')}</h3>
          <button type="button" class="bouton principal"
                  data-ouvrir-modale="voile-item">{t('web.admin.creer_item')}</button>
        </div>
        <div class="tableau">
         <div class="tableau-contenu">
          <table>
            <thead><tr><th scope="col">{t('web.admin.items')}</th>
            <th scope="col">{t('web.admin.prix')}</th>
            <th scope="col">{t('web.admin.stock')}</th>
            <th scope="col"><span class="visuellement-cache">{t('web.admin.supprimer')}</span></th></tr></thead>
            <tbody id="liste-items"></tbody>
          </table>
         </div>
        </div>
      </div>
    </div>

    <div id="onglet-salaires" class="panneau" role="tabpanel"
         aria-labelledby="onglet-btn-salaires" tabindex="0" hidden>
      <div class="entete-module">
        <div>
          <h3 class="texte-principal">{t('web.admin.onglet_salaires')}</h3>
          <p class="muet texte-secondaire">{t('web.admin.accroche_salaires')}</p>
        </div>
        <label class="case maitre" for="maitre-salaires"><input type="checkbox" id="maitre-salaires"> {t('web.admin.module_actif')} <span class="module-etat" data-etat-module="salaires"></span></label>
      </div>
      <div class="carte">
        <div class="entete-carte">
          <h3 class="texte-principal">{t('web.admin.roles_salaire')}</h3>
          <button type="button" class="bouton principal"
                  data-ouvrir-modale="voile-salaire">{t('web.admin.ajouter_role_salaire')}</button>
        </div>
        <div class="tableau">
         <div class="tableau-contenu">
          <table>
            <thead><tr><th scope="col">{t('web.admin.role_id')}</th>
            <th scope="col">{t('web.admin.salaire')}</th>
            <th scope="col"><span class="visuellement-cache">{t('web.admin.supprimer')}</span></th></tr></thead>
            <tbody id="liste-salaires"></tbody>
          </table>
         </div>
        </div>
      </div>
    </div>

    <div id="onglet-modules" class="panneau" role="tabpanel"
         aria-labelledby="onglet-btn-modules" tabindex="0" hidden>
      <div class="entete-module">
        <div>
          <h3 class="texte-principal">{t('web.admin.onglet_modules')}</h3>
          <p class="muet texte-secondaire">{t('web.admin.accroche_modules')}</p>
        </div>
      </div>
      <div class="carte">
        <h3 class="texte-principal">{_t_html('web.admin.reglages_activites', langue, ('Réglages des activités', 'Activity settings'))}</h3>
        <p class="muet texte-secondaire">{_t_html('web.admin.reglages_activites_aide', langue, ("Délais en minutes, % en pourcentage.", "Cooldowns in minutes, % as percent."))}</p>
        <div id="liste-modules"></div>
      </div>
    </div>

    <div id="onglet-annonce" class="panneau" role="tabpanel"
         aria-labelledby="onglet-btn-annonce" tabindex="0" hidden>
      <div class="entete-module">
        <div>
          <h3 class="texte-principal">{t('web.admin.onglet_annonce')}</h3>
          <p class="muet texte-secondaire">{t('web.admin.accroche_annonce')}</p>
        </div>
      </div>
      <div class="modeles" aria-label="{t('web.admin.modeles')}">
        <span class="muet">{t('web.admin.modeles')} :</span>
        <button type="button" id="modele-annonce">{t('web.admin.modele_annonce')}</button>
      </div>
      <div class="avec-apercu">
      <form id="form-annonce" class="carte">
        <h3 class="texte-principal">{t('web.admin.publier_annonce')}</h3>
        <p class="muet texte-secondaire" id="aide-annonce">{t('web.admin.annonce_aide')}</p>
        <label for="annonce-titre">{t('web.admin.titre')}<span class="aide-champ">{t('web.admin.aide_annonce_titre')}</span> <input id="annonce-titre" maxlength="256" required></label>
        <label for="annonce-message">{t('web.admin.message')}<span class="aide-champ">{t('web.admin.aide_annonce_message')}</span> <textarea id="annonce-message" rows="6"
          maxlength="4000" aria-describedby="aide-annonce" required></textarea></label>
        <button class="bouton principal" type="submit">{t('web.admin.publier')}</button>
      </form>
      <aside class="carte apercu-discord" aria-label="{t('web.admin.apercu')}">
        <h3 class="texte-principal">{t('web.admin.apercu')}</h3>
        <div class="msg-discord">
          <p class="msg-auteur"><span data-nom-bot></span> <span class="tag">APP</span></p>
          <div class="msg-embed">
            <p class="msg-titre" id="apercu-annonce-titre"></p>
            <p class="msg-texte" id="apercu-annonce-message"></p>
          </div>
          <p class="muet texte-secondaire" id="apercu-annonce-vide">{t('web.admin.apercu_vide')}</p>
        </div>
      </aside>
      </div>
    </div>

    </div>
    </div>
  </section>
  </div>
  </div>
</main>
<div id="voile-solde" class="voile-confirmation voile-modale" hidden>
  <form id="form-ajustement" class="modale-formulaire" role="dialog" aria-modal="true"
        aria-labelledby="titre-voile-solde">
    <div class="modale-entete">
      <div>
        <h3 class="texte-principal" id="titre-voile-solde">{t('web.admin.ajouter_solde')}</h3>
        <p class="muet texte-secondaire">{t('web.admin.solde_aide')}</p>
      </div>
      <button type="button" class="modale-fermer" data-fermer-modale
              aria-label="{t('web.public.fermer')}">✕</button>
    </div>
    <div class="modale-contenu grille-champs">
        <p class="muet texte-secondaire" id="adj-membre-choisi" hidden></p>
        <label for="adj-user-id">{t('web.admin.user_id')}<span class="aide-champ">{t('web.admin.aide_user_id')}</span>
          <input id="adj-user-id" inputmode="numeric" autocomplete="off" pattern="[0-9]{{5,20}}" required></label>
        <label for="adj-cash">{t('web.admin.delta_cash')}<span class="aide-champ">{t('web.admin.aide_delta_cash')}</span>
          <input id="adj-cash" type="number" step="1" value="0"></label>
        <label for="adj-bank">{t('web.admin.delta_banque')}<span class="aide-champ">{t('web.admin.aide_delta_banque')}</span>
          <input id="adj-bank" type="number" step="1" value="0"></label>
    </div>
    <p class="actions-ligne modale-actions">
      <button type="button" data-fermer-modale>{t('web.admin.annuler')}</button>
      <button class="bouton principal" type="submit">{t('web.admin.appliquer')}</button>
    </p>
  </form>
</div>
<div id="voile-item" class="voile-confirmation voile-modale" hidden>
  <form id="form-item" class="modale-formulaire" role="dialog" aria-modal="true"
        aria-labelledby="titre-voile-item">
    <div class="modale-entete">
      <div>
        <h3 class="texte-principal" id="titre-voile-item">{t('web.admin.creer_item')}</h3>
        <p class="muet texte-secondaire">{t('web.config.module_boutique_aide')}</p>
      </div>
      <button type="button" class="modale-fermer" data-fermer-modale
              aria-label="{t('web.public.fermer')}">✕</button>
    </div>
    <div class="modale-contenu grille-champs">
        <label for="item-name">{t('web.admin.item_nom')}<span class="aide-champ">{t('web.admin.aide_item_nom')}</span> <input id="item-name" maxlength="100" required></label>
        <label for="item-display">{t('web.admin.item_affichage')}<span class="aide-champ">{t('web.admin.aide_item_affichage')}</span> <input id="item-display" maxlength="200"></label>
        <label for="item-price">{t('web.admin.prix')}<span class="aide-champ">{t('web.admin.aide_prix')}</span> <input id="item-price" type="number" min="0" step="1" required></label>
        <label for="item-description">{t('web.admin.description')}<span class="aide-champ">{t('web.admin.aide_item_description')}</span> <input id="item-description" maxlength="1000"></label>
        <label for="item-stock">{t('web.admin.stock')}<span class="aide-champ">{t('web.admin.aide_stock')}</span> <input id="item-stock" type="number" min="0" step="1"></label>
        <label for="item-max">{t('web.admin.quantite_max')}<span class="aide-champ">{t('web.admin.aide_quantite_max')}</span>
          <input id="item-max" type="number" min="0" step="1"></label>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="item-roles-requis-etiquette">{t('web.admin.roles_requis')}</span><span class="aide-champ">{t('web.admin.aide_roles_requis')}</span><div class="selecteur" data-selecteur="role" data-cible="item-roles-requis" data-valeur="id" data-multiple="1"><input type="hidden" id="item-roles-requis"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="item-roles-donnes-etiquette">{t('web.admin.roles_donnes')}</span><span class="aide-champ">{t('web.admin.aide_roles_donnes')}</span><div class="selecteur" data-selecteur="role" data-cible="item-roles-donnes" data-valeur="id" data-multiple="1"><input type="hidden" id="item-roles-donnes"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="item-roles-retires-etiquette">{t('web.admin.roles_retires')}</span><span class="aide-champ">{t('web.admin.aide_roles_retires')}</span><div class="selecteur" data-selecteur="role" data-cible="item-roles-retires" data-valeur="id" data-multiple="1"><input type="hidden" id="item-roles-retires"></div></div>
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="item-roles-exclus-etiquette">{t('web.admin.roles_exclus')}</span><span class="aide-champ">{t('web.admin.aide_roles_exclus')}</span><div class="selecteur" data-selecteur="role" data-cible="item-roles-exclus" data-valeur="id" data-multiple="1"><input type="hidden" id="item-roles-exclus"></div></div>
    </div>
    <p class="actions-ligne modale-actions">
      <button type="button" data-fermer-modale>{t('web.admin.annuler')}</button>
      <button class="bouton principal" type="submit">{t('web.admin.creer_item_bouton')}</button>
    </p>
  </form>
</div>
<div id="voile-salaire" class="voile-confirmation voile-modale" hidden>
  <form id="form-salaire" class="modale-formulaire" role="dialog" aria-modal="true"
        aria-labelledby="titre-voile-salaire">
    <div class="modale-entete">
      <div>
        <h3 class="texte-principal" id="titre-voile-salaire">{t('web.admin.ajouter_role_salaire')}</h3>
        <p class="muet texte-secondaire">{t('web.config.module_salaires_aide')}</p>
      </div>
      <button type="button" class="modale-fermer" data-fermer-modale
              aria-label="{t('web.public.fermer')}">✕</button>
    </div>
    <div class="modale-contenu grille-champs">
        <div class="champ-selecteur"><span class="etiquette-selecteur" id="salaire-role-id-etiquette">{t('web.admin.role_id')}</span><span class="aide-champ">{t('web.admin.aide_salaire_role')}</span><div class="selecteur" data-selecteur="role" data-cible="salaire-role-id" data-valeur="id"><input type="hidden" id="salaire-role-id"></div></div>
        <label for="salaire-montant">{t('web.admin.salaire')}<span class="aide-champ">{t('web.admin.aide_salaire_montant')}</span> <input id="salaire-montant" type="number" min="1" step="1" placeholder="35" required></label>
    </div>
    <p class="actions-ligne modale-actions">
      <button type="button" data-fermer-modale>{t('web.admin.annuler')}</button>
      <button class="bouton principal" type="submit">{t('web.admin.ajouter')}</button>
    </p>
  </form>
</div>
<div id="voile-confirmation" class="voile-confirmation" hidden>
  <div class="modale-confirmation" role="alertdialog" aria-modal="true"
       aria-labelledby="confirmation-modale-titre"
       aria-describedby="confirmation-modale-texte">
    <h2 id="confirmation-modale-titre"></h2>
    <p id="confirmation-modale-texte"></p>
    <p class="actions-ligne">
      <button id="confirmation-modale-annuler" type="button">{t('web.admin.annuler')}</button>
      <button id="confirmation-modale-ok" type="button" class="danger"></button>
    </p>
  </div>
</div>
<div id="message" class="toast-conteneur" aria-live="polite"
     aria-atomic="false"></div>
{pied}
</body>
</html>
"""


_CSS_SPECIFIQUE = r"""
:root { --largeur-dashboard:1200px; --rail:72px; --barre-modules:264px; }
main { max-width:var(--largeur-dashboard); }
.marque-titre { margin:0; font-size:inherit; }
.sous-titre { margin:0; color:var(--muet); }
.header-droite { display:flex; gap:var(--espace-3);
  align-items:center; flex-wrap:wrap; justify-content:center; }
#utilisateur { font-weight:600; }
#vue-serveurs, #vue-dashboard, .panneau {
  display:flex; flex-direction:column; gap:var(--espace-5); }
#vue-serveurs[hidden], #vue-dashboard[hidden], .panneau[hidden] {
  display:none; }
#vue-mes-donnees { gap:var(--espace-4); }
#vue-mes-donnees label { display:flex; flex-direction:column;
  gap:var(--espace-1); color:var(--muet); font-weight:600; }
.confirmation { gap:var(--espace-3); }
.confirmation label { display:flex; flex-direction:column;
  gap:var(--espace-1); color:var(--muet); font-weight:600; }
fieldset { display:flex; flex-direction:column; gap:var(--espace-3); }
.module + .module { margin-top:var(--espace-2); }
.panneaux { display:flex; flex-direction:column; gap:var(--espace-5); }
.carte { margin:0; }
.confirmation { border-color:var(--rouge); margin:0; }
.confirmation h3 { color:var(--rouge-clair, var(--rouge)); margin-top:0; }
.centre { max-width:var(--largeur-carte); margin:var(--espace-6) auto; text-align:center;
  display:flex; flex-direction:column; gap:var(--espace-4);
  align-items:center; }
.centre > * { margin:0; }
.centre.carte { padding:var(--espace-5); border-color:var(--vert-fonce); }
.centre h2 { color:var(--vert-clair); margin-top:0; }
.centre .bouton { padding:var(--espace-3) var(--espace-6); }
.serveur { text-align:left; justify-content:flex-start; gap:var(--espace-3);
  padding:var(--espace-4); width:100%; height:100%;
  border-radius:var(--rayon-l); }
.serveur img { width:44px; height:44px; border-radius:50%; flex:none; }
.serveur-initiales { width:44px; height:44px; border-radius:50%;
  flex:none; display:grid; place-items:center; font-weight:700;
  color:var(--vert-clair); background:var(--panneau2);
  border:1px solid var(--bord); }
.serveur { align-items:center; }
.serveur .texte-principal { min-width:0; flex:1; }
.serveur .texte-principal { overflow:hidden; text-overflow:ellipsis;
  white-space:nowrap; }
.serveur:hover { border-color:var(--vert); color:var(--texte);
  transform:translateY(-2px); }
.barre-serveur { display:flex; flex-direction:row; align-items:center;
  gap:var(--espace-2); }
.barre-serveur h2 { color:var(--vert-clair); margin:0; min-width:0;
  overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.disposition { display:grid; grid-template-columns:1fr;
  gap:var(--espace-5); align-items:start; margin:0; }
/* Catégories : seulement avec un serveur sélectionné. La mère
   reste opaque et collante ; seul le contenu interne défile et
   porte le fondu, pour ne jamais voir la page au travers.
   Mobile : barre horizontale sous le rail ; desktop : sidebar. */
.onglets { position:sticky; top:calc(3.3125rem + 62px); z-index:8;
  display:flex; background:var(--panneau);
  box-shadow:0 0 0 var(--espace-2) var(--fond);
  border:1px solid var(--bord); border-radius:var(--rayon-l);
  overflow:hidden; }
.onglets[hidden] { display:none; }
.onglets-contenu { display:flex; flex-direction:row;
  align-items:center; gap:var(--espace-2); flex:1; min-width:0;
  padding:var(--espace-2);
  overflow-x:auto; overflow-y:hidden;
  scroll-padding-inline:var(--espace-2); }
.onglets .categorie { flex:none; flex-direction:row; }
.onglets .categorie-boutons { flex-direction:row; gap:var(--espace-2); }
.onglets .categorie-boutons button { width:auto; }
.onglets .categorie summary { display:none; }
.onglets button { flex:none; width:auto; white-space:nowrap;
  justify-content:center; border-color:var(--bord);
  background:transparent; text-align:center;
  border-radius:var(--rayon-rond); }
.onglets button:hover { background:var(--panneau2); color:var(--vert-clair); }
.onglets button.actif { background:var(--vert); color:var(--sombre);
  border-color:var(--vert); font-weight:700; }
.onglets button.actif:hover { color:var(--sombre);
  background:var(--vert-clair); }
.panneaux { min-width:0; }
.panneau:not([hidden]) { animation:apparition 240ms ease both; }
/* Menu ouvert : le panneau passe au-dessus des deux barres
   collantes (rail z 9, onglets z 8, en-tête z 10). Sans ça,
   l'animation du panneau crée un contexte d'empilement qui
   piège le menu (z 45) sous les barres. */
.panneau:has(.liste-options:not([hidden]),
  .selecteur-liste:not([hidden])),
#vue-compte:has(.liste-options:not([hidden]),
  .selecteur-liste:not([hidden])) {
  position:relative; z-index:47; }
.panneau:focus-visible { outline-offset:4px; }
tbody tr { cursor:pointer; }
tbody tr:nth-child(even) { background:var(--panneau-voile); }
.module { display:flex; flex-direction:column; gap:var(--espace-2); }
.module h4 { color:var(--vert-clair); margin:0;
  text-transform:capitalize; }
.variable { display:flex; gap:var(--espace-3); align-items:center;
  margin:0; flex-wrap:wrap; }
.variable label { margin:0; color:var(--texte); font-weight:600; }
.champ-variable { display:flex; flex-direction:column;
  gap:var(--espace-1); flex:1; min-width:min(200px,100%); }
.variable input { flex:1; min-width:min(160px,100%); }

/* Coquille façon panel : rail serveurs + zone, identité vert/rouge. */
.coquille { display:grid; grid-template-columns:minmax(0,1fr);
  gap:var(--espace-3); align-items:start; }
.coquille[hidden] { display:none; }
.zone-panel { min-width:0; display:flex; flex-direction:column;
  gap:var(--espace-5); }
/* Mobile : barre des serveurs horizontale en haut, défilante. */
.rail { position:sticky; top:3.3125rem; z-index:9; display:flex;
  background:var(--panneau); border:1px solid var(--bord);
  box-shadow:0 0 0 var(--espace-2) var(--fond);
  border-radius:var(--rayon-l); overflow:hidden; }
.rail-contenu { display:flex; flex-direction:row;
  align-items:center; gap:var(--espace-3); flex:1; min-width:0;
  padding:var(--espace-2) var(--espace-3);
  overflow-x:auto; overflow-y:hidden;
  scroll-padding-inline:var(--espace-3); }
.rail-liste { display:flex; flex-direction:row; align-items:center;
  gap:var(--espace-3); }
.rail-separateur { height:2rem; border-left:1px solid var(--bord-fort);
  flex:none; }
.rail-bouton { position:relative; width:var(--cible); height:var(--cible);
  min-height:var(--cible); display:grid; place-items:center;
  padding:0; border-radius:50%; flex:none; overflow:visible;
  background:var(--panneau2); color:var(--vert-clair); font-weight:700;
  line-height:1; text-align:center; text-decoration:none;
  transition:border-radius 160ms ease, border-color 160ms ease,
    background-color 160ms ease, outline-color 160ms ease; }
.rail-bouton > span { display:grid; place-items:center; line-height:1; }
.rail-bouton img { width:100%; height:100%; border-radius:inherit;
  object-fit:cover; display:block; transition:border-radius 160ms ease; }
/* Façon Discord : l'arrondi se resserre au survol et sur l'actif, avec
   une pastille qui grandit en bas (mobile) ou sur le côté (desktop). */
.rail-bouton::before { content:""; position:absolute; left:50%;
  bottom:-10px; transform:translateX(-50%) scaleX(.25);
  width:28px; height:4px; border-radius:var(--rayon-rond);
  background:var(--vert); opacity:0;
  transition:transform 160ms ease, opacity 160ms ease; }
.rail-bouton:hover, .rail-bouton:focus-visible { border-radius:35%;
  border-color:var(--vert); }
.rail-bouton:hover::before, .rail-bouton:focus-visible::before {
  opacity:1; transform:translateX(-50%) scaleX(.45); }
.rail-bouton.actif { border-radius:35%; border-color:var(--vert); }
.rail-bouton.actif::before { opacity:1;
  transform:translateX(-50%) scaleX(1); }
.rail-bouton.sans-bot { filter:grayscale(1); opacity:.55; }
.rail-bouton.sans-bot:hover { filter:none; opacity:1; }
.rail-badge-plus { position:absolute; right:-2px; bottom:-2px; width:18px;
  height:18px; display:grid; place-items:center; border-radius:50%;
  background:var(--rouge); color:var(--sombre);
  font-size:.8rem; line-height:1; text-align:center; font-weight:800; }
.rail-plus { color:var(--vert); border-style:dashed; font-size:1.4rem;
  line-height:1; }
.serveur.sans-bot { filter:grayscale(.7); opacity:.75; }
.recherche-modules input { width:100%; }
.categorie { display:flex; flex-direction:column; gap:var(--espace-1); }
.categorie summary { cursor:pointer; min-height:var(--cible);
  display:flex; align-items:center; padding:var(--espace-1) var(--espace-2);
  color:var(--muet); font-weight:700; text-transform:uppercase;
  font-size:var(--texte-xs); letter-spacing:.04em; }
.categorie-boutons { display:flex; flex-direction:column;
  gap:var(--espace-1); }
.categorie-boutons button { width:100%; }
.entete-module { display:flex; gap:var(--espace-4); align-items:flex-start;
  justify-content:space-between; flex-wrap:wrap; }
.entete-module > div { display:flex; flex-direction:column;
  gap:var(--espace-1); flex:1 1 16rem; min-width:0; }
.entete-module h3 { color:var(--vert-clair); font-size:var(--texte-l); }
label.case.maitre { margin:0; }
.modeles .muet { display:inline-flex; align-items:center;
  min-height:var(--cible); }
.grille-champs { display:grid; gap:var(--espace-4);
  grid-template-columns:minmax(0,1fr); }
.grille-champs > label { min-width:0; }
.grille-champs > h3, .grille-champs > button,
.grille-champs > fieldset { grid-column:1 / -1; }
.section-champs { display:flex; flex-direction:column;
  gap:var(--espace-3); }
#form-config { display:flex; flex-direction:column;
  gap:var(--gap-bloc); padding:0; border:0; background:transparent; }
.section-repliable { border:1px solid var(--bord);
  border-radius:var(--rayon-l); padding:0 var(--padding-carte);
  background:var(--panneau); min-width:0; }
.section-repliable summary { cursor:pointer; min-height:var(--cible);
  display:flex; align-items:center; gap:var(--espace-2);
  color:var(--vert-clair); font-weight:700; }
.section-repliable[open] { padding-bottom:var(--padding-carte); }
.section-repliable[open] summary { margin-bottom:var(--espace-3); }
.liste-cases { display:grid; gap:var(--espace-2);
  grid-template-columns:repeat(auto-fit,minmax(min(180px,100%),1fr)); }
.liste-cases label.case, label.case.maitre {
  justify-content:space-between; }
.liste-cases label.case input, label.case.maitre input { order:2;
  margin:0; }
.liste-cases label.case { margin:0; padding:var(--espace-2) var(--espace-3);
  border:1px solid var(--bord); border-radius:var(--rayon-m);
  background:var(--panneau2); justify-content:space-between; }
.etiquette-presence { color:var(--texte); font-weight:600; margin:0; }
.presence-lignes { display:flex; flex-direction:column;
  gap:var(--espace-4); }
.presence-ligne { display:flex; flex-direction:column;
  gap:var(--espace-2); padding:var(--espace-3);
  border:1px solid var(--bord); border-radius:var(--rayon-l); }
.presence-types { display:flex; flex-wrap:wrap; gap:var(--espace-2); }
.presence-type { min-height:var(--cible); }
.presence-type[aria-pressed="true"] { background:var(--vert);
  color:var(--sombre); border-color:var(--vert); font-weight:700; }
.presence-saisie { display:flex; gap:var(--espace-2); align-items:stretch; }
.presence-saisie input { flex:1; min-width:0; }
.presence-retirer { flex:none; min-width:var(--cible); }
.presence-outils { flex-wrap:wrap; }
.avec-apercu { display:grid; gap:var(--gap-bloc); align-items:start;
  grid-template-columns:minmax(0,1fr); }
.apercu-discord { position:static; }
.msg-discord, .profil-discord { display:flex; flex-direction:column;
  gap:var(--espace-2); background:var(--fond); border:1px solid var(--bord);
  border-radius:var(--rayon-m); padding:var(--espace-4);
  overflow-wrap:anywhere; white-space:pre-wrap; }
.msg-auteur { font-weight:700; color:var(--vert-clair); }
.tag { background:var(--vert); color:var(--sombre);
  border-radius:var(--rayon-xs); padding:0 var(--espace-1);
  font-size:var(--texte-tag); vertical-align:middle; }
.msg-embed { border-left:4px solid var(--rouge); background:var(--panneau2);
  border-radius:var(--rayon-s); padding:var(--espace-3);
  display:flex; flex-direction:column; gap:var(--espace-2); }
.msg-titre { font-weight:700; }

/* En-tête mobile compact : une ligne, avatar + pseudo, rien d'autre. */
.barre { flex-wrap:nowrap; justify-content:flex-start;
  gap:var(--espace-3); padding:var(--espace-1) var(--espace-3); }
.marque-titre { min-width:0; }
.marque { font-size:var(--texte-m); gap:var(--espace-2);
  white-space:nowrap; }
.logo { width:34px; height:34px; }
.sous-titre { display:none; }
.header-droite { margin-left:auto; flex-wrap:nowrap; min-width:0; }
[dir="rtl"] .header-droite { margin-left:0; margin-right:auto; }
.chip-utilisateur { display:inline-flex; align-items:center;
  gap:var(--espace-2); min-height:var(--cible); max-width:55vw;
  padding:var(--espace-1) var(--espace-3) var(--espace-1) var(--espace-1);
  border-radius:var(--rayon-rond); }
.chip-utilisateur img, .profil-ligne img {
  width:34px; height:34px; border-radius:50%; object-fit:cover; flex:none; }
#avatar-initiales, #compte-initiales { display:inline-flex;
  align-items:center; justify-content:center; width:34px; height:34px;
  border-radius:50%; background:var(--panneau2); color:var(--vert-clair);
  font-weight:700; flex:none; }
#avatar-initiales[hidden], #compte-initiales[hidden] { display:none; }
#utilisateur { overflow:hidden; text-overflow:ellipsis;
  white-space:nowrap; }
#vue-compte { display:flex; flex-direction:column; gap:var(--gap-bloc); }
#vue-compte[hidden] { display:none; }
.profil-compte { display:flex; flex-direction:column; gap:var(--espace-3); }
.profil-ligne { display:flex; align-items:center; gap:var(--espace-3); }
.profil-ligne img { width:56px; height:56px; }
#compte-initiales { width:56px; height:56px; font-size:var(--texte-l); }
#vue-compte .langue { width:100%; }
#vue-compte .langue .liste-deroulante { flex:1; }
@media (min-width:721px) {
  .sous-titre { display:block; }
  .barre { padding:var(--espace-2) var(--espace-6); }
  .logo { width:42px; height:42px; }
  .marque { font-size:var(--texte-l); }
}
@media (min-width:721px) {
  .header-droite { margin-left:auto; justify-content:flex-start; }
  [dir="rtl"] .header-droite { margin-left:0; margin-right:auto; }
  .centre { margin:var(--espace-10) auto; }
  .centre.carte { padding:var(--espace-7); }
  .grille-champs {
    grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr)); }
  .variable input { flex:none; width:160px; }
}
@media (min-width:861px) {
  .coquille { grid-template-columns:var(--rail) minmax(0,1fr);
    gap:var(--espace-5); }
  .rail { top:5.5rem; max-height:calc(100dvh - 7rem); }
  .rail-contenu { flex-direction:column;
    padding:var(--espace-3) var(--espace-2);
    min-height:0; overflow-x:hidden; overflow-y:auto;
    scroll-padding-block:var(--espace-3); }
  .rail-liste { flex-direction:column; }
  .rail-separateur { width:2rem; height:auto;
    border-left:0; border-top:1px solid var(--bord-fort); }
  .rail-bouton::before { left:-14px; bottom:auto; top:50%;
    transform:translateY(-50%) scaleY(.25); width:4px; height:28px; }
  .rail-bouton:hover::before, .rail-bouton:focus-visible::before {
    transform:translateY(-50%) scaleY(.45); }
  .rail-bouton.actif::before { transform:translateY(-50%) scaleY(1); }
  .rail-bouton { width:48px; height:48px; min-height:48px; }
  .zone-panel { display:grid;
    grid-template-columns:var(--barre-modules) minmax(0,1fr);
    gap:var(--espace-5); align-items:start; }
  .zone-panel > section { min-width:0; }
  .onglets { top:5.5rem; max-height:calc(100dvh - 7rem); }
  .onglets-contenu { flex-direction:column; align-items:stretch;
    padding:var(--espace-3); min-height:0;
    overflow-x:hidden; overflow-y:auto;
    scroll-padding-block:var(--espace-3); }
  .zone-panel.sans-onglets { grid-template-columns:minmax(0,1fr); }
  .onglets .categorie { flex-direction:column; }
  .onglets .categorie-boutons { flex-direction:column;
    gap:var(--espace-1); }
  .onglets .categorie summary { display:flex; }
  .onglets button { justify-content:flex-start; text-align:left;
    width:100%; border-color:transparent; border-radius:var(--rayon-m); }
}
/* Enregistrement toujours sous le pouce : le formulaire de
   configuration fait plusieurs écrans sur mobile. */
.barre-enregistrer { position:sticky; bottom:var(--espace-3); z-index:8;
  display:flex; align-items:center; gap:var(--espace-3);
  padding:var(--espace-2); background:var(--panneau2);
  border:1px solid var(--bord-vert); border-radius:var(--rayon-rond);
  box-shadow:var(--ombre); }
.barre-enregistrer .bouton { flex:1; }
.barre-enregistrer .etat-modifie { color:var(--muet);
  font-size:var(--texte-s); font-weight:600; padding-left:var(--espace-3);
  white-space:nowrap; }
.barre-enregistrer .etat-modifie[hidden] { display:none; }
@media (min-width:721px) {
  .barre-enregistrer { justify-content:flex-start; }
  .barre-enregistrer .bouton { flex:none; }
}
/* Classement mobile : on garde l'essentiel sans défilement latéral
   (la colonne Items revient sur écran plus large). */
#onglet-economie .tableau-contenu table { min-width:0; }
.tableau-contenu { max-height:22rem; }
#onglet-economie th:nth-child(6), #onglet-economie td:nth-child(6) {
  display:none; }
#table-users tr.selectionne { background:var(--panneau2);
  outline:1px solid var(--vert-fonce); }
@media (min-width:721px) {
  #onglet-economie th:nth-child(6), #onglet-economie td:nth-child(6) {
    display:table-cell; }
}
@media (min-width:1021px) {
  .avec-apercu {
    grid-template-columns:minmax(0,1fr) minmax(260px,380px); }
  .apercu-discord { position:sticky; top:5.5rem; }
}

/* Espacements uniformisés du dashboard : une seule gouttière
   latérale (en-tête aligné sur le contenu), un seul écart entre
   blocs (16 px mobile, 20 px desktop), un seul padding de carte.
   Les titres de section respirent : séparation renforcée avant,
   écart resserré avec leur propre contenu. */
:root { --gouttiere:var(--espace-4); --gap-bloc:var(--espace-4);
  --padding-carte:var(--espace-4); }
main { padding:var(--gap-bloc) var(--gouttiere)
  calc(var(--espace-9) + var(--espace-4)); }
.barre { padding-inline:var(--gouttiere); }
.bouton-info { right:var(--gouttiere); bottom:var(--gouttiere); }
[dir="rtl"] .bouton-info { right:auto; left:var(--gouttiere); }
.coquille, .zone-panel, .disposition, .avec-apercu,
#vue-serveurs, #vue-dashboard, #vue-compte, .panneau, .panneaux {
  gap:var(--gap-bloc); }
.grille { gap:var(--espace-4); }
.carte { padding:var(--padding-carte); gap:var(--espace-4); }
.serveur { padding:var(--padding-carte); }
.serveur .texte-principal { line-height:1.25; }
#bloc-sans-bot { display:flex; flex-direction:column;
  gap:var(--espace-3); margin-top:var(--espace-2); }
#bloc-sans-bot[hidden] { display:none; }
#titre-serveurs, #nom-serveur, #titre-compte {
  font-size:1.5rem; line-height:1.25; }
.carte h3, #bloc-sans-bot h3 { font-size:var(--texte-l);
  line-height:1.25; }
.rail-contenu { padding:var(--espace-2) var(--espace-4);
  scroll-padding-inline:var(--espace-4); }
.onglets-contenu { padding:var(--espace-2) var(--espace-4);
  scroll-padding-inline:var(--espace-4); }
.entete-module { gap:var(--espace-3); }
.centre { margin:0 auto; }
.profil-compte, .confirmation { gap:var(--espace-4); }
.section-repliable { padding-inline:var(--padding-carte); }
#liste-modules { display:flex; flex-direction:column;
  gap:var(--espace-4); }
.module + .module { margin-top:0; }
.liste li { padding:var(--espace-2) 0; gap:var(--espace-3); }
.liste li:first-child { padding-top:0; }
.liste li:last-child { padding-bottom:0; border-bottom:0; }
.tableau table { font-size:var(--texte-s); }
th, td { padding:var(--espace-2); }
@media (min-width:721px) {
  .tableau table { font-size:1rem; }
  th, td { padding:var(--espace-2) var(--espace-3); }
}
th:first-child, td:first-child { padding-left:0; }
th:last-child, td:last-child { padding-right:0; }
.barre-enregistrer { bottom:var(--espace-4); }
.barre-enregistrer .etat-modifie { padding-left:var(--espace-2); }
@media (min-width:721px) {
  :root { --gouttiere:var(--espace-6);
    --padding-carte:var(--espace-5); }
  /* En-tête aligné sur la colonne de contenu centrée. */
  .barre { padding-inline:max(var(--gouttiere),
    calc((100% - var(--largeur-dashboard)) / 2 + var(--gouttiere))); }
  .centre { margin:0 auto; }
}
@media (min-width:861px) {
  :root { --gap-bloc:var(--espace-5); }
  /* Rail et onglets collants : en-tête (61 px) + écart de bloc. */
  .rail, .onglets { top:calc(3.8125rem + var(--gap-bloc));
    max-height:calc(100dvh - 3.8125rem - var(--gap-bloc)
      - var(--espace-5)); }
  .rail-contenu { padding:var(--espace-3) var(--espace-2);
    align-items:center; scroll-padding-block:var(--espace-3);
    scroll-padding-inline:0; }
  .rail-liste { align-items:center; }
  .onglets-contenu { padding:var(--espace-3);
    scroll-padding-block:var(--espace-3);
    scroll-padding-inline:0; }
  .onglets button { padding-inline:var(--espace-3); }
}
@media (min-width:1021px) {
  .apercu-discord { top:calc(3.8125rem + var(--gap-bloc)); }
}
/* Sélection de serveur : pas de rail glissant, la liste prend
   toute la largeur (mobile comme desktop). */
.rail[hidden] { display:none; }
.coquille.sans-rail { grid-template-columns:minmax(0,1fr); }
/* Configuration : barre de sauvegarde compacte sous le pouce,
   jamais sous le bouton info (place réservée à droite, à gauche
   en RTL), bouton sur une ligne, menus au-dessus d'elle. */
html { scroll-padding-bottom:calc(var(--cible) + var(--espace-6)); }
.barre-enregistrer { bottom:var(--gouttiere); z-index:40;
  width:calc(100% - var(--cible) - var(--espace-3));
  margin-inline-end:calc(var(--cible) + var(--espace-3));
  justify-content:space-between; gap:var(--espace-2); }
.barre-enregistrer .bouton { flex:none; width:auto;
  white-space:nowrap; }
.barre-enregistrer .etat-modifie { min-width:0; overflow:hidden;
  text-overflow:ellipsis; }
/* Scrolls imbriqués : le doigt n'est jamais piégé. Les listes de
   la page chaînent vers le défilement principal en bout de course,
   les barres horizontales ne capturent que l'axe horizontal ;
   seuls les menus/panneaux en superposition contiennent. */
html, .tableau-contenu, .modale-contenu {
  overscroll-behavior:auto; }
.rail-contenu, .onglets-contenu, .selecteur-contenu {
  overscroll-behavior-x:contain; overscroll-behavior-y:auto; }
.selecteur-liste-contenu, .liste-options-contenu {
  overscroll-behavior:contain; }

/* Champs uniformes : label, description d'une ligne, champ. */
.aide-champ { display:block; color:var(--muet); font-weight:400;
  font-size:var(--texte-s); line-height:1.35;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.entete-carte { display:flex; gap:var(--espace-3);
  align-items:flex-start; justify-content:space-between;
  flex-wrap:wrap; }
.entete-carte > div { display:flex; flex-direction:column;
  gap:var(--espace-1); flex:1 1 14rem; min-width:0; }
.entete-carte .bouton { flex:none; }
.tableau-contenu { max-height:22rem; padding:0 var(--espace-3)
  var(--espace-2); }
.tableau td .texte-secondaire { display:block; }
.tableau td:last-child, .tableau th:last-child { text-align:right; }
.tableau td .danger { white-space:nowrap; }
#onglet-economie .tableau-contenu { max-height:24rem; }
/* Modales d'ajout/création : mère opaque, contenu fils défilant
   avec fondu, en-tête et actions toujours visibles. */
.voile-modale { z-index:50; }
.modale-formulaire { width:100%; max-width:36rem;
  max-height:calc(100dvh - 2 * var(--espace-4));
  display:flex; flex-direction:column; overflow:hidden;
  background:var(--panneau); border:1px solid var(--bord-fort);
  border-radius:var(--rayon-l); box-shadow:var(--ombre);
  animation:apparition 200ms ease both; }
.modale-entete { flex:none; display:flex; gap:var(--espace-3);
  align-items:flex-start; justify-content:space-between;
  padding:var(--espace-4) var(--espace-4) var(--espace-3);
  border-bottom:1px solid var(--bord); }
.modale-entete > div { display:flex; flex-direction:column;
  gap:var(--espace-1); min-width:0; }
.modale-entete h3 { color:var(--vert-clair);
  font-size:var(--texte-l); }
.modale-fermer { flex:none; width:var(--cible);
  height:var(--cible); min-height:var(--cible); padding:0;
  border-radius:50%; font-size:1rem; }
.modale-contenu { flex:1; min-height:0; overflow-y:auto;
  overscroll-behavior:contain;
  padding:var(--espace-4) var(--espace-4) var(--espace-6);
  scroll-padding-block:var(--espace-3); }
.modale-actions { flex:none; margin:0;
  padding:var(--espace-3) var(--espace-4) var(--espace-4);
  border-top:1px solid var(--bord); }
/* Modules dans la configuration générale : cartes évidentes,
   état lisible d'un coup d'œil, interrupteur à droite. */
.liste-modules-config { display:grid; gap:var(--espace-2);
  grid-template-columns:minmax(0,1fr); }
label.case.module-carte { margin:0; width:100%; min-width:0;
  justify-content:space-between; gap:var(--espace-3);
  padding:var(--espace-3); border:1px solid var(--bord);
  border-radius:var(--rayon-m); background:var(--panneau2); }
label.case.module-carte:has(input:checked) {
  border-color:var(--bord-vert); }
.module-texte { display:flex; flex-direction:column;
  gap:var(--espace-1); flex:1; min-width:0; }
.module-etat { flex:none; font-size:var(--texte-s);
  font-weight:700; color:var(--muet); }
label.case.module-carte:has(input:checked) .module-etat {
  color:var(--vert-clair); }
@media (min-width:721px) {
  .liste-modules-config {
    grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr)); }
  .modale-contenu { padding-inline:var(--espace-5); }
  .modale-entete, .modale-actions { padding-inline:var(--espace-5); }
}
"""

_CSS = _CSS_BASE + _CSS_SPECIFIQUE




# JS du dashboard (aucun son, aucun asset externe).
_JS = r"""
const etat = { csrf: null, serveurId: null, config: null,
  serveurs: [], inviteUrl: null, moduleActuel: "configuration",
  structure: { roles: [], channels: [], bot: {} } };
const MODULES = ["configuration", "economie", "boutique", "salaires",
  "annonce", "modules"];
// En local le panel vit sous /admin, sur l'hôte admin à la racine.
const BASE_PANEL = location.pathname.startsWith("/admin") ? "/admin" : "";
const $ = (id) => document.getElementById(id);
// Langue de la page (posée par le serveur : ?lang=, cookie,
// Accept-Language). Les messages dynamiques suivent en FR/EN ; les
// autres langues retombent sur le français, comme les textes serveur
// sans traduction catalogue.
const LANGUE_PAGE = document.documentElement.lang || "fr";
const LOCALE_PAGE = LANGUE_PAGE === "en" ? "en-GB" : LANGUE_PAGE;
const T = (fr, en) => (LANGUE_PAGE === "en" ? en : fr);
const nombre = (v) => Number(v || 0).toLocaleString(LOCALE_PAGE);
// Dates toujours dans le fuseau du navigateur de l'utilisateur.
const formaterDate = (iso) => new Intl.DateTimeFormat(LOCALE_PAGE, {
  dateStyle: "long", timeStyle: "short"}).format(new Date(iso));
const formaterRelatif = (iso) => new Intl.RelativeTimeFormat(LOCALE_PAGE, {
  numeric: "auto"}).format(
  Math.round((new Date(iso) - Date.now()) / 3600000), "hour");

// Création d'éléments : le texte passe toujours par textContent,
// jamais par innerHTML, donc aucun contenu serveur ne peut injecter du HTML.
function el(tag, texte, classe) {
  const noeud = document.createElement(tag);
  if (texte !== undefined && texte !== null) noeud.textContent = String(texte);
  if (classe) noeud.className = classe;
  return noeud;
}

// Confirmation maison (modale dans le thème, jamais confirm natif).
let resoudreConfirmation = null;
function confirmer(texte, libelleOk) {
  return new Promise((resoudre) => {
    resoudreConfirmation = resoudre;
    $("confirmation-modale-titre").textContent =
      T("Confirmer", "Confirm");
    $("confirmation-modale-texte").textContent = texte;
    $("confirmation-modale-ok").textContent =
      libelleOk || T("Confirmer", "Confirm");
    $("voile-confirmation").hidden = false;
    $("confirmation-modale-annuler").focus();
  });
}
function fermerConfirmation(reponse) {
  $("voile-confirmation").hidden = true;
  if (resoudreConfirmation) resoudreConfirmation(reponse);
  resoudreConfirmation = null;
}
function brancherConfirmation() {
  $("confirmation-modale-ok").addEventListener("click",
    () => fermerConfirmation(true));
  $("confirmation-modale-annuler").addEventListener("click",
    () => fermerConfirmation(false));
  $("voile-confirmation").addEventListener("click", (e) => {
    if (e.target === e.currentTarget) fermerConfirmation(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("voile-confirmation").hidden) {
      fermerConfirmation(false);
    }
  });
}

// Sélecteurs de rôles et salons façon panel : recherche dans la liste
// complète du serveur, chips retirables, couleurs de rôles, icônes de
// types de salons, alerte si le rôle du bot est trop bas pour appliquer
// un rôle choisi. La valeur part dans le champ caché d'origine (nom pour
// les rôles de config, ID sinon), donc les envois existants ne changent pas.
const selecteurs = new Map();
const ICONES_SALON = { text: "#", news: "📢", forum: "🗂", voice: "🔊",
  stage: "🎙", category: "📁", thread: "🧵" };
const normaliserTexte = (t) => String(t || "").toLowerCase()
  .normalize("NFD").replace(/[\u0300-\u036f]/g, "");

function optionsSelecteur(sel) {
  const structure = etat.structure || { roles: [], channels: [] };
  if (sel.type === "role") return structure.roles || [];
  return (structure.channels || []).filter((salon) =>
    !sel.types.length || sel.types.includes(salon.type));
}

function valeurOption(sel, option) {
  return sel.valeur === "nom" ? option.name : option.id;
}

function normaliserValeurId(valeur) {
  // Rétroactivité : mentions (<#id>, <@&id>), entiers et espaces des
  // anciennes configs se résolvent en ID chaîne comparable.
  let texte = String(valeur === null || valeur === undefined
    ? "" : valeur).trim();
  for (const prefixe of ["<#", "<@&", "<@"]) {
    if (texte.startsWith(prefixe) && texte.endsWith(">")) {
      texte = texte.slice(prefixe.length, -1);
    }
  }
  return texte;
}

function normaliserNomRole(nom) {
  // Même tolérance que le serveur : double espace ou séparateur
  // voisin (•, ・, ·) dans un ancien réglage = même rôle.
  return String(nom || "").replace(/[・·∙]/g, "•")
    .replace(/\s*•\s*/g, "•")
    .split(/\s+/).filter(Boolean).join(" ");
}
function trouverOption(sel, valeur) {
  const cible = sel.valeur === "nom" ? String(valeur || "")
    : normaliserValeurId(valeur);
  const exacte = optionsSelecteur(sel).find((option) =>
    String(valeurOption(sel, option)) === cible);
  if (exacte || sel.valeur !== "nom") return exacte || null;
  const cibleNorm = normaliserNomRole(cible);
  const candidats = optionsSelecteur(sel).filter((option) =>
    normaliserNomRole(option.name) === cibleNorm);
  return candidats.length === 1 ? candidats[0] : null;
}

function optionIntrouvable(sel, valeur) {
  const id = normaliserValeurId(valeur);
  const nomResolu = (etat.nomsResolus || {})[sel.cible];
  if (nomResolu) return { id: id, name: nomResolu };
  return { id: id, name: id, introuvable: true };
}

function synchroniserSelecteur(sel) {
  const champ = $(sel.cible);
  if (sel.multiple) {
    champ.value = JSON.stringify(sel.selection.map((o) => o.id));
  } else {
    champ.value = sel.selection.length
      ? valeurOption(sel, sel.selection[0]) : "";
  }
  rendreChips(sel);
  majAlerteSelecteur(sel);
}

function rendreChips(sel) {
  sel.contenu.querySelectorAll(".chip").forEach((chip) => chip.remove());
  for (const option of sel.selection) {
    const chip = el("span", null,
      "chip" + (option.introuvable ? " introuvable" : ""));
    if (sel.type === "role") {
      const pastille = el("span", null, "pastille-role");
      if (/^#[0-9a-f]{6}$/i.test(option.color || "")) {
        pastille.style.background = option.color;
      }
      pastille.setAttribute("aria-hidden", "true");
      chip.appendChild(pastille);
    } else {
      const icone = el("span", ICONES_SALON[option.type] || "#",
                       "icone-salon");
      icone.setAttribute("aria-hidden", "true");
      chip.appendChild(icone);
    }
    chip.appendChild(el("span", option.name));
    const retirer = el("button", "✕", "chip-retirer");
    retirer.type = "button";
    retirer.setAttribute("aria-label",
      T("Retirer ", "Remove ") + option.name);
    retirer.addEventListener("click", () => {
      sel.selection = sel.selection.filter((o) => o !== option);
      synchroniserSelecteur(sel);
      sel.recherche.focus();
    });
    chip.appendChild(retirer);
    sel.contenu.insertBefore(chip, sel.recherche);
  }
  sel.recherche.placeholder = sel.selection.length && !sel.multiple
    ? "" : (sel.type === "role"
      ? T("Rechercher un rôle…", "Search roles…")
      : T("Rechercher un salon…", "Search channels…"));
}

function majAlerteSelecteur(sel) {
  if (sel.type !== "role") { sel.alerte.hidden = true; return; }
  const bot = (etat.structure || {}).bot || {};
  const tropHauts = sel.selection.filter((o) => o.trop_haut);
  if (tropHauts.length) {
    sel.alerte.textContent = "⚠ " + T(
      "BoukiBot ne pourra pas appliquer " +
      tropHauts.map((o) => "« " + o.name + " »").join(", ") +
      " : son rôle est en dessous. Place le rôle de BoukiBot tout en " +
      "haut dans Paramètres du serveur > Rôles.",
      "BoukiBot will not be able to apply " +
      tropHauts.map((o) => "“" + o.name + "”").join(", ") +
      ": its role is below it. Move BoukiBot's role to the very top " +
      "in Server Settings > Roles.");
    sel.alerte.hidden = false;
  } else if (sel.selection.length && bot.can_manage_roles === false) {
    sel.alerte.textContent = "⚠ " + T(
      "BoukiBot n'a pas la permission « Gérer les rôles » : il ne " +
      "pourra pas appliquer les rôles choisis.",
      "BoukiBot lacks the “Manage Roles” permission: it will not be " +
      "able to apply the chosen roles.");
    sel.alerte.hidden = false;
  } else {
    sel.alerte.hidden = true;
  }
}

function majAlerteHierarchie() {
  const zone = $("alerte-hierarchie");
  if (!zone) return;
  const bot = (etat.structure || {}).bot || {};
  if (bot.can_manage_roles === false) {
    zone.textContent = "⚠ " + T(
      "BoukiBot n'a pas la permission « Gérer les rôles » sur ce " +
      "serveur : il ne pourra pas appliquer les rôles choisis ici.",
      "BoukiBot lacks the “Manage Roles” permission on this server: " +
      "it will not be able to apply roles chosen here.");
    zone.hidden = false;
  } else if (bot.tout_en_haut === false) {
    zone.textContent = "⚠ " + T(
      "Le rôle de BoukiBot" +
      (bot.top_role_name ? " (« " + bot.top_role_name + " »)" : "") +
      " n'est pas tout en haut de la hiérarchie : il ne pourra pas " +
      "appliquer les rôles placés au-dessus de lui. Place son rôle " +
      "tout en haut dans Paramètres du serveur > Rôles.",
      "BoukiBot's role" +
      (bot.top_role_name ? " (“" + bot.top_role_name + "”)" : "") +
      " is not at the very top of the hierarchy: it will not be able " +
      "to apply roles placed above it. Move its role to the very top " +
      "in Server Settings > Roles.");
    zone.hidden = false;
  } else {
    zone.hidden = true;
  }
}

function fermerListe(sel) {
  sel.liste.hidden = true;
  sel.recherche.setAttribute("aria-expanded", "false");
  sel.recherche.removeAttribute("aria-activedescendant");
  sel.actif = -1;
}

function rendreListe(sel) {
  const q = normaliserTexte(sel.recherche.value.trim());
  const deja = new Set(sel.selection.map((o) => o.id));
  sel.visibles = optionsSelecteur(sel).filter((option) => {
    if (sel.multiple && deja.has(option.id)) return false;
    if (!q) return true;
    return normaliserTexte(option.name).includes(q) ||
      normaliserTexte(option.category_name).includes(q);
  }).slice(0, 100);
  sel.listeContenu.replaceChildren();
  if (!optionsSelecteur(sel).length) {
    sel.listeContenu.appendChild(el("li",
      T("Liste indisponible pour le moment, rouvre le serveur.",
        "List unavailable right now, reopen the server."),
      "selecteur-vide"));
  } else if (!sel.visibles.length) {
    sel.listeContenu.appendChild(el("li",
      sel.type === "role"
        ? T("Aucun rôle ne correspond.", "No role matches.")
        : T("Aucun salon ne correspond.", "No channel matches."),
      "selecteur-vide"));
  }
  sel.visibles.forEach((option, index) => {
    const li = el("li", null, "selecteur-option");
    li.id = sel.cible + "-option-" + index;
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected",
      String(deja.has(option.id) || index === sel.actif));
    if (sel.type === "role") {
      const pastille = el("span", null, "pastille-role");
      if (/^#[0-9a-f]{6}$/i.test(option.color || "")) {
        pastille.style.background = option.color;
      }
      pastille.setAttribute("aria-hidden", "true");
      li.appendChild(pastille);
    } else {
      const icone = el("span", ICONES_SALON[option.type] || "#",
                       "icone-salon");
      icone.setAttribute("aria-hidden", "true");
      li.appendChild(icone);
    }
    li.appendChild(el("span", option.name));
    if (option.category_name) {
      li.appendChild(el("span", option.category_name,
                          "muet texte-secondaire"));
    }
    if (option.trop_haut) {
      li.appendChild(el("span",
        "⚠ " + T("au-dessus du bot", "above the bot"),
        "avertissement"));
    }
    if (deja.has(option.id)) {
      li.appendChild(el("span", "✓", "muet"));
    }
    li.addEventListener("mousedown", (e) => {
      e.preventDefault();
      choisirOption(sel, option);
    });
    li.addEventListener("mouseenter", () => {
      sel.actif = index;
      marquerListe(sel);
    });
    sel.listeContenu.appendChild(li);
  });
  document.dispatchEvent(new CustomEvent("bouki:menu-ouvert",
    { detail: sel.cible }));
  const rectSel = sel.boite.getBoundingClientRect();
  const dispoBasSel = window.innerHeight - rectSel.bottom - 12;
  const dispoHautSel = rectSel.top - 12;
  const versHautSel = dispoBasSel < 288 && dispoHautSel > dispoBasSel;
  sel.liste.classList.toggle("vers-haut", versHautSel);
  sel.liste.style.maxHeight = Math.max(120, Math.min(288,
    window.innerHeight * 0.6,
    versHautSel ? dispoHautSel : dispoBasSel)) + "px";
  sel.liste.hidden = false;
  sel.recherche.setAttribute("aria-expanded", "true");
  if (sel.actif >= sel.visibles.length) sel.actif = sel.visibles.length - 1;
  marquerListe(sel);
}

function marquerListe(sel) {
  Array.from(sel.liste.querySelectorAll(".selecteur-option"))
    .forEach((li, index) => {
      const deja = sel.visibles[index] &&
        sel.selection.some((o) => o.id === sel.visibles[index].id);
      li.setAttribute("aria-selected",
        String(Boolean(deja) || index === sel.actif));
      if (index === sel.actif) {
        sel.recherche.setAttribute("aria-activedescendant", li.id);
        li.scrollIntoView({ block: "nearest" });
      }
    });
  if (sel.actif < 0) sel.recherche.removeAttribute("aria-activedescendant");
}

function choisirOption(sel, option) {
  if (sel.multiple) {
    if (!sel.selection.some((o) => o.id === option.id)) {
      sel.selection.push(option);
    }
    sel.recherche.value = "";
    synchroniserSelecteur(sel);
    rendreListe(sel);
  } else {
    sel.selection = [option];
    sel.recherche.value = "";
    synchroniserSelecteur(sel);
    fermerListe(sel);
  }
  sel.recherche.focus();
}

function definirSelection(sel, valeurs) {
  sel.selection = (valeurs || []).filter(Boolean).map((valeur) =>
    trouverOption(sel, valeur) || optionIntrouvable(sel, valeur));
  synchroniserSelecteur(sel);
}

function majSelecteursDepuisChamps() {
  for (const sel of selecteurs.values()) {
    if (sel.multiple) continue;
    const valeur = $(sel.cible).value;
    sel.selection = valeur
      ? [trouverOption(sel, valeur) || optionIntrouvable(sel, valeur)]
      : [];
    rendreChips(sel);
    majAlerteSelecteur(sel);
  }
}

function viderSelecteur(cible) {
  const sel = selecteurs.get(cible);
  if (!sel) return;
  sel.selection = [];
  sel.recherche.value = "";
  synchroniserSelecteur(sel);
}

function initSelecteurs() {
  document.querySelectorAll("[data-selecteur]").forEach((racine) => {
    const cible = racine.dataset.cible;
    const sel = {
      racine: racine, cible: cible, type: racine.dataset.selecteur,
      valeur: racine.dataset.valeur || "id",
      multiple: racine.dataset.multiple === "1",
      types: (racine.dataset.types || "").split(",").filter(Boolean),
      selection: [], visibles: [], actif: -1,
    };
    sel.boite = el("div", null, "selecteur-boite");
    sel.contenu = el("div", null, "selecteur-contenu");
    sel.boite.appendChild(sel.contenu);
    sel.recherche = el("input", null, "selecteur-recherche");
    sel.recherche.type = "text";
    sel.recherche.autocomplete = "off";
    sel.recherche.setAttribute("role", "combobox");
    sel.recherche.setAttribute("aria-expanded", "false");
    sel.recherche.setAttribute("aria-controls", cible + "-liste");
    sel.recherche.setAttribute("aria-autocomplete", "list");
    const etiquette = $(cible + "-etiquette");
    if (etiquette) {
      sel.recherche.setAttribute("aria-labelledby", etiquette.id);
    }
    sel.liste = el("div", null, "selecteur-liste");
    sel.liste.id = cible + "-liste";
    sel.listeContenu = el("ul", null, "selecteur-liste-contenu");
    sel.listeContenu.setAttribute("role", "listbox");
    if (sel.multiple) {
      sel.listeContenu.setAttribute("aria-multiselectable", "true");
    }
    sel.liste.appendChild(sel.listeContenu);
    sel.liste.hidden = true;
    sel.alerte = el("p", null, "selecteur-alerte");
    sel.alerte.setAttribute("role", "alert");
    sel.alerte.hidden = true;
    sel.contenu.appendChild(sel.recherche);
    racine.append(sel.boite, sel.liste, sel.alerte);
    sel.boite.addEventListener("click", () => sel.recherche.focus());
    sel.recherche.addEventListener("focus", () => rendreListe(sel));
    sel.recherche.addEventListener("input", () => {
      sel.actif = 0;
      rendreListe(sel);
    });
    sel.recherche.addEventListener("blur", () => {
      setTimeout(() => fermerListe(sel), 120);
    });
    sel.recherche.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (sel.liste.hidden) { rendreListe(sel); return; }
        if (!sel.visibles.length) return;
        const sens = e.key === "ArrowDown" ? 1 : -1;
        sel.actif = (sel.actif + sens + sel.visibles.length) %
          sel.visibles.length;
        marquerListe(sel);
      } else if (e.key === "Enter") {
        if (!sel.liste.hidden && sel.actif >= 0 &&
            sel.visibles[sel.actif]) {
          e.preventDefault();
          choisirOption(sel, sel.visibles[sel.actif]);
        }
      } else if (e.key === "Escape") {
        fermerListe(sel);
      } else if (e.key === "Backspace" && !sel.recherche.value &&
                 sel.selection.length) {
        sel.selection.pop();
        synchroniserSelecteur(sel);
      }
    });
    selecteurs.set(cible, sel);
    rendreChips(sel);
  });
  document.addEventListener("click", (e) => {
    for (const sel of selecteurs.values()) {
      if (!sel.racine.contains(e.target)) fermerListe(sel);
    }
  });
  document.addEventListener("bouki:menu-ouvert", (e) => {
    for (const sel of selecteurs.values()) {
      if (e.detail !== sel.cible) fermerListe(sel);
    }
  });
}

async function chargerStructure() {
  try {
    etat.structure = await api(base() + "/structure");
  } catch (e) {
    etat.structure = { roles: [], channels: [], bot: {} };
    message(T("Liste des rôles et salons indisponible : ",
              "Role and channel list unavailable: ") + e.message,
            "erreur");
  }
  majAlerteHierarchie();
  majSelecteursDepuisChamps();
  return Boolean((etat.structure.roles || []).length ||
                 (etat.structure.channels || []).length);
}


// Brouillon local des modifications en cours, par serveur et module :
// un F5 retrouve la page (deep-link) et les champs non enregistrés.
// Stockage local uniquement, effacé à l'enregistrement du formulaire.
let minuteurBrouillon = null;
function cleBrouillon(module) {
  return "boukibot_brouillon_" + etat.serveurId + "_" +
    (module || etat.moduleActuel);
}
const FORMULAIRES_MODALES = { economie: "form-ajustement",
  boutique: "form-item", salaires: "form-salaire" };
function zonesBrouillon(module) {
  const nom = module || etat.moduleActuel;
  const zones = [$("onglet-" + nom)];
  if (FORMULAIRES_MODALES[nom]) zones.push($(FORMULAIRES_MODALES[nom]));
  return zones.filter(Boolean);
}
function champsBrouillon(module) {
  const zones = zonesBrouillon(module);
  if (!zones.length) return [];
  return zones.flatMap((zone) => Array.from(zone.querySelectorAll(
    "input[id], textarea[id]"))).filter((champ) =>
    (champ.type !== "hidden" || champ.dataset.brouillon) &&
    champ.type !== "search" &&
    champ.id !== "confirmation-saisie" &&
    !champ.classList.contains("selecteur-recherche"));
}
function sauverBrouillon() {
  if (!etat.serveurId) return;
  const champs = {};
  for (const champ of champsBrouillon()) {
    champs[champ.id] = champ.type === "checkbox"
      ? { checked: champ.checked } : { value: champ.value };
  }
  const sels = {};
  for (const sel of selecteurs.values()) {
    if (zonesBrouillon().some((zone) => zone.contains(sel.racine))) {
      sels[sel.cible] = sel.selection.map((o) =>
        sel.multiple ? o.id : valeurOption(sel, o));
    }
  }
  try {
    localStorage.setItem(cleBrouillon(), JSON.stringify(
      { champs: champs, selecteurs: sels, ts: Date.now() }));
  } catch (e) { /* stockage refusé : pas de brouillon */ }
}
function planifierBrouillon() {
  clearTimeout(minuteurBrouillon);
  minuteurBrouillon = setTimeout(sauverBrouillon, 300);
}
function effacerBrouillon(module) {
  if (!etat.serveurId) return;
  try { localStorage.removeItem(cleBrouillon(module)); }
  catch (e) { /* idem */ }
}
function restaurerBrouillon(module) {
  if (!etat.serveurId) return false;
  let brouillon = null;
  try {
    brouillon = JSON.parse(
      localStorage.getItem(cleBrouillon(module)) || "null");
  } catch (e) { brouillon = null; }
  if (!brouillon || typeof brouillon !== "object") return false;
  let restaure = false;
  for (const [id, valeur] of Object.entries(brouillon.champs || {})) {
    const champ = $(id);
    if (!champ || !valeur || typeof valeur !== "object") continue;
    if (champ.type === "checkbox" && typeof valeur.checked === "boolean") {
      champ.checked = valeur.checked;
      restaure = true;
    } else if (typeof valeur.value === "string" &&
               champ.value !== valeur.value) {
      if (champ.dataset.brouillon) {
        window.BoukiListes.definir(id, valeur.value);
      } else {
        champ.value = valeur.value;
      }
      restaure = true;
    }
  }
  for (const [cible, valeurs] of
       Object.entries(brouillon.selecteurs || {})) {
    const sel = selecteurs.get(cible);
    if (sel && Array.isArray(valeurs)) {
      definirSelection(sel, valeurs);
      restaure = true;
    }
  }
  if (restaure) {
    if ((module || etat.moduleActuel) === "configuration") {
      $("config-modifiee").hidden = false;
      $("barre-enregistrer-config").hidden = false;
    }
    majApercuAnnonce();
    // Pas de toast : la barre « Non enregistré » signale déjà le
    // brouillon restauré, sans info de routine à fermer.
  }
  return restaure;
}
function brancherBrouillon() {
  document.querySelectorAll(
    "#vue-dashboard form, .modale-formulaire").forEach((formulaire) => {
    formulaire.addEventListener("input", planifierBrouillon);
    formulaire.addEventListener("change", planifierBrouillon);
  });
  // Les chips des sélecteurs ne déclenchent pas d'input : on écoute les
  // clics dans les panneaux (choix/retrait) pour resauver après coup.
  document.addEventListener("click", (e) => {
    if (e.target.closest(".selecteur")) planifierBrouillon();
  });
}

function afficherUtilisateur(user) {
  const pseudo = user.global_name || user.username || "";
  $("utilisateur").textContent = pseudo;
  $("compte-pseudo").textContent = pseudo;
  $("compte-username").textContent = user.username
    ? "@" + user.username : "";
  const url = user.avatar_url &&
    user.avatar_url.startsWith("https://cdn.discordapp.com/")
    ? user.avatar_url : null;
  for (const [imgId, initId] of [["avatar-utilisateur", "avatar-initiales"],
      ["compte-avatar", "compte-initiales"]]) {
    const img = $(imgId);
    const init = $(initId);
    if (url) {
      img.src = url;
      img.hidden = false;
      init.hidden = true;
    } else {
      img.hidden = true;
      img.removeAttribute("src");
      init.textContent = initiales(pseudo);
      init.hidden = false;
    }
  }
  $("btn-compte").hidden = false;
  $("btn-deconnexion").hidden = false;
}

function ouvrirCompte(pousser) {
  montrer("vue-compte");
  if (pousser !== false) {
    const url = BASE_PANEL + "/compte" + location.search;
    if (location.pathname + location.search !== url) {
      history.pushState({ compte: true }, "", url);
    }
  }
  chargerMesDonnees().catch(() => {});
}


// Notifications empilées façon bingo, style BoukiBot : icône,
// titre principal, texte secondaire sur une ligne, barre de
// progression, pause au survol/focus, fermeture auto et manuelle.
const ICONES_TOAST = { succes: "✓", erreur: "✕",
  attention: "!" };
function fermerToast(toast) {
  if (!toast || toast.dataset.fermeture === "1") return;
  toast.dataset.fermeture = "1";
  toast.classList.add("sortie");
  const reduit = matchMedia("(prefers-reduced-motion: reduce)").matches;
  setTimeout(() => toast.remove(), reduit ? 0 : 260);
}
function message(texte, type) {
  const conteneur = $("message");
  if (!texte) {
    conteneur.querySelectorAll(".toast").forEach(fermerToast);
    return;
  }
  // Pas de toast « info » de routine : erreurs, warnings et
  // succès d'action utilisateur seulement.
  const genre = ["succes", "erreur", "attention"].includes(type)
    ? type : "attention";
  const propre = String(texte)
    .replace(/^(Erreur|Succès|Error|Success)\s*:\s*/i, "");
  // Doublon identique déjà visible : ne pas empiler.
  for (const existant of conteneur.querySelectorAll(".toast")) {
    if (existant.dataset.texte === propre) return;
  }
  const titres = {
    succes: T("Succès", "Success"), erreur: T("Erreur", "Error"),
    attention: T("Attention", "Warning") };
  const toast = el("div", null, "toast " + genre);
  toast.dataset.texte = propre;
  toast.setAttribute("role", genre === "erreur" ? "alert" : "status");
  const icone = el("span", null, "toast-icone");
  icone.textContent = ICONES_TOAST[genre];
  icone.setAttribute("aria-hidden", "true");
  const contenu = el("div", null, "toast-contenu");
  const titre = el("p", titres[genre], "toast-titre texte-principal");
  const secondaire = el("p", propre, "toast-texte texte-secondaire");
  secondaire.title = propre;
  contenu.append(titre, secondaire);
  const fermer = el("button", "✕", "toast-fermer");
  fermer.type = "button";
  fermer.setAttribute("aria-label",
    T("Fermer la notification", "Dismiss notification"));
  fermer.addEventListener("click", () => fermerToast(toast));
  const progression = el("span", null, "toast-progression");
  progression.setAttribute("aria-hidden", "true");
  toast.append(icone, contenu, fermer, progression);
  conteneur.appendChild(toast);
  // Maximum 4 visibles, les plus anciennes partent.
  const visibles = conteneur.querySelectorAll(".toast:not(.sortie)");
  for (let i = 0; i < visibles.length - 4; i++) fermerToast(visibles[i]);
  const duree = genre === "erreur" ? 8000 : 5000;
  progression.style.animationDuration = duree + "ms";
  let restant = duree, debut = Date.now(), minuteur = null;
  const demarrer = () => {
    debut = Date.now();
    minuteur = setTimeout(() => fermerToast(toast), restant);
  };
  const pause = () => {
    if (minuteur === null) return;
    clearTimeout(minuteur); minuteur = null;
    restant -= Date.now() - debut;
    toast.classList.add("en-pause");
  };
  const reprendre = () => {
    if (minuteur !== null || toast.dataset.fermeture === "1"
        || toast.classList.contains("agrandie")) return;
    toast.classList.remove("en-pause"); demarrer();
  };
  demarrer();
  // Clic : notification en grand, texte complet. Croix : ferme
  // sans agrandir. Minuteurs en pause tant qu'elle est agrandie.
  toast.tabIndex = 0;
  toast.setAttribute("aria-expanded", "false");
  toast.title = T("Cliquer pour afficher en grand",
    "Click to expand");
  const basculer = () => {
    const agrandie = toast.classList.toggle("agrandie");
    toast.setAttribute("aria-expanded", agrandie ? "true" : "false");
    if (agrandie) pause(); else reprendre();
  };
  toast.addEventListener("click", (e) => {
    if (e.target.closest(".toast-fermer")) return;
    basculer();
  });
  toast.addEventListener("keydown", (e) => {
    if (e.target.closest(".toast-fermer")) return;
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault(); basculer();
    } else if (e.key === "Escape"
        && toast.classList.contains("agrandie")) {
      basculer();
    }
  });
  toast.addEventListener("mouseenter", pause);
  toast.addEventListener("mouseleave", reprendre);
  toast.addEventListener("focusin", pause);
  toast.addEventListener("focusout", reprendre);
}

// État occupé d'un bouton pendant une action asynchrone (retour visuel,
// double envoi empêché), restauré ensuite.
function occuper(bouton, enCours) {
  if (!bouton) return;
  if (enCours) {
    bouton.dataset.texteInitial = bouton.textContent;
    bouton.dataset.desactiveInitial = bouton.disabled ? "1" : "";
    bouton.textContent = T("En cours…", "Working…");
    bouton.disabled = true;
    bouton.setAttribute("aria-busy", "true");
  } else {
    if (bouton.dataset.texteInitial) {
      bouton.textContent = bouton.dataset.texteInitial;
      delete bouton.dataset.texteInitial;
    }
    bouton.disabled = bouton.dataset.desactiveInitial === "1";
    delete bouton.dataset.desactiveInitial;
    bouton.removeAttribute("aria-busy");
  }
}

async function api(chemin, options) {
  const opts = options || {};
  opts.headers = Object.assign({}, opts.headers || {});
  const lecture = !opts.method || opts.method === "GET";
  if (!lecture) {
    opts.headers["X-CSRF-Token"] = etat.csrf || "";
    if (opts.body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
  }
  // Redéploiement (503) ou coupure réseau : les lectures réessaient
  // toutes seules avec attente croissante, la page se récupère sans F5.
  // Les écritures ne sont jamais rejouées (pas de double annonce).
  const delais = [1000, 2000, 4000, 8000, 15000];
  for (let tentative = 0; ; tentative++) {
    let reponse = null;
    try {
      reponse = await fetch(chemin, opts);
    } catch (e) {
      if (!lecture || tentative >= delais.length) {
        throw new Error(T(
          "Connexion au serveur impossible, réessaie dans un instant.",
          "Cannot reach the server, try again in a moment."));
      }
    }
    if (reponse) {
      let donnees = {};
      try { donnees = await reponse.json(); } catch (e) { donnees = {}; }
      if (reponse.ok) {
        if (tentative > 0) message(T("Connexion rétablie.",
          "Connection restored."), "succes");
        return donnees;
      }
      const transitoire = [502, 503, 504].includes(reponse.status);
      if (!lecture || !transitoire || tentative >= delais.length) {
        const erreur = new Error(donnees.error || T(
          "Une erreur est survenue, réessaie dans un instant.",
          "Something went wrong, try again in a moment."));
        erreur.statut = reponse.status;
        if (reponse.status === 401 && etat.csrf) sessionExpiree();
        throw erreur;
      }
    }
    message(T("Serveur en cours de redémarrage, reconnexion…",
              "Server restarting, reconnecting…"), "attention");
    await new Promise((resoudre) =>
      setTimeout(resoudre, delais[tentative]));
  }
}

function sessionExpiree() {
  // Le backend dit « non connecté » : on ne laisse pas un en-tête
  // utilisateur fantôme, retour propre à l'écran de connexion.
  etat.csrf = null;
  etat.serveurId = null;
  $("utilisateur").textContent = "";
  $("btn-compte").hidden = true;
  $("btn-deconnexion").hidden = true;
  $("coquille").hidden = true;
  montrer("vue-login");
  message(T("Ta session a expiré, reconnecte-toi avec Discord.",
            "Your session has expired, sign in again with Discord."),
          "erreur");
}

function montrer(vue) {
  $("chargement").hidden = true;
  for (const id of ["vue-login", "vue-serveurs", "vue-dashboard",
                    "vue-compte"]) {
    $(id).hidden = id !== vue;
  }
  $("coquille").hidden = vue === "vue-login";
  // Rail serveurs inutile dans le menu de sélection lui-même :
  // il ne sert qu'une fois dans un serveur (ou Mon compte).
  const enSelection = vue === "vue-serveurs";
  $("rail-serveurs").hidden = enSelection;
  $("coquille").classList.toggle("sans-rail", enSelection);
  // Catégories seulement quand un serveur est sélectionné :
  // sans serveur, seule la sélection de serveur s'affiche.
  const avecServeur = vue === "vue-dashboard" && Boolean(etat.serveurId);
  $("barre-modules").hidden = !avecServeur;
  document.querySelector(".zone-panel")
    .classList.toggle("sans-onglets", !avecServeur);
  marquerRail();
}

function initiales(nom) {
  return String(nom || "?").trim().split(/\s+/).slice(0, 2)
    .map((mot) => mot.charAt(0).toUpperCase()).join("") || "?";
}

function centrerRailServeur() {
  // Le serveur choisi doit être visible d'emblée dans le rail :
  // on fait défiler le seul contenu du rail (horizontal mobile,
  // vertical PC) pour le centrer, sans faire sauter la page.
  const contenu = document.querySelector(".rail-contenu");
  const bouton = document.querySelector(
    "#rail-liste .rail-bouton.actif");
  if (!contenu || !bouton || $("rail-serveurs").hidden ||
      $("coquille").hidden) return;
  requestAnimationFrame(() => {
    const zone = contenu.getBoundingClientRect();
    const cible = bouton.getBoundingClientRect();
    if (!zone.width || !zone.height) return;
    const doux = !window.matchMedia(
      "(prefers-reduced-motion: reduce)").matches;
    contenu.scrollTo({
      left: contenu.scrollLeft + cible.left - zone.left -
        (zone.width - cible.width) / 2,
      top: contenu.scrollTop + cible.top - zone.top -
        (zone.height - cible.height) / 2,
      behavior: doux ? "smooth" : "auto",
    });
  });
}

function marquerRail() {
  document.querySelectorAll("#rail-liste .rail-bouton").forEach((b) => {
    const actif = b.dataset.serveurId === etat.serveurId;
    b.classList.toggle("actif", actif);
    if (actif) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  const surCompte = !$("vue-compte").hidden;
  $("rail-accueil").classList.toggle("actif",
    !etat.serveurId && !surCompte);
  if (etat.serveurId) centrerRailServeur();
}

function rendreRail() {
  const rail = $("rail-liste");
  rail.replaceChildren();
  for (const serveur of etat.serveurs) {
    const nom = serveur.nom_serveur || serveur.name || serveur.id;
    const noeud = el(serveur.bot_present ? "button" : "a", null,
      "rail-bouton" + (serveur.bot_present ? "" : " sans-bot"));
    noeud.dataset.serveurId = serveur.id;
    noeud.title = serveur.bot_present ? nom
      : nom + T(" — ajouter BoukiBot", " — add BoukiBot");
    noeud.setAttribute("aria-label", noeud.title);
    if (serveur.icon_url) {
      const img = el("img"); img.src = serveur.icon_url; img.alt = "";
      img.loading = "lazy"; img.decoding = "async";
      img.width = 48; img.height = 48;
      noeud.appendChild(img);
    } else {
      noeud.appendChild(el("span", initiales(nom)));
    }
    if (serveur.bot_present) {
      noeud.type = "button";
      noeud.addEventListener("click", () =>
        ouvrirServeur(serveur.id, etat.moduleActuel));
    } else {
      noeud.href = serveur.invite_url || etat.inviteUrl || "#";
      noeud.appendChild(el("span", "+", "rail-badge-plus"));
    }
    // Pas de nom sous les icônes (ça casse l'alignement du rail) :
    // title au survol et aria-label suffisent.
    rail.appendChild(noeud);
  }
  if (etat.inviteUrl) $("rail-ajouter").href = etat.inviteUrl;
  marquerRail();
}

function urlPanel(serveurId, module) {
  const base = BASE_PANEL;
  const chemin = serveurId
    ? base + "/serveurs/" + encodeURIComponent(serveurId) + "/" +
      encodeURIComponent(module || "configuration")
    : (base || "/");
  return chemin + location.search;
}

function pousserUrl(serveurId, module) {
  const url = urlPanel(serveurId, module);
  if (location.pathname + location.search !== url) {
    history.pushState({ serveurId: serveurId, module: module }, "", url);
  }
}

function routeDepuisUrl() {
  if (/\/compte\/?$/.test(location.pathname)) return { compte: true };
  const m = location.pathname.match(
    /\/serveurs\/(\d{5,20})(?:\/([a-z]+))?\/?$/);
  if (!m) return null;
  return { serveurId: m[1],
           module: MODULES.includes(m[2]) ? m[2] : "configuration" };
}

function ouvrirSelection(pousser) {
  // Home du rail : retour à la sélection des serveurs, depuis
  // n'importe quelle vue (serveur, Mon compte). Affichage
  // immédiat, la liste se recharge ensuite en arrière-plan.
  etat.serveurId = null;
  montrer("vue-serveurs");
  if (pousser !== false) pousserUrl(null);
  window.scrollTo({ top: 0, behavior: "auto" });
  chargerServeurs().catch((e) => message(e.message, "erreur"));
}

async function chargerServeurs() {
  const liste = $("liste-serveurs");
  liste.setAttribute("aria-busy", "true");
  liste.replaceChildren(el("p", T("Chargement de tes serveurs…",
                                     "Loading your servers…"),
                           "etat-chargement"));
  let donnees;
  try { donnees = await api("/api/guilds"); }
  catch (e) {
    liste.replaceChildren(el("p", T("Chargement impossible : ", "Loading failed: ") +
      e.message, "etat-vide"));
    throw e;
  } finally { liste.removeAttribute("aria-busy"); }
  etat.serveurs = donnees.guilds || [];
  etat.inviteUrl = donnees.invite_url || null;
  rendreRail();
  liste.replaceChildren();
  const gerables = etat.serveurs.filter((x) => x.bot_present);
  const sansBot = etat.serveurs.filter((x) => !x.bot_present);
  $("aucun-serveur").hidden = gerables.length > 0;
  $("bloc-sans-bot").hidden = sansBot.length === 0;
  const listeSans = $("liste-sans-bot");
  listeSans.replaceChildren();
  for (const serveur of sansBot) {
    const lien = el("a", null, "serveur sans-bot bouton");
    lien.href = serveur.invite_url || etat.inviteUrl || "#";
    if (serveur.icon_url) {
      const img = el("img"); img.src = serveur.icon_url; img.alt = "";
      img.loading = "lazy"; img.decoding = "async";
      img.width = 48; img.height = 48;
      lien.appendChild(img);
    } else {
      lien.appendChild(el("span", initiales(serveur.name),
                          "serveur-initiales"));
    }
    // Icône + nom seulement : la section « Sans BoukiBot » dit
    // déjà l'action, gardée en aria-label pour les lecteurs d'écran.
    lien.setAttribute("aria-label",
      T("Ajouter BoukiBot à ", "Add BoukiBot to ") + serveur.name);
    lien.appendChild(el("strong", serveur.name, "texte-principal"));
    listeSans.appendChild(lien);
  }
  for (const serveur of gerables) {
    const bouton = el("button", null, "serveur");
    bouton.type = "button";
    if (serveur.icon_url) {
      const img = el("img");
      img.src = serveur.icon_url;
      img.alt = "";
      img.loading = "lazy"; img.decoding = "async";
      img.width = 48; img.height = 48;
      bouton.appendChild(img);
    } else {
      bouton.appendChild(el("span",
        initiales(serveur.nom_serveur || serveur.name),
        "serveur-initiales"));
    }
    const nom = serveur.nom_serveur || serveur.name;
    bouton.setAttribute("aria-label",
      T("Gérer ", "Manage ") + nom);
    bouton.appendChild(el("strong", nom, "texte-principal"));
    bouton.addEventListener("click", () => {
      ouvrirServeur(serveur.id, etat.moduleActuel);
    });
    liste.appendChild(bouton);
  }
  // Recherche seulement quand la liste devient longue à parcourir.
  $("bloc-recherche-serveur").hidden = etat.serveurs.length <= 6;
  filtrerServeurs();
  if (!etat.serveurId && $("vue-compte").hidden &&
      $("vue-dashboard").hidden) montrer("vue-serveurs");
  await chargerMesDonnees();
  return donnees;
}

async function chargerMesDonnees() {
  // Serveurs où le bot est présent (pas seulement gérables) : tout membre
  // connecté peut exporter/supprimer ses propres données.
  let serveurs = [];
  try {
    serveurs = (await api("/api/me/guilds")).guilds || [];
  } catch (e) { serveurs = []; }
  window.BoukiListes.definirOptions("mes-donnees-serveur",
    serveurs.map((serveur) => ({ valeur: serveur.id,
      libelle: serveur.name || serveur.id })));
  const aucun = serveurs.length === 0;
  $("mes-donnees-aucun").hidden = !aucun;
  $("btn-export-donnees").disabled = aucun;
  $("btn-supprimer-donnees").disabled = aucun;
}

function filtrerServeurs() {
  const champ = $("recherche-serveur");
  const q = normaliserTexte(champ ? champ.value.trim() : "");
  document.querySelectorAll(
    "#liste-serveurs .serveur, #liste-sans-bot .serveur"
  ).forEach((carte) => {
    carte.hidden = Boolean(q) &&
      !normaliserTexte(carte.textContent).includes(q);
  });
}

function baseMesDonnees() {
  const serveurId = $("mes-donnees-serveur").value;
  if (!serveurId) throw new Error(T("Choisis d'abord un serveur.",
                      "Choose a server first."));
  return "/api/guilds/" + encodeURIComponent(serveurId) + "/me";
}

async function ouvrirServeur(serveurId, module, pousser) {
  module = MODULES.includes(module) ? module : "configuration";
  try {
    const donnees = await api("/api/guilds/" + encodeURIComponent(serveurId));
    etat.serveurId = serveurId;
    etat.config = donnees.config;
    etat.nomsResolus = {
      "cfg-role-ping": donnees.config.role_ping_annonces_nom,
      "cfg-salon-annonces": donnees.config.salon_annonces_nom,
      "cfg-salon-logs": donnees.config.salon_logs_nom,
      "cfg-salon-posts": donnees.config.salon_posts_nom,
    };
    $("nom-serveur").textContent =
      donnees.config.nom_serveur || donnees.guild.name;
    remplirConfig(donnees.config, donnees.guild.name);
    majApercusEmojis();
    montrer("vue-dashboard");
    activerOnglet(module);
    if (pousser !== false) pousserUrl(serveurId, module);
    await chargerStructure();
    restaurerBrouillon(module);
  } catch (e) { message(e.message, "erreur"); }
}

function plurielParDefaut(nom) {
  return /[sxz]$/i.test(nom) ? nom : nom + "s";
}
function remplirConfig(config, nomDiscord) {
  window.BoukiListes.definir("cfg-langue", config.langue || "");
  window.BoukiListes.definir("cfg-mode",
    config.mode === "rp" ? "rp" : "normal");
  // Nom rempli dynamiquement depuis Discord, modifiable (retirer
  // des emojis par exemple) ; monnaie/pluriel/emoji par
  // défaut si non remplis.
  $("cfg-nom-serveur").value = config.nom_serveur || nomDiscord || "";
  $("cfg-nom-monnaie").value = config.nom_monnaie || "Pièce";
  $("cfg-pluriel-monnaie").value = config.nom_monnaie_pluriel ||
    plurielParDefaut($("cfg-nom-monnaie").value);
  $("cfg-monnaie").value = config.monnaie || "🪙";
  $("cfg-role-gerant").value = config.role_gerant || "";
  $("cfg-role-mafieux").value = config.role_mafieux || "";
  $("cfg-role-banque").value = config.role_banque || "";
  $("cfg-role-ping").value = config.role_ping_annonces || "";
  $("cfg-salon-annonces").value = config.salon_annonces || "";
  $("cfg-salon-logs").value = config.salon_logs || "";
  $("cfg-salon-posts").value = config.salon_posts || "";
  $("cfg-emoji-succes").value = config.emoji_worked || "";
  $("cfg-emoji-erreur").value = config.emoji_error || "";
  for (const nom of ["crime", "posts", "boutique", "salaires", "jeux"]) {
    $("cfg-mod-" + nom).checked = !config.modules || config.modules[nom] !== false;
  }
  for (const nom of ["boutique", "salaires"]) {
    $("maitre-" + nom).checked =
      !config.modules || config.modules[nom] !== false;
  }
  majSelecteursDepuisChamps();
  majEtatsModules();
  majNavModules();
}

function activerOnglet(nom, depuisUtilisateur) {
  if (!MODULES.includes(nom)) nom = "configuration";
  if (ONGLETS_MODULES[nom] && !moduleActif(nom)) nom = "configuration";
  etat.moduleActuel = nom;
  document.querySelectorAll(".onglets button").forEach((b) => {
    const actif = b.dataset.onglet === nom;
    b.classList.toggle("actif", actif);
    b.setAttribute("aria-selected", actif ? "true" : "false");
    b.tabIndex = actif ? 0 : -1;
  });
  for (const onglet of MODULES) {
    $("onglet-" + onglet).hidden = onglet !== nom;
  }
  const boutonActif = document.querySelector(
    ".onglets button.actif");
  const contenuOnglets = document.querySelector(".onglets-contenu");
  if (boutonActif && contenuOnglets &&
      !$("barre-modules").hidden) {
    const zone = contenuOnglets.getBoundingClientRect();
    const bouton = boutonActif.getBoundingClientRect();
    contenuOnglets.scrollTo({
      left: contenuOnglets.scrollLeft + bouton.left - zone.left -
        (zone.width - bouton.width) / 2,
      top: contenuOnglets.scrollTop + bouton.top - zone.top -
        (zone.height - bouton.height) / 2,
      behavior: "smooth",
    });
  }
  if (!etat.serveurId) {
    if (depuisUtilisateur && !$("coquille").hidden) {
      montrer("vue-serveurs");
      message(T("Choisis un serveur pour ouvrir ce module.",
                "Pick a server to open this module."), "attention");
    }
    return;
  }
  if (depuisUtilisateur && $("vue-dashboard").hidden)
    montrer("vue-dashboard");
  if (depuisUtilisateur) pousserUrl(etat.serveurId, nom);
  const chargeurs = { economie: chargerUsers, boutique: chargerItems,
                      salaires: chargerSalaires, modules: chargerModules };
  if (chargeurs[nom]) {
    chargeurs[nom]().catch((e) => message(e.message, "erreur"));
  }
  if (depuisUtilisateur) restaurerBrouillon(nom);
}


// Modales d'ajout/création : bouton -> modale, fermeture croix,
// Annuler, clic extérieur ou Échap, focus piégé puis rendu.
let modaleOuverte = null;
let declencheurModale = null;
function ouvrirModale(id, declencheur) {
  const voile = $(id);
  if (!voile) return;
  declencheurModale = declencheur || document.activeElement;
  modaleOuverte = voile;
  voile.hidden = false;
  const contenu = voile.querySelector(".modale-contenu");
  if (window.BoukiFondu && contenu) window.BoukiFondu.maj(contenu);
  const premier = voile.querySelector(
    ".modale-contenu input:not([type=hidden]):not([readonly]), " +
    ".modale-contenu .selecteur-recherche, .modale-fermer");
  if (premier) premier.focus();
}
function fermerModale(voile) {
  const cible = voile || modaleOuverte;
  if (!cible) return;
  cible.hidden = true;
  if (modaleOuverte === cible) modaleOuverte = null;
  if (declencheurModale && declencheurModale.focus)
    declencheurModale.focus();
  declencheurModale = null;
}
function brancherModales() {
  document.querySelectorAll("[data-ouvrir-modale]").forEach((bouton) => {
    bouton.addEventListener("click", () =>
      ouvrirModale(bouton.dataset.ouvrirModale, bouton));
  });
  document.querySelectorAll(".voile-modale").forEach((voile) => {
    voile.addEventListener("click", (e) => {
      if (e.target === voile ||
          e.target.closest("[data-fermer-modale]")) fermerModale(voile);
    });
    voile.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { fermerModale(voile); return; }
      if (e.key !== "Tab") return;
      const focusables = Array.from(voile.querySelectorAll(
        "button, input, textarea, [tabindex]")).filter((n) =>
        !n.disabled && n.type !== "hidden" && n.offsetParent !== null);
      if (!focusables.length) return;
      const premier = focusables[0];
      const dernier = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === premier) {
        e.preventDefault(); dernier.focus();
      } else if (!e.shiftKey && document.activeElement === dernier) {
        e.preventDefault(); premier.focus();
      }
    });
  });
}

// Modules désactivés : absents de la navigation, réactivables
// depuis la configuration générale. État lu dans etat.config.
const ONGLETS_MODULES = { boutique: "boutique", salaires: "salaires" };
function moduleActif(nom) {
  const modules = (etat.config || {}).modules;
  return !modules || modules[nom] !== false;
}
function majEtatsModules() {
  document.querySelectorAll("[data-etat-module]").forEach((zone) => {
    const champ = $("cfg-mod-" + zone.dataset.etatModule);
    const actif = champ ? champ.checked : true;
    zone.textContent = actif ? T("Actif", "On") : T("Désactivé", "Off");
  });
}
function majNavModules() {
  for (const [module, onglet] of Object.entries(ONGLETS_MODULES)) {
    const bouton = $("onglet-btn-" + onglet);
    if (bouton) bouton.hidden = !moduleActif(module);
  }
  document.querySelectorAll(".onglets .categorie").forEach((cat) => {
    const boutons = Array.from(
      cat.querySelectorAll("button[data-onglet]"));
    cat.hidden = boutons.length > 0 &&
      boutons.every((b) => b.hidden);
  });
  if (etat.moduleActuel && ONGLETS_MODULES[etat.moduleActuel] &&
      !moduleActif(etat.moduleActuel)) {
    activerOnglet("configuration", true);
  }
}

function base() { return "/api/guilds/" + encodeURIComponent(etat.serveurId); }

function ligneTableau(texte, colonnes) {
  const ligne = el("tr");
  const cellule = el("td", texte, "etat-vide");
  cellule.colSpan = colonnes;
  ligne.appendChild(cellule);
  return ligne;
}

async function chargerUsers() {
  const corps = $("table-users");
  corps.setAttribute("aria-busy", "true");
  let donnees;
  try { donnees = await api(base() + "/users"); }
  catch (e) {
    const ligne = el("tr");
    const cellule = el("td", T("Chargement impossible : ", "Loading failed: ") + e.message,
                       "etat-vide");
    cellule.colSpan = 6;
    ligne.appendChild(cellule);
    corps.replaceChildren(ligne);
    throw e;
  } finally { corps.removeAttribute("aria-busy"); }
  corps.replaceChildren();
  if (!donnees.users.length) {
    const ligne = el("tr");
    const cellule = el("td", T("Aucun membre en base pour le moment.",
                                 "No member in the database yet."),
                       "etat-vide");
    cellule.colSpan = 6;
    ligne.appendChild(cellule);
    corps.appendChild(ligne);
  }
  donnees.users.slice(0, 10).forEach((user, index) => {
    const ligne = el("tr");
    ligne.appendChild(el("td", index + 1));
    ligne.appendChild(el("td",
      user.display_name || user.username || T("Ancien membre", "Former member")));
    ligne.appendChild(el("td", nombre(user.cash)));
    ligne.appendChild(el("td", nombre(user.bank)));
    ligne.appendChild(el("td", nombre(user.total)));
    ligne.appendChild(el("td", nombre(user.items_count)));
    ligne.title = "ID : " + user.user_id +
      (user.solde_negatif
        ? T(" · solde négatif (plafonné à 0 au prochain ajustement)",
            " · negative balance (floored at 0 on next adjustment)")
        : "");
    ligne.addEventListener("click", () => {
      $("adj-user-id").value = user.user_id;
      corps.querySelectorAll("tr.selectionne").forEach((autre) =>
        autre.classList.remove("selectionne"));
      ligne.classList.add("selectionne");
      const choisi = $("adj-membre-choisi");
      choisi.textContent = T("Membre sélectionné : ",
        "Selected member: ") +
        (user.display_name || user.username ||
         T("Ancien membre", "Former member"));
      choisi.hidden = false;
      ouvrirModale("voile-solde", ligne);
      $("adj-cash").focus();
    });
    corps.appendChild(ligne);
  });
}

function ajouterTexteAvecEmojis(parent, texte) {
  // Émojis Discord personnalisés <:nom:id> / <a:nom:id> en image CDN,
  // le reste en texte (jamais d'innerHTML avec des données serveur).
  const motif = /<(a)?:([A-Za-z0-9_]{2,32}):(\d{5,20})>/g;
  let dernier = 0;
  for (const trouve of String(texte).matchAll(motif)) {
    if (trouve.index > dernier)
      parent.appendChild(document.createTextNode(
        String(texte).slice(dernier, trouve.index)));
    const img = el("img", null, "emoji-discord");
    img.src = "https://cdn.discordapp.com/emojis/" + trouve[3] +
      (trouve[1] ? ".gif" : ".png") + "?size=32";
    img.alt = ":" + trouve[2] + ":";
    img.title = ":" + trouve[2] + ":";
    img.loading = "lazy"; img.decoding = "async";
    img.width = 20; img.height = 20;
    img.onerror = () => img.replaceWith(
      document.createTextNode(trouve[0]));
    parent.appendChild(img);
    dernier = trouve.index + trouve[0].length;
  }
  if (dernier < String(texte).length)
    parent.appendChild(document.createTextNode(
      String(texte).slice(dernier)));
}

async function chargerItems() {
  const liste = $("liste-items");
  liste.setAttribute("aria-busy", "true");
    liste.replaceChildren(ligneTableau(T("Chargement des items…",
                                     "Loading items…"), 4));
  let donnees;
  try { donnees = await api(base() + "/items"); }
  catch (e) {
      liste.replaceChildren(ligneTableau(
      T("Chargement impossible : ", "Loading failed: ") + e.message, 4));
    throw e;
  } finally { liste.removeAttribute("aria-busy"); }
  liste.replaceChildren();
  if (!donnees.items.length) {
      liste.appendChild(ligneTableau(T("Aucun item pour le moment. Crée le " +
      "premier avec le bouton ci-dessus.",
      "No item yet. Create the first one with the button above."), 4));
  }
  for (const item of donnees.items) {
    const ligne = el("tr");
    const bloc = el("td");
    const titreItem = el("strong", null, "texte-principal");
    ajouterTexteAvecEmojis(titreItem, item.display_name || item.name);
    bloc.appendChild(titreItem);
    bloc.appendChild(el("span", item.name, "muet texte-secondaire"));
    if (item.description) {
      const descItem = el("span", null, "muet texte-secondaire");
      descItem.title = item.description;
      ajouterTexteAvecEmojis(descItem, item.description);
      bloc.appendChild(descItem);
    }
    ligne.appendChild(bloc);
    ligne.appendChild(el("td", nombre(item.price)));
    ligne.appendChild(el("td",
      item.amount_in_stock === "unlimited" ? T("illimité", "unlimited")
                                            : nombre(item.amount_in_stock)));
    const celluleAction = el("td");
    const supprimer = el("button", T("Supprimer", "Delete"), "danger");
    supprimer.type = "button";
    supprimer.addEventListener("click", async () => {
      if (!await confirmer(T("Supprimer définitivement l'item ",
                     "Permanently delete item ") + item.name +
                   T(" ? Il disparaîtra aussi des inventaires des " +
                     "membres.",
                     "? It will also disappear from members' " +
                     "inventories."),
                   T("Supprimer", "Delete"))) return;
      occuper(supprimer, true);
      try {
        await api(base() + "/items/" + encodeURIComponent(item.name),
                  { method: "DELETE" });
        message(T("Item supprimé.", "Item deleted."), "succes");
        await chargerItems();
      } catch (e) { message(e.message, "erreur"); }
      finally { occuper(supprimer, false); }
    });
    celluleAction.appendChild(supprimer);
    ligne.appendChild(celluleAction);
    liste.appendChild(ligne);
  }
}

async function chargerSalaires() {
  const liste = $("liste-salaires");
  liste.setAttribute("aria-busy", "true");
    liste.replaceChildren(ligneTableau(T("Chargement des salaires…",
                                     "Loading salaries…"), 3));
  let donnees;
  try { donnees = await api(base() + "/income-roles"); }
  catch (e) {
      liste.replaceChildren(ligneTableau(
      T("Chargement impossible : ", "Loading failed: ") + e.message, 3));
    throw e;
  } finally { liste.removeAttribute("aria-busy"); }
  liste.replaceChildren();
  if (!donnees.income_roles.length) {
      liste.appendChild(ligneTableau(T("Aucun rôle à salaire. Ajoute le " +
      "premier avec le bouton ci-dessus.",
      "No salary role yet. Add the first one with the button above."), 3));
  }
  for (const role of donnees.income_roles) {
    const ligne = el("tr");
    ligne.appendChild(el("td",
      role.role_name || T("Rôle introuvable/supprimé (ID ",
        "Role not found/deleted (ID ") + role.role_id +
        (role.role_name ? "" : ")")));
    ligne.appendChild(el("td", nombre(role.role_income) +
      T(" par période", " per period")));
    const celluleAction = el("td");
    const supprimer = el("button", T("Supprimer", "Delete"), "danger");
    supprimer.type = "button";
    supprimer.addEventListener("click", async () => {
      if (!await confirmer(T("Retirer le salaire de ce rôle ? Les " +
                     "membres concernés ne le toucheront plus.",
                     "Remove this role's salary? Affected members " +
                     "will no longer receive it."),
                   T("Retirer", "Remove"))) return;
      occuper(supprimer, true);
      try {
        await api(base() + "/income-roles/" +
                  encodeURIComponent(role.role_id), { method: "DELETE" });
        message(T("Salaire retiré.", "Salary removed."), "succes");
        await chargerSalaires();
      } catch (e) { message(e.message, "erreur"); }
      finally { occuper(supprimer, false); }
    });
    celluleAction.appendChild(supprimer);
    ligne.appendChild(celluleAction);
    liste.appendChild(ligne);
  }
}

// Libellés lisibles des modules/variables (les clés techniques de la
// base ne s'affichent plus ; repli humanisé pour toute clé inconnue).
const LIBELLES_MODULES = {
  slut: ["Travail de nuit (/slut)", "Night work (/slut)"],
  crime: ["Crime (/crime)", "Crime (/crime)"],
  work: ["Travail (/work)", "Work (/work)"],
  rob: ["Vol (/rob)", "Robbery (/rob)"],
  adventure: ["Aventure (/adventure)", "Adventure (/adventure)"],
};
const LIBELLES_VARIABLES = {
  delay: ["Délai entre deux utilisations (minutes)",
          "Cooldown between uses (minutes)"],
  proba: ["Chance de réussite (%)", "Success chance (%)"],
  min_revenue: ["Gain minimum", "Minimum gain"],
  max_revenue: ["Gain maximum", "Maximum gain"],
  min_gain_amount_percentage: ["Gain minimum (% du cash de la victime)",
                               "Minimum gain (% of victim's cash)"],
  max_gain_amount_percentage: ["Gain maximum (% du cash de la victime)",
                               "Maximum gain (% of victim's cash)"],
  min_lose_amount_percentage: ["Perte minimum en cas d'échec (%)",
                               "Minimum loss on failure (%)"],
  max_lose_amount_percentage: ["Perte maximum en cas d'échec (%)",
                               "Maximum loss on failure (%)"],
};
const ORDRE_VARIABLES = ["delay", "proba", "min_revenue", "max_revenue",
  "min_gain_amount_percentage", "max_gain_amount_percentage",
  "min_lose_amount_percentage", "max_lose_amount_percentage"];
function libelleModule(nom) {
  const paire = LIBELLES_MODULES[nom];
  return paire ? T(paire[0], paire[1]) : nom;
}
const AIDES_VARIABLES = {
  delay: ["Le temps d'attente entre deux utilisations.",
          "The wait between two uses."],
  proba: ["Les chances que ça réussisse.",
          "The chance it succeeds."],
  min_revenue: ["Le plus petit gain possible.",
                "The smallest possible gain."],
  max_revenue: ["Le plus gros gain possible.",
                "The biggest possible gain."],
  min_gain_amount_percentage: ["Le plus petit gain, en % du cash visé.",
                               "The smallest gain, as % of targeted cash."],
  max_gain_amount_percentage: ["Le plus gros gain, en % du cash visé.",
                               "The biggest gain, as % of targeted cash."],
  min_lose_amount_percentage: ["La plus petite perte si ça échoue, en %.",
                               "The smallest loss on failure, as %."],
  max_lose_amount_percentage: ["La plus grosse perte si ça échoue, en %.",
                               "The biggest loss on failure, as %."],
};
function aideVariable(variable) {
  const paire = AIDES_VARIABLES[variable];
  return paire ? T(paire[0], paire[1]) : "";
}
function libelleVariable(variable) {
  const paire = LIBELLES_VARIABLES[variable];
  if (paire) return T(paire[0], paire[1]);
  const texte = variable.replace(/_/g, " ").trim();
  return texte.charAt(0).toUpperCase() + texte.slice(1);
}

async function chargerModules() {
  const zone = $("liste-modules");
  zone.setAttribute("aria-busy", "true");
  zone.replaceChildren(el("p", T("Chargement des modules…",
                                    "Loading modules…"),
                          "etat-chargement"));
  let donnees;
  try { donnees = await api(base() + "/modules"); }
  catch (e) {
    zone.replaceChildren(el("p", T("Chargement impossible : ", "Loading failed: ") +
      e.message, "etat-vide"));
    throw e;
  } finally { zone.removeAttribute("aria-busy"); }
  zone.replaceChildren();
  if (!donnees.modules.length) {
    zone.appendChild(el("p", T("Aucun module à régler.",
                                 "No module to configure."),
                       "etat-vide"));
  }
  for (const module of donnees.modules) {
    const bloc = el("div", null, "module");
    const titreModule = el("h4", libelleModule(module.name));
    const moduleConfig = module.name === "crime" ? "crime" : "jeux";
    if (!moduleActif(moduleConfig)) {
      titreModule.appendChild(el("span",
        " · " + T("Désactivé", "Off"), "module-etat"));
    }
    bloc.appendChild(titreModule);
    const variables = Object.keys(module.variables).sort((a, b) => {
      const ia = ORDRE_VARIABLES.indexOf(a);
      const ib = ORDRE_VARIABLES.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) ||
        a.localeCompare(b);
    });
    if (!variables.length) {
      bloc.appendChild(el("p", T("Aucune variable numérique.",
                                 "No numeric variable."),
                          "muet texte-secondaire"));
    }
    for (const variable of variables) {
      const ligne = el("div", null, "variable");
      const champ = el("input");
      champ.type = "number";
      champ.step = "any";
      champ.min = "0";
      champ.value = module.variables[variable];
      champ.id = "var-" + module.name + "-" +
        variable.replace(/[^A-Za-z0-9_-]/g, "-");
      const blocChamp = el("div", null, "champ-variable");
      const etiquette = el("label", libelleVariable(variable));
      etiquette.htmlFor = champ.id;
      blocChamp.appendChild(etiquette);
      if (aideVariable(variable))
        blocChamp.appendChild(el("span", aideVariable(variable),
                                 "aide-champ"));
      ligne.appendChild(blocChamp);
      ligne.appendChild(champ);
      const enregistrer = el("button", T("Enregistrer", "Save"));
      enregistrer.type = "button";
      enregistrer.addEventListener("click", async () => {
        occuper(enregistrer, true);
        try {
          await api(base() + "/modules/" + encodeURIComponent(module.name), {
            method: "POST",
            body: { variable: variable, valeur: Number(champ.value) },
          });
          message(libelleVariable(variable) +
                  T(" — ", " — ") + libelleModule(module.name) +
                  T(" : mis à jour.", ": updated."), "succes");
        } catch (e) { message(e.message, "erreur"); }
        finally { occuper(enregistrer, false); }
      });
      ligne.appendChild(enregistrer);
      bloc.appendChild(ligne);
    }
    zone.appendChild(bloc);
  }
}
"""

_JS += r"""
function entierOuVide(id) {
  const valeur = $(id).value.trim();
  return valeur === "" ? "unlimited" : Number(valeur);
}

function nomBotAffiche() {
  const marque = document.querySelector(".marque span");
  return marque ? marque.textContent : "BoukiBot";
}

function majApercuAnnonce() {
  document.querySelectorAll("[data-nom-bot]").forEach((n) => {
    n.textContent = nomBotAffiche();
  });
  const titre = $("annonce-titre").value.trim();
  const texte = $("annonce-message").value.trim();
  $("apercu-annonce-titre").textContent = titre;
  $("apercu-annonce-message").textContent = texte;
  $("apercu-annonce-vide").hidden = Boolean(titre || texte);
}


async function basculerModuleMaitre(nom, actif, interrupteur) {
  try {
    const modules = {};
    modules[nom] = actif;
    const donnees = await api(base() + "/config", {
      method: "POST", body: { modules: modules } });
    etat.config = donnees.config;
    remplirConfig(donnees.config);
    message(T("Module ", "Module ") + nom + (actif
      ? T(" activé.", " enabled.") : T(" désactivé.", " disabled.")),
      "succes");
  } catch (e) {
    interrupteur.checked = !actif;
    message(e.message, "erreur");
  }
}


// Sélecteur d'emojis : personnalisés du serveur (image CDN) et natifs
// Discord courants, recherche, aperçu en image à côté du champ.
const EMOJIS_NATIFS = [
  ["Visages", "😀 😁 😂 🤣 😊 😍 😎 🤔 😴 😭 😡 🥳 🤯 😇 🙃 😉"],
  ["Gestes", "👍 👎 👏 🙏 💪 🤝 ✌️ 🤞 👀 👋 🫡"],
  ["Argent et objets", "💰 💸 🪙 💎 🏦 🛒 🎁 🏆 👑 ⭐ 🔥 ⚡ 🎲 🃏 🎰"],
  ["Symboles", "✅ ❌ ⚠️ ❓ ❗ 💯 ✨ 🎉 📢 📌 🔒 🔓 ⏰ 📈 📉"],
  ["Nature et divers", "🌿 🍀 🌙 ☀️ ❄️ 🐺 🦊 🐱 🐶 🍕 🍺 ⚽ 🎮 🎵"],
];
let panneauEmojis = null;
let contenuEmojis = null;
let boutonEmojiActif = null;
let cibleEmoji = null;
function apercuEmoji(champ) {
  const zone = champ.parentElement.querySelector(".apercu-emoji");
  if (!zone) return;
  zone.replaceChildren();
  const valeur = champ.value.trim();
  const perso = valeur.match(/^<a?:([A-Za-z0-9_]+):([0-9]{5,20})>$/);
  if (perso) {
    const img = el("img");
    img.src = "https://cdn.discordapp.com/emojis/" + perso[2] +
      (valeur.startsWith("<a:") ? ".gif" : ".png") + "?size=64";
    img.alt = ":" + perso[1] + ":";
    img.decoding = "async"; img.width = 28; img.height = 28;
    zone.appendChild(img);
  } else if (valeur) {
    zone.textContent = valeur;
  }
}
function fermerPanneauEmojis() {
  if (panneauEmojis) panneauEmojis.hidden = true;
  document.querySelectorAll("[data-emoji-cible]").forEach((b) =>
    b.setAttribute("aria-expanded", "false"));
}
function rendrePanneauEmojis(filtre) {
  const q = normaliserTexte(filtre || "");
  contenuEmojis.replaceChildren();
  const choisir = (valeur) => {
    cibleEmoji.value = valeur;
    apercuEmoji(cibleEmoji);
    cibleEmoji.dispatchEvent(new Event("input", { bubbles: true }));
    cibleEmoji.dispatchEvent(new Event("change", { bubbles: true }));
    fermerPanneauEmojis();
    cibleEmoji.focus();
  };
  const persos = ((etat.structure || {}).emojis || []).filter((e) =>
    !q || normaliserTexte(e.name).includes(q));
  if (persos.length) {
    contenuEmojis.appendChild(el("h3",
      T("Emojis du serveur", "Server emojis")));
    const grille = el("div", null, "grille-emojis");
    for (const emoji of persos) {
      const bouton = el("button", null);
      bouton.type = "button";
      bouton.title = ":" + emoji.name + ":";
      bouton.setAttribute("aria-label", ":" + emoji.name + ":");
      const img = el("img");
      img.src = emoji.url;
      img.alt = "";
      img.loading = "lazy"; img.decoding = "async";
      img.width = 28; img.height = 28;
      bouton.appendChild(img);
      bouton.addEventListener("click", () => choisir(
        (emoji.animated ? "<a:" : "<:") + emoji.name + ":" +
        emoji.id + ">"));
      grille.appendChild(bouton);
    }
    contenuEmojis.appendChild(grille);
  }
  for (const [categorie, liste] of EMOJIS_NATIFS) {
    const emojis = liste.split(" ").filter((e) => !q ||
      normaliserTexte(categorie).includes(q));
    if (!emojis.length) continue;
    contenuEmojis.appendChild(el("h3", categorie));
    const grille = el("div", null, "grille-emojis");
    for (const emoji of emojis) {
      const bouton = el("button", emoji);
      bouton.type = "button";
      bouton.setAttribute("aria-label", emoji);
      bouton.addEventListener("click", () => choisir(emoji));
      grille.appendChild(bouton);
    }
    contenuEmojis.appendChild(grille);
  }
  if (!contenuEmojis.children.length) {
    contenuEmojis.appendChild(el("p",
      T("Aucun emoji ne correspond.", "No emoji matches."),
      "etat-vide"));
  }
}
function positionnerPanneauEmojis(bouton) {
  // Panneau entier dans l'écran, qui prend tout l'espace
  // possible : pleine largeur (marges minimales, plafond
  // desktop centré) et toute la hauteur du côté le plus libre.
  // En bas, la place de la barre de sauvegarde et du bouton
  // info est réservée : aucune superposition avec eux.
  const marge = 8, ecart = 6, reserveBas = 76;
  const rect = bouton.getBoundingClientRect();
  panneauEmojis.hidden = false;
  const largeur = Math.min(window.innerWidth - 2 * marge, 1152);
  panneauEmojis.style.width = largeur + "px";
  panneauEmojis.style.left =
    ((window.innerWidth - largeur) / 2) + "px";
  const dispoBas = window.innerHeight - rect.bottom - ecart
    - reserveBas;
  const dispoHaut = rect.top - ecart - marge;
  const versHaut = dispoHaut > dispoBas;
  const hauteur = Math.max(120, versHaut ? dispoHaut : dispoBas);
  panneauEmojis.style.height = hauteur + "px";
  panneauEmojis.style.maxHeight = hauteur + "px";
  panneauEmojis.style.top = (versHaut
    ? Math.max(marge, rect.top - ecart - hauteur)
    : rect.bottom + ecart) + "px";
  if (window.BoukiFondu) window.BoukiFondu.maj(contenuEmojis);
}
function brancherEmojis() {
  panneauEmojis = el("div", null, "panneau-emojis");
  panneauEmojis.setAttribute("role", "dialog");
  panneauEmojis.setAttribute("aria-label",
    T("Choisir un emoji", "Choose an emoji"));
  const entete = el("div", null, "panneau-emojis-entete");
  const recherche = el("input", null, "recherche-emojis");
  recherche.type = "search";
  recherche.placeholder = T("Rechercher un emoji…", "Search emojis…");
  recherche.setAttribute("aria-label", recherche.placeholder);
  recherche.addEventListener("input", () =>
    rendrePanneauEmojis(recherche.value));
  entete.appendChild(recherche);
  contenuEmojis = el("div", null, "panneau-emojis-contenu");
  panneauEmojis.append(entete, contenuEmojis);
  panneauEmojis.hidden = true;
  document.body.appendChild(panneauEmojis);
  document.querySelectorAll("[data-emoji-cible]").forEach((bouton) => {
    const champ = $(bouton.dataset.emojiCible);
    const apercu = el("span", null, "apercu-emoji");
    apercu.setAttribute("aria-hidden", "true");
    champ.parentElement.insertBefore(apercu, bouton);
    champ.addEventListener("input", () => apercuEmoji(champ));
    champ.addEventListener("click", () => bouton.click());
    apercuEmoji(champ);
    bouton.addEventListener("click", () => {
      const dejaOuvert = !panneauEmojis.hidden &&
        cibleEmoji === champ;
      fermerPanneauEmojis();
      if (dejaOuvert) return;
      cibleEmoji = champ;
      boutonEmojiActif = bouton;
      document.dispatchEvent(new CustomEvent("bouki:menu-ouvert",
        { detail: "emojis" }));
      panneauEmojis.querySelector(".recherche-emojis").value = "";
      rendrePanneauEmojis("");
      positionnerPanneauEmojis(bouton);
      bouton.setAttribute("aria-expanded", "true");
      // Pas de focus auto au tactile : le clavier ne doit pas
      // surgir ni faire sauter la page à l'ouverture.
      if (window.matchMedia("(hover:hover) and (pointer:fine)")
          .matches) {
        panneauEmojis.querySelector(".recherche-emojis").focus();
      }
      // Emojis du serveur récupérés en direct via l'API Discord.
      if (etat.serveurId) {
        chargerStructure().then(() => {
          if (!panneauEmojis.hidden && cibleEmoji === champ) {
            const q = panneauEmojis.querySelector(
              ".recherche-emojis").value;
            rendrePanneauEmojis(q);
            if (boutonEmojiActif) {
              positionnerPanneauEmojis(boutonEmojiActif);
            }
          }
        }).catch(() => {});
      }
    });
  });
  document.addEventListener("click", (e) => {
    if (!panneauEmojis.hidden &&
        !panneauEmojis.contains(e.target) &&
        !e.target.closest("[data-emoji-cible]")) {
      fermerPanneauEmojis();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") fermerPanneauEmojis();
  });
  document.addEventListener("bouki:menu-ouvert", (e) => {
    if (e.detail !== "emojis") fermerPanneauEmojis();
  });
  // Panneau fixe : si la page défile ou change de taille, il ne
  // doit pas rester détaché de son champ ; le scroll interne au
  // panneau, lui, ne ferme rien.
  window.addEventListener("scroll", (e) => {
    if (!panneauEmojis.hidden &&
        !(e.target instanceof Node &&
          panneauEmojis.contains(e.target))) {
      fermerPanneauEmojis();
    }
  }, { capture: true, passive: true });
  window.addEventListener("resize", () => fermerPanneauEmojis());
}
function majApercusEmojis() {
  document.querySelectorAll("[data-emoji-cible]").forEach((bouton) =>
    apercuEmoji($(bouton.dataset.emojiCible)));
}

function brancherFormulaires() {
  brancherConfirmation();
  brancherModales();
  brancherEmojis();
  initSelecteurs();
  brancherBrouillon();
  $("btn-compte").addEventListener("click", () => ouvrirCompte());
  const onglets = Array.from(
    document.querySelectorAll(".onglets button[data-onglet]"));
  $("rail-accueil").addEventListener("click", () => ouvrirSelection());
  // Logo d'en-tête : connecté, retour sélection sans recharger ;
  // sinon le lien mène à l'accueil publique, jamais au login.
  $("marque-accueil").addEventListener("click", (e) => {
    if ($("coquille").hidden) return;
    e.preventDefault();
    ouvrirSelection();
  });
  $("recherche-serveur").addEventListener("input", filtrerServeurs);
  for (const nom of ["boutique", "salaires"]) {
    $("maitre-" + nom).addEventListener("change", (e) =>
      basculerModuleMaitre(nom, e.target.checked, e.target));
  }
  $("modele-item").addEventListener("click", () => {
    $("item-name").value = "badge";
    $("item-display").value = T("Badge du serveur", "Server badge");
    $("item-price").value = "15";
    $("item-description").value = T(
      "Un badge à collectionner.", "A collectible badge.");
    ouvrirModale("voile-item", $("modele-item"));
    $("item-name").focus();
  });
  $("modele-annonce").addEventListener("click", () => {
    $("annonce-titre").value = T("Nouveauté sur le serveur",
                                  "Server news");
    $("annonce-message").value = T(
      "On a ajouté une nouveauté, viens la découvrir !",
      "We added something new, come and check it out!");
    majApercuAnnonce();
    $("annonce-titre").focus();
  });
  $("annonce-titre").addEventListener("input", majApercuAnnonce);
  $("annonce-message").addEventListener("input", majApercuAnnonce);
  majApercuAnnonce();
  // Rotation / redimensionnement : le serveur choisi reste
  // centré dans le rail, dans le nouvel axe de défilement.
  window.addEventListener("resize", () => {
    if (etat.serveurId) centrerRailServeur();
  });
  window.addEventListener("popstate", () => {
    const route = routeDepuisUrl();
    if (route && route.compte) {
      ouvrirCompte(false);
    } else if (route) {
      ouvrirServeur(route.serveurId, route.module, false);
    } else {
      ouvrirSelection(false);
    }
  });
  onglets.forEach((b) => {
    b.addEventListener("click", () => activerOnglet(b.dataset.onglet, true));
  });
  // Navigation clavier des onglets (motif WAI-ARIA tabs, activation auto).
  document.querySelector(".onglets").addEventListener("keydown", (e) => {
    const visibles = onglets.filter((b) => !b.hidden);
    const index = visibles.indexOf(document.activeElement);
    if (index < 0) return;
    let cible = null;
    if (e.key === "ArrowRight" || e.key === "ArrowDown")
      cible = (index + 1) % visibles.length;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      cible = (index - 1 + visibles.length) % visibles.length;
    } else if (e.key === "Home") cible = 0;
    else if (e.key === "End") cible = visibles.length - 1;
    if (cible === null) return;
    e.preventDefault();
    visibles[cible].focus();
    activerOnglet(visibles[cible].dataset.onglet, true);
  });
  // Erreurs de formulaire annoncées (aria-live via le toast) et champ
  // marqué aria-invalid, en plus de la validation native du navigateur.
  document.querySelectorAll("form").forEach((formulaire) => {
    formulaire.addEventListener("invalid", (e) => {
      const champ = e.target;
      champ.setAttribute("aria-invalid", "true");
      const etiquette = champ.labels && champ.labels[0]
        ? champ.labels[0].textContent.trim().split("\n")[0].trim()
        : T("Champ", "Field");
      message(T("Vérifie « ", "Check “") + etiquette.slice(0, 60) +
              T(" » : ", "”: ") + champ.validationMessage, "erreur");
    }, true);
    formulaire.addEventListener("input", (e) => {
      e.target.removeAttribute("aria-invalid");
    });
  });
  $("btn-export-donnees").addEventListener("click", async (evenement) => {
    const bouton = evenement.currentTarget;
    occuper(bouton, true);
    try {
      const reponse = await fetch(baseMesDonnees() + "/export",
                                  { credentials: "same-origin" });
      if (!reponse.ok) {
        let erreur = T(
          "L'export de tes données a échoué, réessaie dans un instant.",
          "Exporting your data failed, try again in a moment.");
        try { erreur = (await reponse.json()).error || erreur; }
        catch (e) { /* réponse non JSON */ }
        if (reponse.status === 401 && etat.csrf) sessionExpiree();
        throw new Error(erreur);
      }
      const blob = await reponse.blob();
      const lien = el("a");
      lien.href = URL.createObjectURL(blob);
      lien.download = "boukibot-donnees-" +
        $("mes-donnees-serveur").value + ".json";
      document.body.appendChild(lien);
      lien.click();
      lien.remove();
      URL.revokeObjectURL(lien.href);
      message(T("Exporter mes données (JSON) : téléchargement terminé.",
                "Export my data (JSON): download complete."), "succes");
    } catch (e) { message(e.message, "erreur"); }
    finally { occuper(bouton, false); }
  });
  $("btn-supprimer-donnees").addEventListener("click", () => {
    $("confirmation-serveur").textContent =
      window.BoukiListes.libelle("mes-donnees-serveur") ||
      T("ce serveur", "this server");
    $("confirmation-saisie").value = "";
    $("btn-confirmer-suppression").disabled = true;
    $("confirmation-suppression").hidden = false;
    $("confirmation-saisie").focus();
  });
  $("confirmation-saisie").addEventListener("input", (evenement) => {
    $("btn-confirmer-suppression").disabled =
      evenement.target.value !== "SUPPRIMER";
  });
  $("btn-annuler-suppression").addEventListener("click", () => {
    $("confirmation-suppression").hidden = true;
    $("btn-supprimer-donnees").focus();
  });
  $("btn-confirmer-suppression").addEventListener("click",
    async (evenement) => {
      const bouton = evenement.currentTarget;
      occuper(bouton, true);
      try {
        await api(baseMesDonnees() + "/delete", {
          method: "POST", body: { confirmation: "SUPPRIMER" } });
        $("confirmation-suppression").hidden = true;
        message(T("Tes données sur ce serveur ont été supprimées.",
                  "Your data on this server has been deleted."),
                "succes");
      } catch (e) { message(e.message, "erreur"); }
      finally { occuper(bouton, false); }
    });
  $("btn-deconnexion").addEventListener("click", async () => {
    try { await api("/logout", { method: "POST" }); } catch (e) { /* déjà déconnecté */ }
    etat.csrf = null;
    etat.serveurId = null;
    $("utilisateur").textContent = "";
    $("btn-compte").hidden = true;
    $("btn-deconnexion").hidden = true;
    $("coquille").hidden = true;
    pousserUrl(null);
    montrer("vue-login");
  });

  for (const nom of ["crime", "posts", "boutique", "salaires", "jeux"]) {
    $("cfg-mod-" + nom).addEventListener("change", majEtatsModules);
  }
  for (const evenement of ["input", "change"]) {
    $("form-config").addEventListener(evenement, () => {
      $("config-modifiee").hidden = false;
      $("barre-enregistrer-config").hidden = false;
    });
  }
  $("form-config").addEventListener("submit", async (evenement) => {
    evenement.preventDefault();
    // Tous les champs sont envoyés, même vidés : vider un rôle ou
    // un salon puis enregistrer doit persister le vide (avant, le
    // champ vide était omis et l'ancien choix revenait).
    occuper(evenement.submitter, true);
    const modules = {};
    for (const nom of ["crime", "posts", "boutique", "salaires", "jeux"]) {
      modules[nom] = $("cfg-mod-" + nom).checked;
    }
    try {
      const donnees = await api(base() + "/config", {
        method: "POST",
        body: {
          mode: $("cfg-mode").value,
          langue: $("cfg-langue").value,
          nom_serveur: $("cfg-nom-serveur").value,
          nom_monnaie: $("cfg-nom-monnaie").value,
          nom_monnaie_pluriel: $("cfg-pluriel-monnaie").value,
          monnaie: $("cfg-monnaie").value,
          role_gerant: $("cfg-role-gerant").value,
          role_mafieux: $("cfg-role-mafieux").value,
          role_banque: $("cfg-role-banque").value,
          role_ping_annonces: $("cfg-role-ping").value,
          salon_annonces: $("cfg-salon-annonces").value,
          salon_logs: $("cfg-salon-logs").value,
          salon_posts: $("cfg-salon-posts").value,
          emoji_worked: $("cfg-emoji-succes").value,
          emoji_error: $("cfg-emoji-erreur").value,
          modules: modules,
        },
      });
      etat.config = donnees.config;
      remplirConfig(donnees.config);
      $("config-modifiee").hidden = true;
      $("barre-enregistrer-config").hidden = true;
      effacerBrouillon("configuration");
      message(T("Configuration enregistrée.", "Configuration saved."),
              "succes");
    } catch (e) { message(e.message, "erreur"); }
    finally { occuper(evenement.submitter, false); }
  });

  $("form-ajustement").addEventListener("submit", async (evenement) => {
    evenement.preventDefault();
    occuper(evenement.submitter, true);
    try {
      const donnees = await api(
        base() + "/users/" + encodeURIComponent($("adj-user-id").value.trim()) +
        "/adjust", {
          method: "POST",
          body: { cash_delta: Number($("adj-cash").value || 0),
                  bank_delta: Number($("adj-bank").value || 0) },
        });
      message(T("Solde ajusté : cash ", "Balance adjusted: cash ") +
              nombre(donnees.user.cash) +
              T(", banque ", ", bank ") + nombre(donnees.user.bank) +
              (donnees.clamped
                ? T(" (plafonné à 0)", " (floored at 0)") : "") + ".",
              "succes");
      fermerModale($("voile-solde"));
      await chargerUsers();
    } catch (e) { message(e.message, "erreur"); }
    finally { occuper(evenement.submitter, false); }
  });

  $("form-item").addEventListener("submit", async (evenement) => {
    evenement.preventDefault();
    occuper(evenement.submitter, true);
    try {
      await api(base() + "/items", {
        method: "POST",
        body: {
          name: $("item-name").value.trim(),
          display_name: $("item-display").value.trim() ||
                        $("item-name").value.trim(),
          price: Number($("item-price").value),
          description: $("item-description").value,
          stock: entierOuVide("item-stock"),
          max_amount: entierOuVide("item-max"),
          required_roles: JSON.parse($("item-roles-requis").value || "[]"),
          given_roles: JSON.parse($("item-roles-donnes").value || "[]"),
          removed_roles: JSON.parse($("item-roles-retires").value || "[]"),
          excluded_roles: JSON.parse($("item-roles-exclus").value || "[]"),
        },
      });
      evenement.target.reset();
      for (const cible of ["item-roles-requis", "item-roles-donnes",
          "item-roles-retires", "item-roles-exclus"]) viderSelecteur(cible);
      effacerBrouillon("boutique");
      message(T("Item créé.", "Item created."), "succes");
      fermerModale($("voile-item"));
      await chargerItems();
    } catch (e) { message(e.message, "erreur"); }
    finally { occuper(evenement.submitter, false); }
  });

  $("form-salaire").addEventListener("submit", async (evenement) => {
    evenement.preventDefault();
    if (!$("salaire-role-id").value) {
      message(T("Choisis le rôle dans la liste.",
                "Choose the role from the list."), "erreur");
      const sel = selecteurs.get("salaire-role-id");
      if (sel) sel.recherche.focus();
      return;
    }
    occuper(evenement.submitter, true);
    try {
      await api(base() + "/income-roles", {
        method: "POST",
        body: { role_id: $("salaire-role-id").value.trim(),
                role_income: Number($("salaire-montant").value) },
      });
      evenement.target.reset();
      viderSelecteur("salaire-role-id");
      effacerBrouillon("salaires");
      message(T("Rôle à salaire ajouté.", "Salary role added."), "succes");
      fermerModale($("voile-salaire"));
      await chargerSalaires();
    } catch (e) { message(e.message, "erreur"); }
    finally { occuper(evenement.submitter, false); }
  });

  $("form-annonce").addEventListener("submit", async (evenement) => {
    evenement.preventDefault();
    if (!await confirmer(T("Publier cette annonce dans le salon " +
                     "d'annonces du serveur ? Elle sera visible par " +
                     "les membres.",
                     "Publish this announcement in the server's " +
                     "announcements channel? Members will see it."),
                     T("Publier", "Publish"))) {
      return;
    }
    occuper(evenement.submitter, true);
    try {
      await api(base() + "/announce", {
        method: "POST",
        body: { titre: $("annonce-titre").value,
                message: $("annonce-message").value },
      });
      evenement.target.reset();
      majApercuAnnonce();
      effacerBrouillon("annonce");
      message(T("Annonce publiée dans le salon d'annonces.",
                "Announcement published in the announcements "
                + "channel."), "succes");
    } catch (e) { message(e.message, "erreur"); }
    finally { occuper(evenement.submitter, false); }
  });
}

async function demarrer() {
  brancherFormulaires();
  const erreurRetour =
    new URLSearchParams(location.search).get("erreur");
  if (erreurRetour === "annulation") {
    message(T("Connexion annulée, tu peux réessayer quand tu veux.",
              "Sign-in cancelled, you can try again whenever " +
              "you like."), "attention");
    history.replaceState(null, "", location.pathname);
  } else if (erreurRetour) {
    message(T("La connexion Discord a échoué, réessaie.",
              "Discord sign-in failed, please try again."), "erreur");
    history.replaceState(null, "", location.pathname);
  }
  try {
    const moi = await api("/api/me");
    etat.csrf = moi.csrf_token;
    afficherUtilisateur(moi.user);
    await chargerServeurs();
    const route = routeDepuisUrl();
    if (route && route.compte) ouvrirCompte(false);
    else if (route) await ouvrirServeur(route.serveurId, route.module, false);
  } catch (e) {
    montrer("vue-login");
    if (e.statut && e.statut !== 401) {
      message(T("Le serveur ne répond pas pour le moment, " +
                "réessaie dans un instant.",
                "The server is not responding right now, " +
                "try again in a moment."), "erreur");
    }
  }
}

document.addEventListener("DOMContentLoaded", demarrer);
"""


# JS de la page publique : simulation Discord des commandes (taper « / »,
# autocomplétion filtrable, clavier haut/bas/entrée). Données lues dans
# la liste de repli du HTML, textContent uniquement, rien d'envoyé.
_JS_PUBLIC = r"""
"use strict";

document.addEventListener("DOMContentLoaded", () => {
  // Déjà connecté au dashboard ? Les boutons « Connexion » deviennent
  // « Panel de gestion ». Vérification en arrière-plan, sans bloquer
  // l'affichage ; en cas d'échec, « Connexion » reste affiché.
  const boutonsPanel = document.querySelectorAll("[data-panel]");
  const metaPanel = document.querySelector('meta[name="panel"]');
  const texteConnecte = metaPanel ? metaPanel.content : "";
  if (boutonsPanel.length) {
    (async () => {
      try {
        const controleur = new AbortController();
        const minuteur = setTimeout(() => controleur.abort(), 3000);
        const reponse = await fetch(
          new URL("/api/session", boutonsPanel[0].href),
          { credentials: "include", cache: "no-store",
            signal: controleur.signal });
        clearTimeout(minuteur);
        if (!reponse.ok) return;
        const donnees = await reponse.json();
        if (!donnees || donnees.connecte !== true) return;
        boutonsPanel.forEach((bouton) => {
          const cible = bouton.querySelector("span") || bouton;
          bouton.dataset.deconnecte = cible.textContent;
          cible.textContent = texteConnecte;
        });
        const deconnexion = document.querySelector(
          "[data-deconnexion]");
        if (deconnexion) {
          deconnexion.hidden = false;
          deconnexion.addEventListener("click", async () => {
            deconnexion.disabled = true;
            try {
              const reponse = await fetch(
                new URL("/api/session/deconnexion",
                        boutonsPanel[0].href),
                { method: "POST", credentials: "include",
                  cache: "no-store",
                  headers: { "X-BoukiBot-Public": "1" } });
              if (!reponse.ok) throw new Error("deconnexion");
              boutonsPanel.forEach((bouton) => {
                const cible = bouton.querySelector("span") || bouton;
                cible.textContent = bouton.dataset.deconnecte;
              });
              deconnexion.hidden = true;
            } catch (e) {
              deconnexion.disabled = false;
            }
          });
        }
      } catch (e) { /* repli : « Connexion » reste affiché */ }
    })();
  }
  const saisie = document.getElementById("saisie-commande");
  const liste = document.getElementById("liste-commandes");
  const aucune = document.getElementById("commandes-aucune");
  const retour = document.getElementById("copie-retour");
  const libelleCopier = liste ? liste.dataset.l : "";
  document.querySelectorAll("[data-copier]").forEach((bouton) => {
    if (libelleCopier) bouton.setAttribute("aria-label",
      libelleCopier + " : " + bouton.dataset.copier);
    bouton.addEventListener("click", async () => {
      const texte = bouton.dataset.copier;
      let ok = false;
      try {
        await navigator.clipboard.writeText(texte);
        ok = true;
      } catch (e) {
        const zone = document.createElement("textarea");
        zone.value = texte;
        zone.setAttribute("readonly", "");
        zone.style.position = "fixed";
        zone.style.opacity = "0";
        document.body.appendChild(zone);
        zone.select();
        try { ok = document.execCommand("copy"); } catch (e2) {}
        zone.remove();
      }
      const avant = bouton.textContent;
      bouton.textContent = ok ? "✓" : "✕";
      bouton.classList.toggle("copie-ok", ok);
      if (retour) {
        retour.textContent = (ok ? retour.dataset.copie
          : retour.dataset.echec) + " : " + texte;
      }
      setTimeout(() => {
        bouton.textContent = avant;
        bouton.classList.remove("copie-ok");
      }, 1600);
    });
  });

  // Modal commande : clic sur une chip ou une ligne de la liste ->
  // description principale, détail d'une ligne, exemple, copie.
  const voile = document.getElementById("mc");
  if (voile) {
    const exemples = {
      "/banque solde": "/banque solde membre:@Pierre",
      "/banque deposer": "/banque deposer montant:100",
      "/banque retirer": "/banque retirer montant:50",
      "/banque donner": "/banque donner membre:@Pierre montant:100",
      "/boutique catalogue": "/boutique catalogue item:VIP",
      "/boutique acheter": "/boutique acheter item:VIP",
      "/boutique utiliser": "/boutique utiliser item:VIP",
      "/boutique inventaire": "/boutique inventaire membre:@Pierre",
      "/boutique donner": "/boutique donner membre:@Pierre item:VIP",
      "/leaderboard": "/leaderboard page:2",
      "/blackjack": "/blackjack montant:50",
      "/roulette": "/roulette montant:50 case:rouge",
      "/rob": "/rob membre:@Pierre",
      "/admin monnaie": "/admin monnaie nom:Crédit",
      "/admin apercu": "/admin apercu type:solde",
      "/config modules": "/config modules module:boutique",
    };
    const nomEl = document.getElementById("mc-nom");
    const descEl = document.getElementById("mc-desc");
    const detailEl = document.getElementById("mc-detail");
    const exEl = document.getElementById("mc-ex");
    const copierEl = document.getElementById("mc-copier");
    const fermerEl = voile.querySelector("[data-fermer]");
    let declencheur = null;
    let minuteurFermeture = null;
    let detailsPromise = null;
    function chargerDetails() {
      if (!detailsPromise) {
        detailsPromise = fetch("/commandes.json?lang=" +
          encodeURIComponent(document.documentElement.lang || "fr"))
          .then((r) => (r.ok ? r.json() : {}))
          .catch(() => ({}));
      }
      return detailsPromise;
    }
    function ouvrir(nom, desc, detail, source) {
      declencheur = source;
      nomEl.textContent = nom;
      descEl.textContent = desc;
      detailEl.textContent = detail || "";
      if (!detail) chargerDetails().then((details) => {
        if (nomEl.textContent === nom && details[nom]) {
          detailEl.textContent = details[nom];
        }
      });
      exEl.textContent = exemples[nom] || nom;
      copierEl.dataset.copier = nom;
      if (libelleCopier) copierEl.setAttribute("aria-label",
        libelleCopier + " : " + nom);
      clearTimeout(minuteurFermeture);
      voile.hidden = false;
      document.body.style.overflow = "hidden";
      requestAnimationFrame(() => voile.classList.add("visible"));
      fermerEl.focus();
    }
    function fermer() {
      voile.classList.remove("visible");
      document.body.style.overflow = "";
      clearTimeout(minuteurFermeture);
      minuteurFermeture = setTimeout(() => { voile.hidden = true; }, 200);
      if (declencheur) declencheur.focus();
    }
    function depuisBouton(bouton) {
      const nom = bouton.querySelector("code").textContent.trim();
      let desc = "", detail = "";
      const span = bouton.querySelector("span");
      if (span) desc = span.textContent.trim();
      if (!desc && liste) {
        liste.querySelectorAll("li > button").forEach((ligne) => {
          const code = ligne.querySelector("code");
          if (code && code.textContent.trim() === nom) {
            desc = ligne.querySelector("span").textContent.trim();
          }
        });
      }
      ouvrir(nom, desc, detail, bouton);
    }
    document.querySelectorAll(".liste-repli li > button")
      .forEach((bouton) => {
        if (bouton.classList.contains("bouton-copier")) return;
        bouton.addEventListener("click", () => depuisBouton(bouton));
      });
    fermerEl.addEventListener("click", fermer);
    voile.addEventListener("click", (e) => {
      if (e.target === voile) fermer();
    });
    document.addEventListener("keydown", (e) => {
      if (voile.hidden) return;
      if (e.key === "Escape") fermer();
      else if (e.key === "Tab") {
        const focusables = [fermerEl, copierEl];
        const index = focusables.indexOf(document.activeElement);
        e.preventDefault();
        focusables[(index + (e.shiftKey ? -1 : 1) + focusables.length)
          % focusables.length].focus();
      }
    });
  }
  // Graphique de latence (page Statut) : maintien du doigt, survol
  // souris ou flèches clavier -> relevé précis du point le plus proche.
  document.querySelectorAll(".graphique-latence").forEach((fig) => {
    let points = [];
    try { points = JSON.parse(fig.dataset.points || "[]"); } catch (e) {}
    if (points.length < 2) return;
    const svg = fig.querySelector("svg");
    const ligne = fig.querySelector(".curseur-ligne");
    const point = fig.querySelector(".curseur-point");
    const bulle = fig.querySelector(".graphique-infobulle");
    const tMin = points[0][0], tMax = points[points.length - 1][0];
    const msMax = Math.max(...points.map((p) => p[1]), 1);
    let index = -1;
    const fmt = new Intl.DateTimeFormat(
      document.documentElement.lang || "fr",
      { day: "2-digit", month: "2-digit", hour: "2-digit",
        minute: "2-digit" });
    function montrer(i) {
      index = Math.max(0, Math.min(points.length - 1, i));
      const [t, ms] = points[index];
      const ratio = tMax === tMin ? .5 : (t - tMin) / (tMax - tMin);
      const x = 3 + ratio * (720 - 6);
      const y = 180 - 10 - ms / msMax * (180 - 20);
      ligne.setAttribute("x1", x); ligne.setAttribute("x2", x);
      point.setAttribute("cx", x); point.setAttribute("cy", y);
      ligne.removeAttribute("hidden"); point.removeAttribute("hidden");
      bulle.textContent = fmt.format(new Date(t * 1000)) + " · " + ms + " ms";
      clearTimeout(bulle._masquage);
      if (bulle.hidden) {
        bulle.hidden = false;
        requestAnimationFrame(() => bulle.classList.add("visible"));
      } else bulle.classList.add("visible");
      const rect = fig.getBoundingClientRect();
      const gauche = Math.max(56, Math.min(rect.width - 56,
        ratio * rect.width));
      bulle.style.left = gauche + "px";
      bulle.style.top = (y / 180 * rect.height) + "px";
    }
    function cacher() {
      index = -1;
      bulle.classList.remove("visible");
      clearTimeout(bulle._masquage);
      bulle._masquage = setTimeout(() => {
        ligne.setAttribute("hidden", "");
        point.setAttribute("hidden", ""); bulle.hidden = true;
      }, 180);
    }
    function depuisEvenement(e) {
      const rect = fig.getBoundingClientRect();
      const ratio = Math.max(0, Math.min(1,
        (e.clientX - rect.left) / rect.width));
      const cible = tMin + ratio * (tMax - tMin);
      let proche = 0;
      points.forEach((p, i) => {
        if (Math.abs(p[0] - cible) < Math.abs(points[proche][0] - cible)) {
          proche = i;
        }
      });
      montrer(proche);
    }
    fig.addEventListener("pointerdown", (e) => {
      fig.setPointerCapture(e.pointerId);
      depuisEvenement(e);
    });
    fig.addEventListener("pointermove", (e) => {
      if (e.pointerType === "mouse" || e.buttons > 0) depuisEvenement(e);
    });
    fig.addEventListener("pointerup", (e) => {
      if (e.pointerType !== "mouse") cacher();
    });
    fig.addEventListener("pointercancel", cacher);
    fig.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "mouse") cacher();
    });
    fig.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        montrer((index < 0 ? points.length - 1 : index) +
          (e.key === "ArrowRight" ? 1 : -1));
      } else if (e.key === "Home") { e.preventDefault(); montrer(0); }
      else if (e.key === "End") {
        e.preventDefault(); montrer(points.length - 1);
      } else if (e.key === "Escape") cacher();
    });
    fig.addEventListener("blur", cacher);
  });
  if (!saisie || !liste) return;
  const normaliser = (t) => t.toLowerCase()
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  saisie.addEventListener("input", () => {
    const q = normaliser(saisie.value.replace(/^\//, "").trim());
    let visibles = 0;
    liste.querySelectorAll("li").forEach((li) => {
      const ok = !q || normaliser(li.textContent).includes(q);
      li.hidden = !ok;
      if (ok) visibles += 1;
    });
    if (aucune) aucune.hidden = visibles !== 0;
  });
});
"""


# JS des listes déroulantes maison (toutes les pages) + sélecteur de
# langue de l'admin uniquement : envoi dès le changement, choix mémorisé
# en localStorage + cookie boukibot_langue. Sans sélecteur (public,
# statut, légal), aucune redirection : la langue vient du navigateur
# (Accept-Language) ou du paramètre ?lang=, côté serveur.
_JS_LANGUE = r"""
"use strict";
// Listes déroulantes maison (aucun <select> natif) + langue immédiate.
// Chaque liste : champ caché (valeur), bouton, options role=option.
// Clavier : flèches, Début/Fin, Entrée/Espace, Échap, saisie initiale.
window.BoukiListes = (() => {
  const listes = new Map();
  const normaliser = (t) => String(t || "").toLowerCase()
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  function fermer(liste, refocus) {
    liste.options.hidden = true;
    liste.bouton.setAttribute("aria-expanded", "false");
    if (refocus) liste.bouton.focus();
  }
  function fermerToutes(sauf) {
    for (const liste of listes.values()) {
      if (liste !== sauf) fermer(liste, false);
    }
  }
  function options(liste) {
    return Array.from(liste.options.querySelectorAll(".liste-option"));
  }
  function maj(liste) {
    let contenu = null;
    for (const option of options(liste)) {
      const choisi = option.dataset.valeur === liste.champ.value;
      option.setAttribute("aria-selected", String(choisi));
      if (choisi) contenu = option.querySelector(".liste-option-texte");
    }
    const valeur = liste.bouton.querySelector(".liste-valeur");
    // Clone le préfixe éventuel (drapeau SVG) avec le libellé : le
    // bouton fermé montre la même chose que l'option choisie.
    valeur.replaceChildren(...(contenu
      ? Array.from(contenu.childNodes, (n) => n.cloneNode(true))
      : []));
  }
  function choisir(liste, valeur, emettre) {
    liste.champ.value = valeur;
    maj(liste);
    if (emettre !== false) {
      liste.champ.dispatchEvent(new Event("input", { bubbles: true }));
      liste.champ.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }
  function ouvrir(liste, index) {
    document.dispatchEvent(new CustomEvent("bouki:menu-ouvert",
      { detail: "liste" }));
    fermerToutes(liste);
    const rect = liste.bouton.getBoundingClientRect();
    const dispoBas = window.innerHeight - rect.bottom - 12;
    const dispoHaut = rect.top - 12;
    const versHaut = dispoBas < 288 && dispoHaut > dispoBas;
    liste.options.classList.toggle("vers-haut", versHaut);
    liste.options.style.maxHeight = Math.max(120, Math.min(288,
      window.innerHeight * 0.6,
      versHaut ? dispoHaut : dispoBas)) + "px";
    liste.options.hidden = false;
    liste.bouton.setAttribute("aria-expanded", "true");
    const opts = options(liste);
    if (!opts.length) return;
    const courant = opts.findIndex((o) =>
      o.dataset.valeur === liste.champ.value);
    const cible = index !== undefined ? index
      : (courant >= 0 ? courant : 0);
    opts[Math.max(0, Math.min(cible, opts.length - 1))].focus();
  }
  function brancher(racine) {
    const champ = racine.querySelector("input[type=hidden]");
    const liste = { racine, champ,
      bouton: racine.querySelector(".liste-bouton"),
      options: racine.querySelector(".liste-options"),
      contenu: racine.querySelector(".liste-options-contenu") };
    listes.set(champ.id, liste);
    maj(liste);
    liste.bouton.addEventListener("click", () => {
      if (liste.options.hidden) ouvrir(liste);
      else fermer(liste, true);
    });
    liste.bouton.addEventListener("keydown", (e) => {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) {
        e.preventDefault();
        ouvrir(liste);
      }
    });
    liste.options.addEventListener("click", (e) => {
      const option = e.target.closest(".liste-option");
      if (!option) return;
      choisir(liste, option.dataset.valeur);
      fermer(liste, true);
    });
    liste.options.addEventListener("keydown", (e) => {
      const opts = options(liste);
      const index = opts.indexOf(document.activeElement);
      if (e.key === "Escape") { e.preventDefault(); fermer(liste, true); }
      else if (e.key === "ArrowDown") {
        e.preventDefault();
        opts[Math.min(index + 1, opts.length - 1)].focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        opts[Math.max(index - 1, 0)].focus();
      } else if (e.key === "Home") { e.preventDefault(); opts[0].focus(); }
      else if (e.key === "End") {
        e.preventDefault(); opts[opts.length - 1].focus();
      } else if (e.key === "Tab") { fermer(liste, false); }
      else if (e.key.length === 1) {
        const lettre = normaliser(e.key);
        const suite = opts.slice(index + 1).concat(opts.slice(0, index + 1));
        const trouve = suite.find((o) => normaliser(
          o.textContent.trim()).startsWith(lettre));
        if (trouve) trouve.focus();
      }
    });
    racine.addEventListener("focusout", (e) => {
      if (!racine.contains(e.relatedTarget)) fermer(liste, false);
    });
    return liste;
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-liste-deroulante]")) fermerToutes(null);
  });
  document.addEventListener("bouki:menu-ouvert", (e) => {
    if (e.detail !== "liste") fermerToutes(null);
  });
  return {
    init() {
      document.querySelectorAll("[data-liste-deroulante]")
        .forEach(brancher);
    },
    definir(id, valeur) {
      const liste = listes.get(id);
      if (liste) choisir(liste, valeur, false);
      else { const champ = document.getElementById(id);
             if (champ) champ.value = valeur; }
    },
    definirOptions(id, nouvelles) {
      const liste = listes.get(id);
      if (!liste) return;
      const actuelle = liste.champ.value;
      liste.contenu.replaceChildren();
      for (const { valeur, libelle } of nouvelles) {
        const bouton = document.createElement("button");
        bouton.type = "button";
        bouton.className = "liste-option";
        bouton.setAttribute("role", "option");
        bouton.dataset.valeur = valeur;
        const texte = document.createElement("span");
        texte.className = "liste-option-texte";
        texte.textContent = libelle;
        const coche = document.createElement("span");
        coche.className = "liste-coche";
        coche.setAttribute("aria-hidden", "true");
        coche.textContent = "✓";
        bouton.append(texte, coche);
        liste.contenu.appendChild(bouton);
      }
      const garde = nouvelles.some((o) => o.valeur === actuelle);
      choisir(liste, garde ? actuelle
        : (nouvelles.length ? nouvelles[0].valeur : ""), false);
      liste.bouton.disabled = !nouvelles.length;
    },
    libelle(id) {
      const liste = listes.get(id);
      return liste ? liste.bouton.querySelector(
        ".liste-valeur").textContent : "";
    },
  };
})();

// Fondu de débordement : bord transparent seulement quand il reste
// du contenu à faire défiler de ce côté. Zones concernées partout
// (public, statut, légal, dashboard) ; le contenu dynamique du
// dashboard est suivi par observateurs, sans boucle de rendu.
window.BoukiFondu = (() => {
  const SELECTEUR = ".liste-repli, .rail-contenu, " +
    ".onglets-contenu, " +
    ".selecteur-liste-contenu, .liste-options-contenu, " +
    ".panneau-emojis-contenu, " +
    ".selecteur-contenu, .tableau-contenu, .modale-contenu";
  const zones = new Set();
  const MARGE = 2;  // tolérance d'arrondi des navigateurs
  const FONDU_MAX = 32;  // 2rem, atteint progressivement
  function maj(zone) {
    const resteBas = zone.scrollHeight - zone.clientHeight -
      zone.scrollTop;
    const maxX = zone.scrollWidth - zone.clientWidth;
    const rtl = getComputedStyle(zone).direction === "rtl";
    const posX = Math.min(maxX, Math.max(0,
      rtl ? -zone.scrollLeft : zone.scrollLeft));
    // En RTL le contenu caché au départ est à gauche, pas à droite.
    const distances = {
      haut: zone.scrollTop, bas: resteBas,
      gauche: rtl ? maxX - posX : posX,
      droite: rtl ? posX : maxX - posX,
    };
    for (const [bord, distance] of Object.entries(distances)) {
      // Proportionnel au reste à défiler : le fondu grandit et
      // s'efface en douceur, jamais d'apparition d'un coup.
      const taille = Math.max(0, Math.min(FONDU_MAX, distance));
      zone.style.setProperty("--f-" + bord, taille + "px");
      zone.classList.toggle("fondu-" + bord, distance > MARGE);
    }
  }
  const observateurTaille = "ResizeObserver" in window
    ? new ResizeObserver((entrees) => {
        for (const entree of entrees) maj(entree.target);
      })
    : null;
  function brancher(zone) {
    if (zones.has(zone)) { maj(zone); return; }
    zones.add(zone);
    zone.classList.add("fondu-debordement");
    zone.addEventListener("scroll", () => maj(zone),
      { passive: true });
    if (observateurTaille) observateurTaille.observe(zone);
    maj(zone);
  }
  function balayer(racine) {
    if (racine.matches && racine.matches(SELECTEUR)) {
      brancher(racine);
    }
    if (racine.querySelectorAll) {
      racine.querySelectorAll(SELECTEUR).forEach(brancher);
    }
    zones.forEach(maj);
  }
  document.addEventListener("DOMContentLoaded", () => {
    balayer(document);
    new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        for (const noeud of mutation.addedNodes) {
          if (noeud.nodeType === 1) balayer(noeud);
        }
        if (mutation.target.nodeType === 1) {
          const zone = mutation.target.closest
            ? mutation.target.closest(SELECTEUR) : null;
          if (zone) maj(zone);
        }
      }
      zones.forEach(maj);
    }).observe(document.body,
      { childList: true, subtree: true, attributes: true,
        attributeFilter: ["hidden"] });
    window.addEventListener("resize", () => zones.forEach(maj),
      { passive: true });
    // Barre de défilement mobile discrète : visible seulement
    // pendant le défilement, retirée 700 ms après le dernier
    // geste, le CSS fait le fondu de disparition.
    const minuteurs = new WeakMap();
    document.addEventListener("scroll", (e) => {
      const cible = e.target === document
        ? document.documentElement : e.target;
      if (!cible || !cible.classList) return;
      cible.classList.add("en-defilement");
      clearTimeout(minuteurs.get(cible));
      minuteurs.set(cible, setTimeout(
        () => cible.classList.remove("en-defilement"), 700));
    }, { passive: true, capture: true });
  });
  return { maj, balayer };
})();

document.addEventListener("DOMContentLoaded", () => {
  window.BoukiListes.init();
  const champ = document.getElementById("selecteur-langue");
  if (!champ) return;  // public/statut/légal : langue automatique serveur
  const params = new URLSearchParams(location.search);
  const memorisee = (() => {
    try { return localStorage.getItem("boukibot_langue"); }
    catch (e) { return null; }
  })();
  const cookie = document.cookie.split(";").map((m) => m.trim())
    .find((m) => m.startsWith("boukibot_langue="));
  if (!params.get("lang") && !cookie && memorisee &&
      memorisee !== document.documentElement.lang &&
      /^[a-z]{2}$/.test(memorisee)) {
    params.set("lang", memorisee);
    location.replace(location.pathname + "?" + params.toString() +
                     location.hash);
    return;
  }
  if (params.get("lang")) {
    try { localStorage.setItem("boukibot_langue", params.get("lang")); }
    catch (e) { /* stockage refusé : le cookie suffit */ }
  }
  // Application immédiate au choix, sans bouton de validation.
  champ.addEventListener("change", () => {
    const code = champ.value;
    try { localStorage.setItem("boukibot_langue", code); }
    catch (e) { /* idem */ }
    document.cookie = "boukibot_langue=" + encodeURIComponent(code) +
      "; Max-Age=31536000; Path=/; SameSite=Lax" +
      (location.protocol === "https:" ? "; Secure" : "");
    const suite = new URLSearchParams(location.search);
    suite.set("lang", code);
    location.assign(location.pathname + "?" + suite.toString() +
                    location.hash);
  });
});
"""


async def static_langue_js(request):
    """JS du sélecteur de langue (public, admin et pages légales)."""
    return _reponse_statique(request, _JS_LANGUE,
                             "application/javascript")



async def static_public_js(request):
    """JS de la page publique (simulation des commandes)."""
    return _reponse_statique(request, _JS_PUBLIC,
                             "application/javascript")




# ---------------------------------------------------------------------------
# Application et démarrage
# ---------------------------------------------------------------------------

async def page_erreur(request):
    """Page d'erreur pour un statut donné (/erreur/503.html).

    Sert au futur middleware Traefik ``errors`` (query=/erreur/{status}.html)
    comme aux tests manuels. Accessible sur l'hôte public et l'admin :
    le routage d'hôte ne bloque pas ce chemin. Statut hors 400-599 :
    404 stylé.
    """
    brut = request.match_info.get("status", "")
    if brut.endswith(".html"):
        brut = brut[:-len(".html")]
    if not brut.isdigit() or not 400 <= int(brut) <= 599:
        raise web.HTTPNotFound()
    return _reponse_erreur(request, int(brut))


def creer_app(bot, db_handler, env=None, sessions_path=None,
              github_stats=False):
    """Application aiohttp du dashboard (testable sans réseau).

    Les sessions sont relues depuis le volume de données : un
    redéploiement ne déconnecte plus les gérants (30 jours glissants).
    """
    app = web.Application(middlewares=[_middleware],
                          client_max_size=64 * 1024)
    app["bot"] = bot
    app["db_handler"] = db_handler
    app["env"] = _lire_env(env)
    app["sessions_path"] = _chemin_sessions(app["env"], sessions_path)
    app["sessions"] = _charger_sessions(app["sessions_path"])
    if not sessions_path and not app["env"].get(
            "DASHBOARD_SESSIONS_PATH") and app["env"].get(
            "BOUKIBOT_DATA_DIR"):
        # Changement de point de montage du volume : reprendre aussi les
        # sessions de l'ancien emplacement database/ pour ne déconnecter
        # personne ; elles seront réécrites au nouvel emplacement.
        for cle, sess in _charger_sessions(
                _CHEMIN_SESSIONS_DEFAUT).items():
            app["sessions"].setdefault(cle, sess)
    app["sessions_revoquees"] = set()
    app["oauth_states"] = {}
    # Cache stars/forks GitHub (voir _stats_github) : aucun appel
    # réseau tant que github_stats n'est pas activé au démarrage réel.
    app["github_stats"] = {"stars": None, "forks": None,
                           "expire": 0.0, "en_cours": False}
    app["github_stats_actif"] = bool(github_stats) and \
        _github_stats_active(app["env"])
    routes = [
        web.get("/", page_accueil),
        web.get("/admin", page_admin),
        web.get("/compte", page_admin),
        web.get("/admin/compte", page_admin),
        web.get("/serveurs/{guild_id}", page_admin),
        web.get("/serveurs/{guild_id}/{module}", page_admin),
        web.get("/admin/serveurs/{guild_id}", page_admin),
        web.get("/admin/serveurs/{guild_id}/{module}", page_admin),
        web.get("/confidentialite", page_confidentialite),
        web.get("/mentions-legales", page_mentions_legales),
        web.get("/conditions", page_conditions),
        web.get("/statut", page_statut),
        web.get("/commandes.json", commandes_details),
        web.get("/erreur/{status}", page_erreur),
        web.get("/erreur/{status}.html", page_erreur),
        web.get("/static/legal.css", static_legal_css),
        web.get("/static/public.css", static_public_css),
        web.get("/static/app.css", static_css),
        web.get("/static/app.js", static_js),
        web.get("/static/public.js", static_public_js),
        web.get("/static/langue.js", static_langue_js),
        web.get("/healthz", healthz),
        web.get("/login", login),
        web.get("/auth/callback", auth_callback),
        web.post("/logout", logout),
        web.get("/api/session", api_session),
        web.post("/api/session/deconnexion", api_session_deconnexion),
        web.route("OPTIONS", "/api/session/deconnexion",
                  api_session_deconnexion),
        web.get("/api/me", api_me),
        web.get("/api/me/guilds", api_me_guilds),
        web.get("/api/guilds/{guild_id}/me/export", api_export_mes_donnees),
        web.post("/api/guilds/{guild_id}/me/delete",
                 api_supprimer_mes_donnees),
        web.get("/api/guilds", api_guilds),
        web.get("/api/guilds/{guild_id}", api_guild),
        web.get("/api/guilds/{guild_id}/structure", api_structure),
        web.post("/api/guilds/{guild_id}/config", api_post_config),
        web.get("/api/guilds/{guild_id}/users", api_users),
        web.post("/api/guilds/{guild_id}/users/{user_id}/adjust",
                 api_adjust),
        web.get("/api/guilds/{guild_id}/items", api_items),
        web.post("/api/guilds/{guild_id}/items", api_post_item),
        web.delete("/api/guilds/{guild_id}/items/{nom}", api_delete_item),
        web.get("/api/guilds/{guild_id}/income-roles", api_income_roles),
        web.post("/api/guilds/{guild_id}/income-roles",
                 api_post_income_role),
        web.delete("/api/guilds/{guild_id}/income-roles/{role_id}",
                   api_delete_income_role),
        web.get("/api/guilds/{guild_id}/modules", api_modules),
        web.post("/api/guilds/{guild_id}/modules/{nom}", api_post_module),
        web.post("/api/guilds/{guild_id}/announce", api_announce),
        web.get("/api/guilds/{guild_id}/presence", api_presence),
        web.post("/api/guilds/{guild_id}/presence", api_post_presence),
    ]
    app.add_routes(routes)
    return app


# Alias anglais, au cas où l'intégration le cherche sous ce nom.
create_app = creer_app


async def demarrer_dashboard(bot, db_handler):
    """Démarre le dashboard si l'environnement le configure, sinon None.

    Idempotent : un second appel (on_ready se redéclenche à chaque
    reconnexion Discord) retourne le runner déjà actif sans redémarrer
    quoi que ce soit. Retourne le AppRunner (``await runner.cleanup()``
    pour arrêter proprement) ou None si désactivé / port invalide.
    """
    global _runner_actuel
    if _runner_actuel is not None:
        return _runner_actuel
    env = _lire_env()
    if not dashboard_active(env):
        manquantes = [nom for nom in VARIABLES_REQUISES if not env[nom]]
        logger.info(
            "Dashboard désactivé (variable(s) manquante(s) : %s).",
            ", ".join(manquantes) or "DASHBOARD_BASE_URL invalide")
        return None
    if len(env["SESSION_SECRET"]) < 32:
        logger.warning("Dashboard : SESSION_SECRET fait moins de 32 "
                       "caractères, un secret long et aléatoire est "
                       "fortement recommandé.")
    try:
        port = int(env["DASHBOARD_PORT"] or 8080)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        logger.error("Dashboard : DASHBOARD_PORT invalide, non démarré.")
        return None
    runner = web.AppRunner(creer_app(bot, db_handler, env,
                                     github_stats=True),
                           access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    _runner_actuel = runner
    logger.info("Site public %s et dashboard %s démarrés sur le port %s.",
                _public_base_url(env), _admin_base_url(env), port)
    return runner
