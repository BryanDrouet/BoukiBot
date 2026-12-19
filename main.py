import discord, json, locale, database, datetime, logging, sys, os, requests, datetime, asyncio, tempfile, io
import rgpd
import apercu as apercu_demo
import anonymisation
import mp_serveur
from types import SimpleNamespace
import statut as statut_bot
from chemins_donnees import chemin_donnees, dossier_donnees
from discord.ext.commands import AutoShardedBot
from babel.dates import format_datetime
from datetime import datetime
from config import *
from announces import (handle_command, publier_annonce_libre,
                       lister_annonces, modifier_annonce,
                       supprimer_annonce, dupliquer_annonce)
from guild_config import (get_config, set_config, module_actif,
                          pluriel_monnaie, valider_monnaie, valider_mode,
                          nom_role_canonique, CHAMPS_VIDABLES,
                          vider_champ)
from presence_config import (charger_textes as charger_textes_presence,
                             enregistrer_textes as enregistrer_textes_presence,
                             est_serveur_historique)
from presentation import (harmoniser, creer_embed, embed_erreur,
                          embed_succes, montant, nombre, duree, usage,
                          embed_aide, categories_aide, set_contexte_serveur,
                          textes_presence, pages_log_demarrage, VuePagesLog,
                          texte_localise, langue_contexte,
                          TraducteurCommandes, pseudo_discord)
from i18n import LANGUES
from discord import app_commands
from synchronisation import synchroniser_commandes
from logs_persistants import publier_log
from reponses import (attribution as _attribution_brute,
                      executer_slash_public, latence_ms,
                      repondre_erreur)

try:
    locale.setlocale(locale.LC_TIME, 'fr_FR.UTF-8')
except locale.Error:
    pass  # locale fr absente (hors Docker) : on garde la locale par défaut
discord_error_rgb_code = discord.Color.from_rgb(239, 83, 80)
intents = discord.Intents.default()
# Slash uniquement. Message Content reste nécessaire pour lire les
# réponses aux jeux interactifs et assistants guidés (wait_for).
intents.message_content = True
intents.members = True  # classement, rôles à salaire, recherche de membres
# AutoShardedBot : 1 shard à notre taille, discord.py en ajoutera
# seul quand le nombre de serveurs grandira (obligatoire à 2 500,
# gratuit). Présence, dashboard et sync des commandes inchangés.
bot = AutoShardedBot(command_prefix=None, intents=intents)
db_handler = database.pythonboat_database_handler(bot)

sys.stdout.reconfigure(encoding='utf-8')
logger = logging.getLogger(f"{nom_bot}")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter('%(message)s'))
    logger.addHandler(handler)

os.makedirs("cache", exist_ok=True)
log_filename = datetime.now().strftime("cache/logs_%Y-%m-%d_%H-%M-%S.txt")
file_handler = logging.FileHandler(log_filename, encoding="utf-8")
file_handler.setLevel(logging.INFO)
file_handler.setFormatter(logging.Formatter('%(levelname)s  |  %(asctime)s\n%(message)s\n\n'))
logger = logging.getLogger(nom_bot)  # ou "discord_bot", selon ton code
logger.setLevel(logging.INFO)
if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
    logger.addHandler(file_handler)
discord_logger = logging.getLogger('discord')
discord_logger.setLevel(logging.INFO)
if not any(isinstance(h, logging.FileHandler) for h in discord_logger.handlers):
    discord_logger.addHandler(file_handler)
gateway_logger = logging.getLogger('discord.gateway')
gateway_logger.setLevel(logging.INFO)
if not any(isinstance(h, logging.FileHandler) for h in gateway_logger.handlers):
    gateway_logger.addHandler(file_handler)
# Logs anonymisés : IDs et mentions rédigés avant écriture (RGPD).
anonymisation.installer_filtre_logs(logger, discord_logger, gateway_logger)

USERS_JSON = chemin_donnees("users.json")
if not os.path.exists(USERS_JSON) and os.path.exists("users.json"):
    # Migration : ancien emplacement à la racine (volume /app)
    try:
        os.makedirs(dossier_donnees(), exist_ok=True)
        with open("users.json", "r", encoding="utf-8") as _ancien:
            _contenu = _ancien.read()
        with open(USERS_JSON, "w", encoding="utf-8") as _nouveau:
            _nouveau.write(_contenu)
    except OSError:
        pass

async def transfer_money_to_vendor(vendeur_id, amount):
    try:
        with open(USERS_JSON, "r") as f:
            users_data = json.load(f)

        cle_vendeur = anonymisation.pseudonyme(vendeur_id)
        if cle_vendeur in users_data or str(vendeur_id) in users_data:
            entree = users_data.pop(str(vendeur_id), None) or users_data[cle_vendeur]
            new_balance = entree["cash"] + amount
            entree["cash"] = new_balance
            users_data[cle_vendeur] = entree

            fd, tmp_path = tempfile.mkstemp(dir=dossier_donnees(), prefix=".users-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(users_data, f, indent=4)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, USERS_JSON)
            except BaseException:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            print(f"Montant de {amount} ajouté au vendeur {anonymisation.pseudonyme_court(vendeur_id)}.")
        else:
            print(f"Vendeur {anonymisation.pseudonyme_court(vendeur_id)} non trouvé dans les données.")
    
    except Exception as e:
        print("Erreur lors du transfert d'argent au vendeur : " + anonymisation.rediger_texte(str(e)))

async def get_user_input(message, default_spell=True):
    # Timeout : un assistant abandonné ne doit pas bloquer une tâche
    # pour toujours (fuite mémoire + réponses captées des heures après).
    try:
        answer = await bot.wait_for(
            "message", timeout=180,
            check=lambda response: response.author == message.author
            and response.channel == message.channel)
    except asyncio.TimeoutError:
        return "cancel"  # les appelants traitent déjà l'annulation
    answer = answer.content
    if default_spell:
        answer = answer.lower().strip()

    return answer

async def get_user_id(param):
    reception_user_beta = str(param[1])
    reception_user = ""
    for i in range(len(reception_user_beta)):
        try:
            reception_user += str(int(reception_user_beta[i]))
        except:
            pass
    return reception_user

async def get_role_id_multiple(user_input):
    roles = user_input.split(" ")
    roles_clean = []

    for i in range(len(roles)):
        current_role = roles[i]
        new_current_role = ""
        for i in range(len(current_role)):
            try:
                new_current_role += str(int(current_role[i]))
            except:
                pass
        roles_clean.append(new_current_role)
    return roles_clean

async def get_role_id_single(parameter):
    role_beta = str(parameter)
    role_clean = ""
    for i in range(len(role_beta)):
        try:
            role_clean += str(int(role_beta[i]))
        except:
            pass
    return role_clean

async def send_embed(title, description, channel, color="default"):
    embed = creer_embed("info", titre=title, description=description)
    if color != "default":
        embed.color = color
    await channel.send(embed=embed)
    return

async def send_error(channel):
    await channel.send(embed=embed_erreur(
        "Erreur interne : réessaie dans un instant, et si ça persiste, "
        "demande de l'aide à un membre du staff."))
    return


def _t(texte_fr, cle=None, **valeurs):
    """Message direct dans la langue du contexte (serveur > locale).

    Clé core.* si elle existe au catalogue, sinon phrase.* sur le
    texte français, repli français. Voir presentation.texte_localise.
    """
    return texte_localise(texte_fr, cle=cle, **valeurs)


def _contexte_interaction(interaction):
    """Pose langue/mode/monnaie du serveur pour une interaction slash."""
    cfg = get_config(interaction.guild_id)
    set_contexte_serveur(
        cfg,
        interaction.guild.name if interaction.guild else None,
        locale=getattr(interaction, "locale", None))
    return cfg


def _attribution(interaction, nom_repli=None):
    """« 👤 @utilisateur a utilisé /commande » pour les réponses
    publiques : on voit toujours qui a lancé la commande."""
    commande = getattr(interaction, "command", None)
    nom = (getattr(commande, "qualified_name", None)
           or getattr(commande, "name", None) or nom_repli or "?")
    mention = interaction.user.mention
    try:
        texte = _t("{mention} a utilisé `/{commande}`",
                   mention=mention, commande=nom)
        return f"-# 👤 {texte}"
    except Exception:
        return _attribution_brute(mention, nom)


class AideView(discord.ui.View):
    """Menu de catégories de /help : chacun peut feuilleter l'aide.

    Les catégories des modules désactivés sur le serveur sont masquées.
    """

    def __init__(self, cfg=None, nom_serveur=None, locale=None):
        super().__init__(timeout=300)
        self.cfg = cfg or {}
        self.nom_serveur = nom_serveur
        self.locale = locale
        set_contexte_serveur(self.cfg, nom_serveur, locale=locale)
        options = [discord.SelectOption(
            label=_t("Vue d'ensemble"), value="accueil",
            emoji="📖", default=True)]
        for cle, (titre, _module, _commandes) in categories_aide(
                self.cfg.get("modules")).items():
            emoji, _, libelle = _t(titre).partition(" ")
            options.append(discord.SelectOption(
                label=libelle[:100], value=cle, emoji=emoji))
        self.menu = discord.ui.Select(
            placeholder=_t("Choisis une catégorie de commandes…"),
            options=options)
        self.menu.callback = self._choisir
        self.add_item(self.menu)

    async def _choisir(self, interaction):
        choix = self.menu.values[0]
        for option in self.menu.options:
            option.default = option.value == choix
        await interaction.response.edit_message(
            embed=embed_aide(
                None if choix == "accueil" else choix,
                cfg=self.cfg, nom_serveur=self.nom_serveur,
                locale=getattr(interaction, "locale", self.locale)),
            view=self)


# ---------------------------------------------------------------------------
# Présence (« joue à ») tournante et dashboard web.
# on_ready peut se redéclencher à chaque reconnexion : gardes anti-doublon.
# ---------------------------------------------------------------------------
_presence_task = None
_latence_task = None
_dashboard_demarre = False
_dashboard_etat = "non démarré"
_commandes_synchronisees = False
_rgpd_purge_faite = False


async def _purges_rgpd_demarrage():
    """Rétention RGPD au démarrage (une fois) : serveurs quittés depuis
    plus de 30 jours purgés, logs fichier de plus de 30 jours supprimés.
    Ne doit jamais bloquer ni faire planter le démarrage."""
    global _rgpd_purge_faite
    if _rgpd_purge_faite:
        return
    _rgpd_purge_faite = True
    try:
        migres = await asyncio.to_thread(
            rgpd.pseudonymiser_donnees_stockees)
        if migres:
            logger.info(
                "RGPD : pseudonymisation des données stockées "
                f"({sum(migres.values())} identifiant(s) dans "
                f"{len(migres)} fichier(s)).")
        dettes = await asyncio.to_thread(rgpd.remettre_dettes_a_zero)
        if dettes:
            logger.info(
                "Équilibrage : dettes héritées remises à zéro "
                f"({sum(dettes.values())} compte(s) dans "
                f"{len(dettes)} fichier(s)).")
        nb_sauv = await asyncio.to_thread(
            rgpd.purger_sauvegardes_migration)
        if nb_sauv:
            logger.info(
                f"RGPD : {nb_sauv} sauvegarde(s) pré-migration supprimée(s).")
    except Exception as erreur:
        logger.info(f"RGPD : pseudonymisation impossible : {erreur}")
    try:
        purges = await asyncio.to_thread(
            rgpd.purger_serveurs_partis, [g.id for g in bot.guilds])
        if purges:
            logger.info(
                f"RGPD : {len(purges)} serveur(s) quitté(s) purgé(s) "
                "après le délai de rétention.")
    except Exception as erreur:
        logger.info(f"RGPD : purge des serveurs partis impossible : {erreur}")
    try:
        nb_logs = await asyncio.to_thread(rgpd.purger_logs_cache, "cache")
        if nb_logs:
            logger.info(f"RGPD : {nb_logs} ancien(s) log(s) supprimé(s).")
    except Exception as erreur:
        logger.info(f"RGPD : purge des logs impossible : {erreur}")


async def _rotation_presence():
    """Fait tourner le statut du bot, générique multi-serveurs.

    Textes personnalisés (database/presence.json, édités via
    /config presence ou le dashboard par les gérants du serveur
    historique) prioritaires sur la rotation par défaut. La présence
    est globale au bot : Discord ne permet pas un statut par serveur.
    Replis par variables d'environnement :
    - PRESENCE_ROTATION=0 : désactive la rotation (statut fixe /help).
    - PRESENCE_TEXTE : un texte fixe unique, prioritaire sur tout.
    - PRESENCE_INTERVALLE_MINUTES : délai entre deux statuts (défaut 5).
    """
    fixe = os.environ.get("PRESENCE_TEXTE", "").strip()
    if fixe:
        await bot.change_presence(
            status=discord.Status.online,
            activity=discord.Activity(
                name=fixe, type=discord.ActivityType.playing))
        return
    if os.environ.get("PRESENCE_ROTATION", "1") == "0":
        await bot.change_presence(
            status=discord.Status.online,
            activity=discord.Activity(
                name="/help • l'économie de ton serveur",
                type=discord.ActivityType.playing))
        return
    try:
        intervalle = max(1, int(os.environ.get(
            "PRESENCE_INTERVALLE_MINUTES", "5"))) * 60
    except ValueError:
        intervalle = 300
    index = 0
    while True:
        # Relu à chaque tour : un changement via /config presence ou le
        # dashboard prend effet sans redémarrage.
        home = os.environ.get("GUILD_ID")
        monnaie_home = pluriel_monnaie(get_config(home)) if home else None
        textes = textes_presence(
            len(bot.guilds) or 1,
            personnalises=charger_textes_presence(),
            monnaie_nom=monnaie_home)
        type_activite, texte = textes[index % len(textes)]
        index += 1
        try:
            await bot.change_presence(
                status=discord.Status.online,
                activity=discord.Activity(
                    name=texte,
                    type=getattr(discord.ActivityType, type_activite)))
        except discord.HTTPException:
            pass
        # Réveil immédiat si la présence vient d'être modifiée
        # (dashboard / /config presence), sinon prochain tour.
        evenement = getattr(bot, "_presence_a_recharger", None)
        if evenement is None:
            evenement = bot._presence_a_recharger = asyncio.Event()
        try:
            await asyncio.wait_for(evenement.wait(), intervalle)
            index = 0
        except asyncio.TimeoutError:
            pass
        evenement.clear()


async def _echantillonner_latence():
    """Historique latence 24 h pour la page Statut, toutes les 5 min."""
    import statut as statut_bot
    while True:
        try:
            statut_bot.enregistrer_echantillon(bot)
        except Exception:
            pass
        await asyncio.sleep(300)


@bot.event
async def on_ready():
    global _presence_task, _latence_task, _dashboard_demarre, _dashboard_etat, _commandes_synchronisees
    await _purges_rgpd_demarrage()
    try:
        from presentation import definir_icone_bot
        avatar = getattr(getattr(bot, "user", None),
                         "display_avatar", None)
        url = getattr(avatar, "url", None)
        if url:
            definir_icone_bot(str(url).split("?")[0] + "?size=128")
    except Exception:
        pass
    if _presence_task is None or _presence_task.done():
        _presence_task = asyncio.create_task(_rotation_presence())
    if _latence_task is None or _latence_task.done():
        _latence_task = asyncio.create_task(_echantillonner_latence())
    if not _dashboard_demarre:
        _dashboard_demarre = True
        try:
            from dashboard import demarrer_dashboard
        except ImportError:
            # Distribution « bot seul » : pas de module dashboard,
            # le bot fonctionne entièrement en slash commands.
            _dashboard_etat = "désactivé"
        else:
            try:
                runner = await demarrer_dashboard(bot, db_handler)
                _dashboard_etat = "actif" if runner else "désactivé"
            except Exception as erreur:  # le dashboard ne doit jamais tuer le bot
                _dashboard_etat = "échec au démarrage"
                logger.info(f"Dashboard non démarré : {erreur}")

    channel = bot.get_channel(log_channel)
    # Synchronisation des slash commands : globale uniquement.
    # L'ancienne copie sur le serveur historique doublait chaque
    # commande dans l'autocomplétion de ce serveur : on purge ces
    # copies (clear + sync guild vide, idempotent), puis sync
    # globale. Propagation Discord jusqu'à une heure.
    global _commandes_synchronisees
    if not _commandes_synchronisees:
        _commandes_synchronisees = True
        # Descriptions slash localisées (clés cmd.* des catalogues),
        # à brancher avant la synchronisation pour que Discord
        # reçoive les localisations.
        try:
            await bot.tree.set_translator(TraducteurCommandes())
        except Exception as erreur:
            logger.info(f"Traducteur de commandes non branché : {erreur}")
        guild_obj = None
        guild_id = os.environ.get("GUILD_ID")
        if guild_id:
            try:
                guild_obj = discord.Object(id=int(guild_id))
            except ValueError:
                guild_obj = None
        try:
            synced = await synchroniser_commandes(
                bot.tree, guild=guild_obj, journaliser=logger.info)
        except Exception as erreur:
            logger.info(f"Synchronisation des commandes impossible : {erreur}")
            synced = bot.tree.get_commands()
    else:
        synced = bot.tree.get_commands()
    nb_commands = len(synced)
    if channel:
        commit = (os.environ.get("SOURCE_COMMIT")
                  or os.environ.get("GIT_COMMIT"))
        mode_home = None
        if os.environ.get("GUILD_ID"):
            try:
                mode_home = get_config(
                    os.environ["GUILD_ID"]).get("mode")
            except Exception:
                mode_home = None
        def _pages_demarrage():
            return pages_log_demarrage(
                len(bot.tree.get_commands()), len(bot.guilds), commit,
                debug=statut_bot.infos_debug(
                    bot, dashboard_etat=_dashboard_etat, mode=mode_home))

        await publier_log(bot, channel, _pages_demarrage(),
                          "Démarrage",
                          f"{nb_commands} commandes • "
                          f"{len(bot.guilds)} serveur(s)",
                          journaliser=logger.info,
                          regenerer=_pages_demarrage)

    check_status = await db_handler.check_json()

    if isinstance(check_status, str) and check_status.startswith("error"):
        channel = bot.get_channel(log_channel)
        color = discord.Color.red()
        embed = discord.Embed(title=f"Erreur critique. Le fichier JSON est corrompu ou a des variables manquantes.\n\n", description=f"Contacte un administrateur ou supprimer la base de données JSON, mais faites une sauvegarde avant -\n", color=color)
        embed.add_field(name="", value=f"cela entraînera la recréation de la configuration par défaut, mais aussi **supprimer toutes les données utilisateur**\n\n")
        if channel:
            await publier_log(bot, channel, [harmoniser(embed)],
                              "Erreur critique base JSON",
                              journaliser=logger.info)
        await bot.close()
    
    logger.info(f"✅ {bot.user} est connecté ! {nb_commands} commandes slash synchronisées.")

not_done = False
@bot.event
async def on_command_error(ctx, error):
    pass

@bot.tree.command(name="ping", description="🏓 Latence du bot")
async def ping(interaction: discord.Interaction):
    _contexte_interaction(interaction)
    # bot.latency vaut NaN avant le premier heartbeat (démarrage,
    # reconnexion) : round(NaN) plantait et /ping restait muet.
    latence = latence_ms(bot.latency)
    if latence is None:
        description = _t(
            "Latence en cours de mesure — je réponds présent.")
    else:
        description = _t(
            "Latence : `{latence} ms` — je réponds présent.",
            latence=nombre(latence))
    embed = creer_embed(
        "info", titre="🏓 Pong !",
        description=f"{_attribution(interaction, 'ping')}\n"
                    f"{description}")
    await interaction.response.send_message(
        embed=embed,
        allowed_mentions=discord.AllowedMentions(users=False))

@bot.tree.command(name="statuts", description="📊 État du bot et de ses shards")
async def statuts(interaction: discord.Interaction):
    _contexte_interaction(interaction)
    etat = statut_bot.etat_bot(bot)
    lignes = [_t("État : **{etat}**", etat=_t(etat["etat"])),
              _t("Serveurs : {nombre}", nombre=nombre(etat["serveurs"])),
              _t("En ligne depuis : {duree}",
                 duree=statut_bot.formater_duree(
                     etat["uptime_secondes"], langue_contexte()))]
    for shard in etat["shards"]:
        latence = (f"{nombre(shard['latence_ms'])} ms"
                   if shard["latence_ms"] is not None else "—")
        lignes.append(f"Shard {shard['id']} : {latence}")
    if etat["commit"]:
        lignes.append(_t("Version : `{version}`", version=etat["commit"]))
    embed = creer_embed(
        "info", titre="📊 Statuts",
        description=_attribution(interaction, "statuts")
        + "\n" + "\n".join(lignes))
    await interaction.response.send_message(
        embed=embed,
        allowed_mentions=discord.AllowedMentions(users=False))

class PostModal(discord.ui.Modal, title="Créer un post"):
    def __init__(self, post_type: str, message: discord.Message = None, prefill: dict = None):
        super().__init__(title=_t("Créer un post"))
        self.post_type = post_type
        self.message = message

        self.title_input = discord.ui.TextInput(
            label=_t("Titre du post"),
            default=prefill["title"] if prefill else "",
            max_length=100
        )
        self.content_input = discord.ui.TextInput(
            label=_t("Contenu du message (Markdown autorisé)"),
            style=discord.TextStyle.paragraph,
            default=prefill["content"] if prefill else "",
            max_length=2000
        )
        self.image_url_input = discord.ui.TextInput(
            label=_t("Lien d'image (facultatif)"),
            required=False,
            default=prefill["image"] if prefill else ""
        )

        self.add_item(self.title_input)
        self.add_item(self.content_input)
        self.add_item(self.image_url_input)

    async def on_submit(self, interaction: discord.Interaction):
        _contexte_interaction(interaction)
        await interaction.response.defer(ephemeral=True)
        now = format_datetime(datetime.now(), format="dd/MM/y 'à' HH:mm", locale="fr_FR")

        channel = bot.get_channel(get_config(interaction.guild_id)["salon_posts"]) or interaction.channel

        if self.message:
            now = datetime.now().strftime("%d/%m/%Y à %H:%M")
            embed = discord.Embed(
                title=f"[{self.post_type}] {self.title_input.value}",
                description=self.content_input.value,
                color=discord.Color.blue()
            )
            embed.set_footer(text=f"ID : {self.message.id}")
            embed.set_author(
				name=f"{pseudo_discord(interaction.user)} • AuthorID : {anonymisation.pseudonyme(interaction.user.id)}",
				icon_url=interaction.user.display_avatar.url
			)
            if self.image_url_input.value:
                embed.set_image(url=self.image_url_input.value)

            await self.message.edit(embed=harmoniser(embed))
            await interaction.followup.send(_t("✅ Ton post a été modifié !"), ephemeral=True)

        else:  # Nouveau post
            temp_embed = discord.Embed(
                title=f"[{self.post_type}] {self.title_input.value}",
                description=self.content_input.value,
                color=discord.Color.blue()
            )
            temp_embed.set_author(
                name=pseudo_discord(interaction.user),
                icon_url=interaction.user.display_avatar.url
            )
            message = await channel.send(embed=harmoniser(temp_embed))

            embed = temp_embed
            embed.set_footer(text=f"ID : {message.id}")
            embed.set_author(
                name=f"{pseudo_discord(interaction.user)} • AuthorID : {anonymisation.pseudonyme(interaction.user.id)}",
                icon_url=interaction.user.display_avatar.url
            )
            if self.image_url_input.value:
                embed.set_image(url=self.image_url_input.value)

            await message.edit(embed=harmoniser(embed))
            await message.add_reaction("👍")
            await message.add_reaction("👎")
            await message.create_thread(name="Commentaires")
            await interaction.followup.send(_t("✅ Ton post a été publié !"), ephemeral=True)

class TypeSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="RP", description=_t("Message roleplay"), emoji="🎭"),
            discord.SelectOption(label="HRP", description=_t("Message hors roleplay"), emoji="💬")
        ]
        super().__init__(placeholder=_t("Choisis RP ou HRP"), min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(PostModal(self.values[0]))

class SelectView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)
        self.add_item(TypeSelect())

# /post regroupe l'ancien trio /post publier + /post modifier + /supprimer.
groupe_post = app_commands.Group(
    name="post", description="📝 Posts RP/HRP du serveur")
bot.tree.add_command(groupe_post)


async def _posts_actifs(interaction):
    """False (avec message) si le module posts est désactivé ici."""
    cfg = _contexte_interaction(interaction)
    if module_actif(cfg, "posts"):
        return True
    await interaction.response.send_message(
        embed=embed_erreur(
            "Le module **posts** est désactivé sur ce serveur. "
            "Un administrateur peut le réactiver avec `/config modules`."),
        ephemeral=True)
    return False


@groupe_post.command(name="publier", description="📝 Créer un post RP/HRP")
async def poster(interaction: discord.Interaction):
    if not await _posts_actifs(interaction):
        return
    await interaction.response.send_message(_t("🎭 Choisis le type de message :"), view=SelectView(), ephemeral=True)

@groupe_post.command(name="modifier", description="✏️ Modifier un de tes posts")
@app_commands.describe(message_id="L'identifiant du message à modifier")
async def modifier(interaction: discord.Interaction, message_id: str):
    if not await _posts_actifs(interaction):
        return
    channel = interaction.channel
    try:
        message = await channel.fetch_message(int(message_id))
    except discord.NotFound:
        return await interaction.response.send_message(_t("❌ Message introuvable."), ephemeral=True)

    if not message.embeds:
        return await interaction.response.send_message(_t("❌ Ce message ne contient pas d'embed."), ephemeral=True)

    embed = message.embeds[0]

    # Extraction de l'AuthorID dans embed.author.name (ex: "Pseudo • AuthorID : 1234567890")
    author_id_in_author = None
    if embed.author and embed.author.name:
        author_name = embed.author.name
        if "AuthorID :" in author_name:
            author_id_in_author = author_name.split("AuthorID :")[-1].strip()

    # Extraction du message ID dans le footer comme avant
    message_id_in_footer = None
    if embed.footer and embed.footer.text:
        footer = embed.footer.text
        parts = footer.split("•")
        for part in parts:
            if "ID :" in part:
                message_id_in_footer = part.split("ID :")[-1].strip()

    if not message_id_in_footer or not author_id_in_author:
        return await interaction.response.send_message(_t("❌ Impossible de vérifier l'identité du message."), ephemeral=True)

    if str(message.id) != message_id_in_footer or author_id_in_author not in (str(interaction.user.id), anonymisation.pseudonyme(interaction.user.id)):
        return await interaction.response.send_message(_t("❌ Tu ne peux modifier que tes propres posts."), ephemeral=True)

    # Suite normale : préparation modal, etc.
    post_type = "RP" if "RP" in embed.title else "HRP"
    prefill_data = {
        "title": embed.title.replace("[RP] ", "").replace("[HRP] ", "") if embed.title else "",
        "content": embed.description if embed.description else "",
        "image": embed.image.url if embed.image else ""
    }

    await interaction.response.send_modal(PostModal(post_type=post_type, message=message, prefill=prefill_data))

@groupe_post.command(name="supprimer", description="🗑️ Supprimer un de tes posts")
@app_commands.describe(message_id="L'identifiant du message à supprimer")
async def supprimer(interaction: discord.Interaction, message_id: str):
    if not await _posts_actifs(interaction):
        return
    channel = interaction.channel
    try:
        message = await channel.fetch_message(int(message_id))
    except discord.NotFound:
        return await interaction.response.send_message(_t("❌ Message introuvable."), ephemeral=True)

    if not message.embeds:
        return await interaction.response.send_message(_t("❌ Ce message ne contient pas d'embed."), ephemeral=True)

    embed = message.embeds[0]

    # Extraction de l'AuthorID dans embed.author.name (ex: "Pseudo • AuthorID : 1234567890")
    author_id_in_author = None
    if embed.author and embed.author.name:
        author_name = embed.author.name
        if "AuthorID :" in author_name:
            author_id_in_author = author_name.split("AuthorID :")[-1].strip()

    # Extraction du message ID dans le footer comme avant
    message_id_in_footer = None
    if embed.footer and embed.footer.text:
        footer = embed.footer.text
        parts = footer.split("•")
        for part in parts:
            if "ID :" in part:
                message_id_in_footer = part.split("ID :")[-1].strip()

    if not message_id_in_footer or not author_id_in_author:
        return await interaction.response.send_message(_t("❌ Impossible de vérifier l'identité du message."), ephemeral=True)

    if str(message.id) != message_id_in_footer or author_id_in_author not in (str(interaction.user.id), anonymisation.pseudonyme(interaction.user.id)):
        return await interaction.response.send_message(_t("❌ Tu ne peux supprimer que tes propres posts."), ephemeral=True)

    await message.delete()
    await interaction.response.send_message(_t("✅ Ton post a été supprimé avec succès."), ephemeral=True)

"""
--------------------------------
  COMMANDE EN COURS DE CRATION
--------------------------------

@bot.tree.command(name="test", description=f"Commande réservée aux gérants {nom_bot}")
async def test(interaction: discord.Interaction):
    roles = [role.name for role in interaction.user.roles]
    if f"{Gerant}" not in roles:
        embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=discord_error_rgb_code)
        await interaction.response.send_message(embed=harmoniser(embed), ephemeral=True)
        return
    embed = discord.Embed(description=f"✅ Commande test réussie !", color=discord.Color.green())
    await interaction.response.send_message(embed=harmoniser(embed))
"""

# Anciennes commandes texte connues : un rappel slash court, au
# maximum une fois par heure et par personne/salon, jamais d'exécution.
_ANCIENNES_COMMANDES = (
    mp_serveur.COMMANDES_MP | mp_serveur.COMMANDES_SERVEUR_UNIQUEMENT
    | {"bal", "bl", "dep", "dp", "with", "pay", "lb", "info",
       "aventure", "adv", "av", "moduleinfo", "edit", "edit_currency",
       "change-income-reset", "new-item", "item-create", "delete-item",
       "remove-item", "clean-lb", "add-role-income",
       "delete-income-role", "remove-role-income",
       "delete-role-income", "remove-role-money",
       "update-income-solo", "economy-stats", "statistics"})
_RAPPELS_SLASH = {}


@bot.event
async def on_message(message):
    """Slash uniquement : les anciennes commandes « ! »/« + » ne sont
    plus exécutées. Si le nom est une ancienne commande connue, un
    rappel court est envoyé, au maximum une fois par heure et par
    personne dans le salon, pour ne jamais spammer. Tout le reste
    est ignoré en silence."""
    if message.author.bot or not message.content:
        return
    contenu = message.content.strip()
    if len(contenu) < 2 or contenu[0] not in "!+":
        return
    nom = contenu[1:].split(None, 1)[0].lower() if contenu[1:].strip() \
        else ""
    if nom not in _ANCIENNES_COMMANDES:
        return
    cle = (message.author.id, message.channel.id)
    maintenant = datetime.now().timestamp()
    if maintenant - _RAPPELS_SLASH.get(cle, 0) < 3600:
        return
    _RAPPELS_SLASH[cle] = maintenant
    if message.guild is not None:
        set_contexte_serveur(
            get_config(message.guild.id), message.guild.name,
            locale=getattr(message.guild, "preferred_locale", None))
    else:
        set_contexte_serveur(get_config(None))
    try:
        await message.channel.send(_t(
            "Les commandes texte n'existent plus : utilise les "
            "commandes slash, par exemple `/help`.",
            cle="core.commandes_slash_uniquement"))
    except discord.HTTPException:
        pass

async def executer_commande(command, param, message):
    """Garantie d'erreur : aucune commande ne plante en silence.

    Toute exception de la logique est journalisée (pseudonymisée par
    le filtre de logs, jamais de traceback affiché) et l'utilisateur
    reçoit un message clair traduit. Les erreurs Discord d'envoi
    (permissions, salon supprimé, rate limit) sont absorbées après
    journalisation : réessayer en boucle aggraverait le rate limit.
    """
    # Verrou par serveur : sérialise lecture -> modification ->
    # écriture de la base du serveur (doubles dépenses impossibles).
    # Jeux interactifs et assistants guidés exclus : ils réservent /
    # écrivent sous verrou à l'intérieur, sans bloquer le serveur
    # pendant l'attente d'une réponse.
    _INTERACTIVES = {"blackjack", "bj", "roulette", "rl",
                     "create-item", "new-item", "item-create",
                     "delete-item", "remove-item", "remove-user-item",
                     "clean-leaderboard", "clean-lb"}
    try:
        nom = command[0] if command else ""
        if message.guild is not None and nom not in _INTERACTIVES:
            database.set_current_guild(message.guild.id)
            async with db_handler.verrou_base():
                await _executer_commande_impl(command, param, message)
        else:
            await _executer_commande_impl(command, param, message)
    except discord.HTTPException as erreur:
        logger.info(f"Erreur Discord pendant une commande : {erreur}")
    except Exception:
        logger.exception("Erreur pendant une commande")
        try:
            await message.channel.send(
                f"{emoji_error}  " + _t(
                    "Une erreur est survenue, réessaie ou contacte le "
                    "staff.", cle="core.erreur_generique"))
        except Exception as erreur_envoi:
            logger.info(
                f"Message d'erreur impossible à envoyer : {erreur_envoi}")


async def _executer_commande_impl(command, param, message):
    """Logique métier des slash commands.

    `command` est la liste des mots de la commande (command[0] = nom),
    `param` la liste des paramètres (param[0] = nom, param[1..3] = arguments,
    "none" si absent), `message` un objet avec .author, .channel et .guild
    (vrai message Discord, ou adaptateur construit depuis une interaction).
    """
    if message.guild is None:
        set_contexte_serveur(
            get_config(None), locale=getattr(message, "locale", None))
        await message.channel.send(
            f"{emoji_error}  " + _t(
                "Les commandes de {nom} s'utilisent sur un serveur, pas "
                "en message privé.", cle="core.commandes_serveur_uniquement",
                nom=nom_bot))
        return
    database.set_current_guild(message.guild.id)
    cfg = get_config(message.guild.id)
    # Locale Discord de l'utilisateur (adaptateur _slash), repli
    # sur celle du serveur.
    locale = (getattr(message, "locale", None)
              or getattr(message.guild, "preferred_locale", None))
    set_contexte_serveur(cfg, message.guild.name, locale=locale)
    database.set_current_currency(cfg)
    Gerant = cfg["role_gerant"]
    Mafieux = cfg["role_mafieux"]
    channel = message.channel
    server = message.guild
    user = message.author.id
    user_mention = message.author.mention
    user_pfp = message.author.display_avatar.url
    username = pseudo_discord(message.author)
    nickname = username
    user_roles = [randomvar.id for randomvar in message.author.roles]
    roles = [role.name for role in message.author.roles]  # Liste des rôles sous forme de texte
    matched_roles = [r for r in [Gerant, Mafieux, cfg["role_banque"]] if r in roles]  # Liste des rôles trouvés

    if matched_roles:
        if len(matched_roles) == 1:
            staff_request = matched_roles[0]  # Un seul rôle
        else:
            staff_request = ", ".join(matched_roles[:-1]) + f" et {matched_roles[-1]}"  # Format correct pour plusieurs rôles
    else:
        staff_request = "Non Staff"

    logger.info(f"Commande appelée avec les paramètres : {param}\n" f"   |   Message reçu le {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}\n" f"   |   Statut : {staff_request}\n" f"   |   Utilisateur : {anonymisation.pseudonyme_court(user)}")

    command = command[0]

    # Modules désactivables par serveur (/config modules, dashboard).
    # Les commandes d'administration des items/salaires restent
    # accessibles aux gérants pour préparer le serveur module éteint.
    _MODULE_DE_LA_COMMANDE = {
        "blackjack": "jeux", "bj": "jeux", "roulette": "jeux", "rl": "jeux",
        "slut": "crime", "crime": "crime", "rob": "crime", "steal": "crime",
        "catalog": "boutique", "items": "boutique", "item-list": "boutique",
        "list-items": "boutique", "shop": "boutique",
        "buy-item": "boutique", "get-item": "boutique", "buy": "boutique",
        "use": "boutique", "use-item": "boutique",
        "inventory": "boutique", "user-inventory": "boutique",
        "give-item": "boutique",
        "collect": "salaires", "get-salary": "salaires",
        "update-income-solo": "salaires", "list-roles": "salaires",
        "list-income-roles": "salaires", "list-role-income": "salaires",
        "list-incomes": "salaires", "list-role": "salaires",
    }
    _module_requis = _MODULE_DE_LA_COMMANDE.get(command)
    if _module_requis and not module_actif(cfg, _module_requis):
        await channel.send(embed=embed_erreur(
            f"Le module **{_module_requis}** est désactivé sur ce "
            "serveur. Un administrateur peut le réactiver avec "
            "`/config modules`."))
        return

    # --------------
    # BLACKJACK GAME
    # --------------

    if command in [ "blackjack", "bj"]:
        if "none" in param[1] or param[2] != "none":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/blackjack <montant ou all>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        bet = param[1]
        if bet != "all":
            try:
                newAmount = []
                for char in bet:
                    if char != ",":
                        newAmount.append(char)
                bet = "".join(newAmount)
                bet = int(bet)
                if not 5 <= bet <= 100:
                    color = discord_error_rgb_code
                    embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`. Le pari doit être entre 5 et 100.\n", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/roulette <montant ou all> <case>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        bet = str(bet)

        try:
            status, bj_return = await db_handler.blackjack(user, bet, bot, channel, username, user_pfp, message)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{bj_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # --------------
    # ROULETTE GAME
    # --------------

    # ATTENTION : pour le moment la roulette n’est jouable que par UNE personne, le mode multijoueur n'est pas pris en charge

    if command in ["roulette", "rl"]:
        if "none" in param[1] or "none" in param[2]:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/roulette <montant ou all> <case>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
    
        bet = param[1]
        if bet != "all":
            try:
                newAmount = [char for char in bet if char != ","]
                bet = "".join(newAmount)
                bet = int(bet)
                if not 5 <= bet <= 100:
                    color = discord_error_rgb_code
                    embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`. Le pari doit être entre 5 et 100 {pluriel_monnaie(cfg)}.\n", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/roulette <montant ou all> <case>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        bet = str(bet)
    
        space = str(param[2]).lower().strip()
        if space not in ["odd", "even", "noir", "rouge", "black", "red"]:
            fail = 0
            try:
                space = int(space)
                if not (0 <= space <= 36):
                    fail = 1
            except Exception as e:
                logger.info(e)
                fail = 1
            if fail == 1:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<case>`.\n\nUtilisation : `/roulette <montant ou all> <case>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
    
        if space == "black":
            space = "noir"
        elif space == "red":
            space = "rouge"
    
        try:
            status, roulette_return = await db_handler.roulette(user, bet, space, bot, channel, username, user_pfp, user_mention)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{roulette_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #       SLUT
    # --------------

    if command in ["slut"]:
        if not (Mafieux in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Mafieux}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        else:
            try:
                status, slut_return = await db_handler.slut(user, channel, username, user_pfp)
    
                if status == "error":
                    color = discord_error_rgb_code
                    embed = discord.Embed(description=f"{slut_return}", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except Exception as e:
                logger.info(e)
                await send_error(channel)

    # -------------------
    #       ADVENTURE
    # -------------------
    
    if command in ["adventure", "aventure", "adv", "av"]:
        if Mafieux in staff_request:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Cette commande n'est pas accessible aux {Mafieux}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        else:
            try:
                status, adventure_return = await db_handler.adventure(user, channel, username, user_pfp)
                if status == "error":
                    color = discord_error_rgb_code
                    embed = discord.Embed(description=f"{adventure_return}", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except Exception as e:
                logger.info(e)
                await send_error(channel)
    
    # --------------
    #       CRIME
    # --------------

    if command in ["crime"]:
        if not (Mafieux in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Mafieux}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        
        try:
            status, crime_return = await db_handler.crime(user, channel, username, user_pfp)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{crime_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #       WORK
    # --------------

    if command in ["work"]:
        try:
            status, work_return = await db_handler.work(user, channel, username, user_pfp)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{work_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #       ROB
    # --------------

    if command in ["rob", "steal"]:
        if not (Mafieux in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Mafieux}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        
        if "none" in param[1] or param[2] != "none":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/rob <membre>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        user_to_rob = await get_user_id(param)

        try:
            status, rob_return = await db_handler.rob(user, channel, username, user_pfp, user_to_rob)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{rob_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #    BALANCE
    # --------------

    if command in ["balance", "bal", "bl"]:        
        if "none" in param[1]:
            userbal_to_check = user
            username_to_check = username
            userpfp_to_check = user_pfp
        elif param[1] != "none" and param[2] != "none":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `[user]`.\n\nUtilisation : `/banque solde <membre>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        else:
            userbal_to_check = await get_user_id(param)
            try:
                user_fetch = bot.get_user(int(userbal_to_check))
                username_to_check = pseudo_discord(user_fetch)
                userpfp_to_check = user_fetch.avatar
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `[user]`.\n\nUtilisation : `/banque solde <membre>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            await db_handler.balance(user, channel, userbal_to_check, username_to_check, userpfp_to_check, not_done)
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #       DEP
    # --------------

    elif command in ["deposit", "dep", "dp"]:
        if "none" in param[1] or param[2] != "none":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/banque deposer <montant ou all>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        amount = param[1]
        if amount != "all":
            try:
                newAmount = []
                for char in amount:
                    if char != ",":
                        newAmount.append(char)
                amount = "".join(newAmount)
                amount = int(amount)
                if amount < 1:
                    color = discord_error_rgb_code
                    embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/banque deposer <montant ou all>`", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/banque deposer <montant ou all>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            amount = str(amount)
            status, dep_return = await db_handler.deposit(user, channel, username, user_pfp, amount)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{dep_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #       WITH
    # --------------

    elif command in ["withdraw", "with"]:
        if "none" in param[1] or param[2] != "none":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/banque retirer <montant ou all>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        amount = param[1]
        if amount != "all":
            try:
                newAmount = []
                for char in amount:
                    if char != ",":
                        newAmount.append(char)
                amount = "".join(newAmount)
                amount = int(amount)
                if amount < 1:
                    color = discord_error_rgb_code
                    embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/banque retirer <montant ou all>`", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/banque retirer <montant ou all>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            amount = str(amount)
            status, with_return = await db_handler.withdraw(user, channel, username, user_pfp, amount)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{with_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #       GIVE
    # --------------

    elif command in ["give", "pay"]:
        if "none" in param[1] or "none" in param[2]:
            color = discord_error_rgb_code
            embed = discord.Embed(
                description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/banque donner <membre> <montant ou all>`\nInfo : pour les items utilise `/boutique donner` !",
                color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        reception_user = await get_user_id(param)

        try:
            user_fetch = bot.get_user(int(reception_user))
            logger.info(user_fetch)
            reception_user_name = pseudo_discord(user_fetch)

            if int(reception_user) == user:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Tu ne peux pas échanger de l’argent avec toi-même. Ce serait inutile.\n"
                                                  f"(Tu cherches peut-être la commande `add-money`.)", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<membre>`.\n\nUsage:"
                                              f"\n`give <membre> <montant ou all>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        amount = param[2]
        if amount != "all":
            try:
                newAmount = []
                for char in amount:
                    if char != ",":
                        newAmount.append(char)
                amount = "".join(newAmount)
                amount = int(amount)
                if amount < 1:
                    color = discord_error_rgb_code
                    embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/banque donner <membre> <montant ou all>`", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Argument non valide `<montant ou all>`.\n\nUtilisation : `/banque donner <membre> <montant ou all>`",
                    color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            amount = str(amount)
            status, give_return = await db_handler.give(user, channel, username, user_pfp, reception_user, amount, reception_user_name)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{give_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #  LEADERBOARD
    # --------------

    elif command in ["leaderboard", "lb"]:
        modes = ["-cash", "-bank", "-total"]
        page_number = 1
        mode_type = modes[2]
        server_name = server.name
        full_name = server_name  

        if "none" in param[1] and "none" in param[2]:
            page_number = 1
            mode_type = modes[2]
            full_name += " Leaderboard"
        elif param[1] != "none" and "none" in param[2]:
            if param[1] in modes:
                mode_type = param[1]
                page_number = 1
                if mode_type == "-total": full_name += " Leaderboard"
                if mode_type == "-cash": full_name += " Cash Leaderboard"
                if mode_type == "-bank": full_name += " Bank Leaderboard"
            else:
                try:
                    page_number = int(param[1])
                    mode_type = modes[2]
                    full_name += " Leaderboard"
                except:
                    color = discord_error_rgb_code
                    embed = discord.Embed(
                        description=f"{emoji_error}  Argument non valide `[-cash | -bank | -total]`.\n\nUsage:\n"
                                    f"`leaderboard [page] [-cash | -bank | -total]`", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
        else:
            try:
                page_number = int(param[1])
                mode_type = param[2]
                if mode_type == "-total": full_name += " Leaderboard"
                elif mode_type == "-cash": full_name += " Cash Leaderboard"
                elif mode_type == "-bank": full_name += " Bank Leaderboard"
                else:
                    color = discord_error_rgb_code
                    embed = discord.Embed(
                        description=f"{emoji_error}  Argument non valide `[-cash | -bank | -total]`.\n\nUsage:\n"
                                    f"`leaderboard [page] [-cash | -bank | -total]`", color=color)
                    embed.set_author(name=username, icon_url=user_pfp)
                    embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                    await channel.send(embed=harmoniser(embed))
                    return
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Argument non valide `[-cash | -bank | -total]`.\n\nUsage:\n"
                                f"`leaderboard [page] [-cash | -bank | -total]`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            status, lb_return = await db_handler.leaderboard(user, channel, username, full_name, page_number, mode_type, bot)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{lb_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #     HELP
    # --------------

    elif command in ["help", "info"]:
        await channel.send(
            embed=embed_aide(cfg=cfg, nom_serveur=message.guild.name,
                             locale=locale),
            view=AideView(cfg=cfg, nom_serveur=message.guild.name,
                          locale=locale))

    # --------------
    #  MODULE INFO
    # --------------

    elif command in ["module", "moduleinfo"]:
        if "none" in param[1] or param[2] != "none":
            color = discord_error_rgb_code
            embed = discord.Embed(
                description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin module-voir <module>`",
                color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        module = param[1]

        try:
            status, module_return = await db_handler.module(user, channel, module)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{module_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #   ADD-MONEY
    # --------------

    elif command == "add-money":
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1] or "none" in param[2]:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin argent-ajouter <membre> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        reception_user = await get_user_id(param)
        try:
            user_fetch = bot.get_user(int(reception_user))
            logger.info(user_fetch)
            reception_user_name = pseudo_discord(user_fetch)

        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<membre>`.\n\nUsage:"
                                              f"\n`add-money <membre> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        amount = param[2]
        try:
            newAmount = []
            for char in amount:
                if char != ",":
                    newAmount.append(char)
            amount = "".join(newAmount)
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin argent-ajouter <membre> <montant>`",
                    color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin argent-ajouter <membre> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return


        try:
            amount = str(amount)
            status, add_money_return = await db_handler.add_money(user, channel, username, user_pfp, reception_user, amount, reception_user_name)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{add_money_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #  REMOVE-MONEY
    # --------------

    elif command == "remove-money":
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1] or "none" in param[2]:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin argent-retirer <membre> <montant> [cash/banque]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        reception_user = await get_user_id(param)

        try:
            user_fetch = bot.get_user(int(reception_user))
            logger.info(user_fetch)
            reception_user_name = pseudo_discord(user_fetch)

        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<membre>`.\n\nUsage:"
                                              f"\n`remove-money <membre> <montant> [cash/banque]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        amount = param[2]
        try:
            newAmount = []
            for char in amount:
                if char != ",":
                    newAmount.append(char)
            amount = "".join(newAmount)
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin argent-retirer <membre> <montant> [cash/banque]`",
                    color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin argent-retirer <membre> <montant> [cash/banque]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        mode = "bank"
        if param[3] != "none":
            if param[3] in ["cash", "bank"]:
                mode = param[3]
            else:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `[cash/banque]`.\n\nUsage:"
                                                  f"\n`remove-money <membre> <montant> [cash/banque]`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            amount = str(amount)
            status, rm_money_return = await db_handler.remove_money(user, channel, username, user_pfp, reception_user, amount, reception_user_name, mode)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{rm_money_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # --------------
    #   EDIT VARS
    # --------------

    elif command in ["change", "edit"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1] or "none" in param[2] or "none" in param[3]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin module-regler <module> <variable> <nouvelle valeur>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if param[2] == "name":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Tu ne peux pas changer les noms de module.", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        module_name = param[1]
        variable_name = param[2]
        new_value = param[3]
        try:
            new_value = int(new_value)
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<nouvelle valeur>`.\n\nUtilisation : `/admin module-regler <module> <variable> <nouvelle valeur>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        try:
            status, edit_return = await db_handler.edit_variables(user, channel, username, user_pfp, module_name, variable_name, new_value)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{edit_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # ---------------------------
    #   CHANGE CURRENCY SYMBOL
    # ---------------------------

    elif command in ["change-currency", "edit_currency"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if param[1] == "none" and param[2] == "none" and param[3] == "none":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin monnaie [nom] [emoji] [pluriel]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        # /admin monnaie [nom] [emoji] [pluriel] :
        # +change-currency <emoji> [nom] [pluriel]. « none » = inchangé.
        new_emoji_name = None if param[1] == "none" else param[1]
        new_name = None if param[2] == "none" else param[2]
        new_plural = None if param[3] == "none" else param[3]

        try:
            status, emoji_edit_return = await db_handler.change_currency_symbol(user, channel, username, user_pfp, new_emoji_name, new_name, new_plural)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_edit_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # ---------------------------
    #   SET INCOME RESET
    # ---------------------------

    elif command in ["set-income-reset", "change-income-reset"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1]:
            color = discord_error_rgb_code
            embed = discord.Embed(
                description=f"{emoji_error}  Il manque des arguments.\n\nUsage: `set-income-reset <false/true>`",
                color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if param[1] not in ["true", "false"]:
            color = discord_error_rgb_code
            embed = discord.Embed(
                description=f"{emoji_error}  Il manque des arguments.\n\nUsage: `set-income-reset <false/true>`",
                color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        new_income_reset = param[1]

        try:
            status, new_income_reset_return = await db_handler.set_income_reset(user, channel, username, user_pfp,
                                                                                new_income_reset)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{new_income_reset_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # ---------------------------
    #   ITEM CREATION / Create item
    # ---------------------------

    elif command in ["create-item", "new-item", "item-create"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        currently_creating_item = True
        checkpoints = 0
        last_report = ""
        color = discord.Color.from_rgb(3, 169, 244)
        info_text = ":zero: Quel doit être le nom du nouvel article?\nCe nom doit être unique et ne pas dépasser 200 caractères.\nIl peut contenir des symboles et plusieurs mots."
        first_embed = discord.Embed(title="Infos de l'Item", description="Nom d'affichage\n.", color=color)
        first_embed.set_footer(text="Tape ``cancel`` pour quitter")
        await channel.send(info_text, embed=harmoniser(first_embed))

        while currently_creating_item:
            user_input = await get_user_input(message, default_spell=False)
            logger.info("réponse", checkpoints, "\n", user_input)
            if user_input == "cancel":
                await channel.send(f"{emoji_error}  " + _t("Commande annulée."))
                return

            if checkpoints == 0:
                if len(user_input) > 200:
                    await channel.send(f"{emoji_error} " + _t("La longueur maximale d’un nom d'item est de 200 caractères. Réessaie."))
                    continue
                elif len(user_input) < 3:
                    await channel.send(f"{emoji_error}  " + _t("La longueur minimale d’un nom d'item est de 3 caractères. Réessaie."))
                    continue
                item_display_name = user_input
                first_embed = discord.Embed(title="Infos de l'Item", color=color)
                first_embed.add_field(name="Nom d'affichage", value=f"{item_display_name}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter")
                next_info = ":one: Il nous faut maintenant un nom court, que les utilisateurs utiliseront pour acheter, donner etc. Un seul mot ! (vous pouvez utiliser des tirets et des underscores)"
                last_report = await channel.send(next_info, embed=harmoniser(first_embed))
                checkpoints += 1
                item_name = await get_user_input(message)
                logger.info(item_name)
                trial = 0

            if checkpoints == 1:
                trial +=1
                item_name = await get_user_input(message) if trial == 1 else user_input

                if len(item_name) > 10:
                    await channel.send(f"{emoji_error} " + _t("La longueur maximale pour un nom court d'item est de 10 caractères. Réessaie."))
                    continue
                elif len(item_name) < 3:
                    await channel.send(f"{emoji_error}  " + _t("La longueur minimale pour un nom court d'item est de 3 caractères. Réessaie."))
                    continue
                elif " " in item_name.strip():
                    logger.info(f"-{item_name}- -{item_name.strip()}")
                    await channel.send(f"{emoji_error}  " + _t("Le nom court doit être UN SEUL mot (tirets ou underscores acceptés), par exemple ``bouken-dore``."))
                    continue
                first_embed.add_field(name="Nom court", value=f"{item_name}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter")
                next_info = ":two: Combien doit coûter l’article à acheter?"
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 2:
                try:
                    cost = int(user_input)
                    if cost < 1:
                        await channel.send(f"{emoji_error}  " + _t("Prix invalide indiqué. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue
                except:
                    await channel.send(f"{emoji_error}  " + _t("Prix invalide indiqué. Réessaie, ou tape ``cancel`` pour quitter."))
                    continue
                first_embed.add_field(name="Prix", value=f"{cost}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":three: Donne une description de l'article.\nIl ne doit pas dépasser 200 caractères."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 3:
                if len(user_input) > 1000:
                    await channel.send(f"{emoji_error} " + _t("La longueur maximale pour une description d'item est de 1000 caractères. Réessaie."))
                    continue
                if user_input.lower() == "skip":
                    description = "none"
                else:
                    description = user_input
                first_embed.add_field(name="Description", value=f"{description}", inline=False)
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":four: Combien de temps cet article doit-il rester dans le magasin? (nombre entier, en jours)\nLa durée minimale est de 1 jour.\nSi aucune limite, réponds simplement ``skip``."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 4:
                try:
                    duration = int(user_input)
                    if duration < 1:
                        await channel.send(f"{emoji_error}  " + _t("Durée de temps invalide donnée. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue
                except:
                    if user_input.lower() == "skip":
                        duration = 99999 
                    else:
                        await channel.send(f"{emoji_error}  " + _t("Durée de temps invalide donnée. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue
                if duration == 99999:
                    duration_str = "unlimited"
                else:
                    duration_str = int(user_input)
                first_embed.add_field(name="Temps restant", value=f"{duration} jours restants")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":five: Combien de stock de cet article sera-t-il disponible?\nSi illimité, réponds simplement ``skip`` ou ``infinity``."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1
            elif checkpoints == 5:
                try:
                    stock = int(user_input)
                    if stock < 1:
                        await channel.send(f"{emoji_error}  " + _t("Valeur de stock non valide. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue
                except:
                    if user_input.lower() == "skip" or user_input.lower() == "infinity":
                        stock = "unlimited"
                    else:
                        await channel.send(f"{emoji_error}   " + _t("Valeur de stock non valide. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue

                first_embed.add_field(name="Stock restant", value=f"{stock}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":six: Quel est le montant MAX de cet article par utilisateur qui devrait être autorisé ?\nSi aucun, réponds simplement `skip`."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 6:
                try:
                    max_amount = int(user_input)
                    if max_amount < 1:
                        await channel.send(f"{emoji_error}  " + _t("Montant maximal indiqué non valide. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue
                except:
                    if user_input.lower() == "skip" or user_input.lower() == "infinity":
                        max_amount = "unlimited"
                    else:
                        await channel.send(f"{emoji_error}  " + _t("Montant maximal indiqué non valide. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue

                first_embed.add_field(name="Montant maxiumum", value=f"{max_amount}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":seven: Quel rôle(s) l’utilisateur doit-il déjà avoir pour acheter cet article?\nSi aucun, réponds simplement ``skip``. Pour les multiples, fais un ping des rôles avec un espace entre eux."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 7:
                try:
                    if user_input in ["skip", "none"]:
                        raise ValueError

                    roles_clean_one = await get_role_id_multiple(user_input)

                    required_roles = ""
                    for role_id in roles_clean_one:
                        try:
                            role = discord.utils.get(server.roles, id=int(role_id))
                            logger.info(role)
                            required_roles += f"{str(role.mention)} "
                        except:
                            await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                            raise NameError

                except NameError:
                    continue

                except ValueError:
                    if user_input in ["skip", "none"]:
                        required_roles = ["none"]

                except Exception as e:
                    await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                    continue
                try:
                    roles_id_required = roles_clean_one
                    logger.info(roles_id_required)
                except:
                    roles_id_required = ["none"]
                first_embed.add_field(name="Role requis", value=f"{required_roles}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":eight: Quels rôles devraient rendre l’achat de cet article impossible? (rôle(s) exclu)?\nSi aucun, réponds simplement ``skip``. Pour les multiples, fais un ping avec un espace entre elles."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1
                
            elif checkpoints == 8:
                try:
                    if user_input in ["skip", "none"]:
                        raise ValueError

                    roles_clean_two = await get_role_id_multiple(user_input)

                    excluded_roles = ""
                    for role_id in roles_clean_two:
                        try:
                            role = discord.utils.get(server.roles, id=int(role_id))
                            logger.info(role)
                            excluded_roles += f"{str(role.mention)} "
                        except:
                            await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                            raise NameError

                except NameError:
                    continue

                except ValueError:
                    if user_input in ["skip", "none"]:
                        excluded_roles = ["none"]

                except Exception as e:
                    await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                    continue
                try:
                    roles_id_excluded = roles_clean_two
                    logger.info(roles_id_excluded)
                except:
                    roles_id_excluded = ["none"]
                first_embed.add_field(name="Rôles donnés", value=f"{excluded_roles}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":nine: Quel(s) rôle(s) veux-tu donner lorsque cet article est acheté?\nSi aucun, réponds simplement ``skip``. Pour les multiples, fais un ping avec un espace entre elles."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 9:
                try:
                    if user_input in ["skip", "none"]:
                        raise ValueError

                    roles_clean_three = await get_role_id_multiple(user_input)

                    roles_give = ""
                    for role_id in roles_clean_three:
                        try:
                            role = discord.utils.get(server.roles, id=int(role_id))
                            logger.info(role)
                            roles_give += f"{str(role.mention)} "
                        except:
                            await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                            raise NameError

                except NameError:
                    continue

                except ValueError:
                    if user_input in ["skip", "none"]:
                        roles_give = ["none"]

                except Exception as e:
                    await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                    continue

                try:
                    roles_id_to_give = roles_clean_three
                except:
                    roles_id_to_give = ["none"]
                first_embed.add_field(name="Role à donner", value=f"{roles_give}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = ":keycap_ten: Quel(s) rôle(s) veux-tu retirer à l'utilisateur lorsqu’il achète cet article?\nSi aucun, réponds simplement ``skip``. Pour les multiples, fais un ping avec un espace entre elles."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 10:
                try:
                    if user_input in ["skip", "none"]:
                        raise ValueError

                    roles_clean_four = await get_role_id_multiple(user_input)

                    roles_remove = ""
                    for role_id in roles_clean_four:
                        try:
                            role = discord.utils.get(server.roles, id=int(role_id))
                            logger.info(role)
                            roles_remove += f"{str(role.mention)} "
                        except:
                            await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                            raise NameError

                except NameError as b:
                    logger.info(b)
                    continue

                except ValueError:
                    if user_input in ["skip", "none"]:
                        roles_remove = ["none"]

                except Exception as e:
                    await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
                    continue

                try:
                    roles_id_to_remove = roles_clean_four
                except:
                    roles_id_to_remove = ["none"]
                first_embed.add_field(name="Role à retirer", value=f"{roles_remove}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = "`11` Quel est le maximum de balance qu’un utilisateur peut avoir pour acheter cet article ?\nSi aucun, réponds simplement ``skip``."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 11:
                try:
                    max_bal = int(user_input)
                    if max_bal < 1:
                        await channel.send(f"{emoji_error}  " + _t("Solde maximal non valide. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue
                except:
                    if user_input.lower() == "skip":
                        max_bal = "none"
                    else:
                        await channel.send(f"{emoji_error}  " + _t("Solde maximal non valide. Réessaie, ou tape ``cancel`` pour quitter."))
                        continue
                first_embed.add_field(name="Balance maximale", value=f"{max_bal}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = "`12`: Quel message veux-tu que le bot réponde lorsque l’article est acheté?\nSi aucun, réponds simplement ``skip``."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 12:
                if len(user_input) > 150:
                    await channel.send(f"{emoji_error} " + _t("La longueur maximale d’un message de réponse est de 150 caractères. Réessaie."))
                    continue
                if user_input.lower() == "skip":
                    user_input = f"Merci d'avoir acheter cet article."
                reply_message = user_input
                first_embed.add_field(name="Message de réponse", value=f"{reply_message}", inline=False)
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = "`13`: L'article est-il vendu par quelqu'un en particulier ?\nSi aucun, réponds simplement ``skip``."
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 13:
                try:
                    if user_input in ["skip", "none"]:
                        raise ValueError
            
                    user_inputs = user_input.split()
                    if len(user_inputs) > 1:
                        await channel.send(f"{emoji_error} " + _t("Entre **une seule** mention ou un identifiant."))
                        continue
            
                    user_id = await get_user_id(user_inputs)
            
                    try:
                        user = await server.fetch_member(int(user_id))
                        vendeur = user.mention
                    except Exception as fetch_error:
                        logger.info(f"Erreur lors de fetch_member : {fetch_error}")
                        await channel.send(f"{emoji_error}  " + _t("Le membre attribué n’est pas valide ou introuvable. Réessaie."))
                        raise NameError
            
                except NameError:
                    continue
            
                except ValueError:
                    if user_input in ["skip", "none"]:
                        vendeur = "none"
                    else:
                        await channel.send(f"{emoji_error}  " + _t("Une erreur de valeur est survenue."))
                        continue
            
                except Exception as e:
                    logger.info(f"Erreur inattendue : {e}") 
                    await channel.send(f"{emoji_error}  " + _t("Une erreur s'est produite. Réessaie."))
                    continue
            
                first_embed.add_field(name="Vendeur", value=f"{vendeur}")
                first_embed.set_footer(text="Tape ``cancel`` pour quitter, ``skip`` pour sauter cette étape")
                next_info = "`14`: Quelle image doit avoir l’article? Entre l'URL complète !\nSi aucun, réponds simplement ``skip``"
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints += 1

            elif checkpoints == 14:
                if user_input.lower() == "skip":
                    user_input = f"EMPTY"
                    item_img_url = user_input
                else:
                    try:
                        rq = await asyncio.to_thread(requests.get, user_input, timeout=10)
                    except:
                        await channel.send(f"{emoji_error} " + _t("URL non trouvée. Réessaie ou ignore cette étape."))
                        continue
    
                    if rq.status_code != 200:
                        await channel.send(f"{emoji_error} " + _t("URL non trouvée. Réessaie ou ignore cette étape."))
                        continue
                    item_img_url = user_input
                    first_embed.set_thumbnail(url=item_img_url)
                next_info = f"{emoji_worked}  Article créé avec succès!"
                await last_report.edit(content=next_info, embed=harmoniser(first_embed))
                checkpoints = -1
                currently_creating_item = False

        try:
            status, create_item_return = await db_handler.create_new_item(item_display_name, item_name, cost, description, duration, stock, max_amount, roles_id_required, roles_id_to_give, roles_id_to_remove, max_bal, reply_message, item_img_url, roles_id_excluded, vendeur)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{create_item_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # ---------------------------
    #   DELETE ITEM - REMOVE ITEM
    # ---------------------------

    elif command in ["delete-item", "remove-item"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1]:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin item-supprimer <item>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        item_name = param[1]

        security_check = False
        sec_embed = discord.Embed(title="Attention", description="🚨 Cela supprimera définitivement l’élément, également pour chaque utilisateur!\nVoulez-vous continuer ? [y/N]", color=discord.Color.from_rgb(3, 169, 244))
        sec_embed.set_footer(text="Info : utiliser remove-user-item pour supprimer un élément d’un utilisateur spécifique.")
        await channel.send(embed=harmoniser(sec_embed))

        security_check_input = await get_user_input(message)
        if security_check_input.strip().lower() not in ["yes", "y"]:
            await channel.send(f"{emoji_error}  " + _t("Commande annulée."))
            return

        try:
            status, remove_item_return = await db_handler.remove_item(item_name)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{remove_item_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

        color = discord.Color.from_rgb(102, 187, 106)
        embed = discord.Embed(description=f"{emoji_worked}  L’article a été retiré du magasin.\nRemarque : supprime également de l’inventaire de tout le monde.", color=color)
        embed.set_author(name=username, icon_url=user_pfp)
        embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
        await channel.send(embed=harmoniser(embed))

        return

    # ---------------------------
    #   REMOVE USER ITEM
    # ---------------------------

    elif command in ["remove-user-item"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1]:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin item-retirer <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        player_ping = await get_user_id(param)

        try:
            user_fetch = bot.get_user(int(player_ping))
            logger.info(user_fetch)
            reception_user_name = pseudo_discord(user_fetch)
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<membre>`.\n\nUsage:"
                                              f"\n`remove-user-item <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[2]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin item-retirer <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        item_name = param[2]

        if "none" in param[3]: 
            amount = 1
        else:
            amount = param[3]

        try:
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `amount`.\n\nUtilisation : `/admin item-retirer <membre> <item> <montant>", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `amount`.\n\nUtilisation : `/admin item-retirer <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        try:
            status, remove_user_item_return = await db_handler.remove_user_item(user, channel, username, user_pfp, item_name, amount, player_ping, reception_user_name)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{remove_user_item_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return
    
    # ---------------------------
    #   REMOVE GONE USERS
    # ---------------------------

    elif command in ["clean-leaderboard", "clean-lb"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        # Aperçu d'abord : nombre exact annoncé, et zéro parti ne
        # demande aucune confirmation. Preuve du cache complet
        # incluse, sinon erreur et aucune suppression.
        try:
            status, nb_partis = await db_handler.compter_membres_partis(server)
        except Exception as e:
            logger.info(e)
            await send_error(channel)
            return
        if status == "error":
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{nb_partis}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        if not nb_partis:
            color = discord.Color.from_rgb(102, 187, 106)
            embed = discord.Embed(description=f"{emoji_worked} " + _t("Aucun membre parti à purger : tous les comptes sont ceux de membres présents."), color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        sec_embed = discord.Embed(title="Attention", description="🚨 " + _t("Cela supprimera définitivement les comptes des {nombre} membre(s) parti(s), soldes compris. Seuls les membres qui ont quitté le serveur sont concernés, et c'est irréversible.\nVoulez-vous continuer ? [y/N]", nombre=nb_partis), color=discord.Color.from_rgb(3, 169, 244))
        await channel.send(embed=harmoniser(sec_embed))

        security_check_input = await get_user_input(message)
        if security_check_input.strip().lower() not in ["yes", "y", "oui", "o"]:
            await channel.send(f"{emoji_error}  " + _t("Commande annulée."))
            return

        try:
            # Verrou seulement pour la suppression elle-même : la
            # commande est interactive (confirmation), donc hors du
            # verrou global de executer_commande.
            async with db_handler.verrou_base():
                status, clean_lb_return = await db_handler.clean_leaderboard(server)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{clean_lb_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
            return

        color = discord.Color.from_rgb(102, 187, 106) 
        embed = discord.Embed(description=f"{emoji_worked} {clean_lb_return} utilisateur(s) ont été supprimés de la base de données.", color=color)
        embed.set_author(name=username, icon_url=user_pfp)
        embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
        await channel.send(embed=harmoniser(embed))

        return

    # ---------------------------
    #   BUY ITEM
    # ---------------------------
    
    elif command in ["buy-item", "get-item", "buy"]:
        if "none" in param[1]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error} Il manque des arguments.\n\nUtilisation : `/boutique acheter <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        item_name = param[1]
    
        if "none" in param[2]:
            amount = 1
        else:
            amount = param[2]
    
        try:
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error} Argument non valide `amount`.\n\nUtilisation : `/boutique acheter <item> <montant>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error} Argument non valide `amount`.\n\nUtilisation : `/boutique acheter <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
    
        user_role_ids = [randomvar.id for randomvar in message.author.roles]
    
        try:
            status, buy_item_return = await db_handler.buy_item(user, channel, username, user_pfp, item_name, amount, user_role_ids, server, message.author)
                        
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{buy_item_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
    
            if isinstance(buy_item_return, dict):
                item_info = buy_item_return
            elif isinstance(buy_item_return, str):
                item_info = {"vendeur": "none", "price": 0}
            else:
                logger.info(f"Erreur: Type inattendu pour `buy_item_return`. Valeur: {buy_item_return}")
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error} Une erreur inattendue est survenue lors du traitement de l'achat.", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
    
            vendeur_mention = item_info.get("vendeur", "none")
            price = item_info.get("price", 0)
            vendeur_name = "Inconnu"
        
            if vendeur_mention == "none":
                color = discord.Color.green()
                embed = discord.Embed(description=f"{emoji_worked} Achat de **{item_name}** effectué avec succès pour {price * amount} {pluriel_monnaie(cfg)}. Aucun vendeur assigné.", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
    
            vendeur_id = vendeur_mention.strip('<@>').strip('!')
    
    
            if not vendeur_id.isdigit():
                logger.info(f"Erreur: ID du vendeur non valide - {vendeur_id}")
                vendeur_mention = "none"
            else:
                try:
                    vendeur = await server.fetch_member(int(vendeur_id))
                    vendeur_name = pseudo_discord(vendeur, "Inconnu")
    
                    if vendeur:
                        await vendeur.send(_t(
                            "Bonjour {vendeur},\n\nL'acheteur {acheteur} a "
                            "acheté ton item **{item}** pour {monnaie} "
                            "{prix} !", vendeur=vendeur_name,
                            acheteur=username, item=item_name,
                            monnaie=cfg["monnaie"],
                            prix=nombre(price * amount)))
    
                    # Vendeur déjà crédité dans la transaction d'achat.
    
                except discord.NotFound:
                    logger.info(f"Erreur: Vendeur avec ID {vendeur_id} introuvable.")
                except discord.Forbidden:
                    logger.info(f"Erreur: Accès refusé pour récupérer l'utilisateur {vendeur_id}.")
                except Exception as e:
                    logger.info(f"Erreur lors de la récupération du vendeur: {e}")
    
        except Exception as e:
            logger.info(f"Erreur dans le traitement de l'achat: {e}")
            await send_error(channel)
        return

    # ------------------------------------------------------
    #   GIVE ITEM - peut également être utilisé pour vendre
    # ------------------------------------------------------

    elif command in ["give-item"]:
        """
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        """

        if "none" in param[1]:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/boutique donner <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        player_ping = await get_user_id(param)

        try:
            user_fetch = bot.get_user(int(player_ping))
            logger.info(user_fetch)
            reception_user_name = pseudo_discord(user_fetch)
            logger.info(reception_user_name)

            if int(player_ping) == user:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Tu ne peux pas échanger d’objets avec toi-même. Cela serait inutile...", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<membre>`.\n\nUsage:"
                                              f"\n`give-item <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[2]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/boutique donner <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        item_name = param[2]

        if "none" in param[3]:
            amount = 1
        else:
            amount = param[3]

        try:
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `amount`.\n\nUtilisation : `/boutique donner <membre> <item short "
                                                  f"name> <montant>`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `amount`.\n\nUtilisation : `/boutique donner <membre> <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        try:
            status, give_item_return = await db_handler.give_item(user, channel, username, user_pfp, item_name, amount, player_ping, server, message.author, reception_user_name, False) # false is for spawn_mode = False
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{give_item_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # ---------------------------
    #   SPAWN ITEM - Si les admins veulent "give" à quelqu’un un article sans avoir à l’acheter et ensuite le donner
    # ---------------------------

    elif command in ["spawn-item"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return


        if "none" in param[1]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin item-attribuer <membre> <item> [amount]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        player_ping = await get_user_id(param)

        try:
            user_fetch = bot.get_user(int(player_ping))
            logger.info(user_fetch)
            reception_user_name = pseudo_discord(user_fetch)
            logger.info(reception_user_name)

        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<membre>`.\n\nUsage:"
                                              f"\n`spawn-item <membre> <item> [amount]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[2]:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin item-attribuer <membre> <item> [amount]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        item_name = param[2]

        if "none" in param[3]:
            amount = 1
        else:
            amount = param[3]

        try:
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{emoji_error}  Argument non valide `amount`.\n\nUtilisation : `/admin item-attribuer <membre> <item> [amount]`", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `amount`.\n\nUtilisation : `/admin item-attribuer <membre> <item> [amount]`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        try:
            status, give_item_return = await db_handler.give_item(user, channel, username, user_pfp, item_name, amount, player_ping, server, message.author, reception_user_name, True) # True is for spawn_mode = True
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{give_item_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # --------------
    #       USE ITEM - Retirer l’article de l’inventaire
    # --------------

    elif command in ["use", "use-item"]: 

        if "none" in param[1]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/boutique utiliser <item> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        else:
            item_used = param[1]

        if "none" in param[2]:  
            amount_used = 1    
        else:
            amount_used = param[2]
            try:
                amount_used = int(amount_used)
                if amount_used < 1:
                    raise ValueError("quantité négative ou nulle")
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Le montant doit être un nombre entier (entier).\n\nUtilisation : `/boutique utiliser <item> <montant>`",
                    color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            status, use_return = await db_handler.use_item(user, channel, username, user_pfp, item_used, amount_used)

            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{use_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        except Exception as e:
            logger.info(e)
            await send_error(channel)

    # ---------------------------------------
    #   CHECK INVENTORY (vérifier son propre inventaire)
    # ---------------------------------------

    elif command in ["inventory"]:
        user_to_check, user_to_check_uname, user_to_check_pfp = "self", "self", "self"
        if param[1] == "none":
            page_number = 1
        else:
            try:
                page_number = int(param[1])
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Numéro de page non valide.\n\nUtilisation : `/boutique inventaire [page]`", color=color)
                embed.set_footer(text="info : l’utiliser sans page une fois, la sortie montrera le nombre de pages total.\ninfo : utiliser user-inventory pour voir l’inventaire d’un autre utilisateur.")
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            status, inventory_return = await db_handler.check_inventory(user, channel, username, user_pfp, user_to_check, user_to_check_uname, user_to_check_pfp, page_number)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{inventory_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # --------------------------------------------------------
    #   CHECK USER INVENTORY (vérifier l’inventaire d’un autre utilisateur)
    # --------------------------------------------------------

    elif command in ["user-inventory"]:

        if "none" in param[1]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/boutique inventaire <membre> [page]`", color=color)
            embed.set_footer(text="info : utilise `/boutique inventaire` pour voir ton propre inventaire.")
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        else:
            user_to_check = await get_user_id(param)

            try:
                user_to_check_uname_b = bot.get_user(int(user_to_check))
                user_to_check_uname = pseudo_discord(user_to_check_uname_b)
                user_to_check_pfp = user_to_check_uname_b.display_avatar
                if int(user_to_check) == user:
                    user_to_check, user_to_check_uname, user_to_check_pfp = "self", "self", "self"
            except:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Ping invalide.\n\nUtilisation : `/boutique inventaire <membre> [page]`", color=color)
                embed.set_footer(text="info : utilise `/boutique inventaire` pour voir ton propre inventaire.")
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        if param[2] == "none":
            page_number = 1
        else:
            try:
                page_number = int(param[2])
            except Exception as error_code:
                logger.info(error_code)
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Numéro de page non valide.\n\nUtilisation : `/boutique inventaire <membre> [page]`", color=color)
                embed.set_footer(text="info : l’utiliser sans page une fois, la sortie montrera le nombre total de pages")
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return

        try:
            status, inventory_return = await db_handler.check_inventory(user, channel, username, user_pfp, user_to_check, user_to_check_uname, user_to_check_pfp, page_number)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{inventory_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # ---------------------------
    #   ITEMS CATALOG
    # ---------------------------

    elif command in ["catalog", "items", "item-list", "list-items", "shop"]:

        if "none" in param[1]:  
            item_check = "default_list"
        else:
            item_check = param[1]

        try:
            status, catalog_return = await db_handler.catalog(user, channel, username, user_pfp, item_check, server)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{catalog_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return


    # ---------------------------
    #   ADD ROLE INCOME ROLE
    # ---------------------------

    elif command in ["add-income-role", "add-role-income"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return
        
        await channel.send(_t("Info : le montant de salaire indiqué est un montant QUOTIDIEN.\nRappel : tu dois mettre à jour les salaires manuellement."))
        
        if "none" in param[1] or "none" in param[2]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin salaire-role-ajouter <rôle> <salaire>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        income_role = await get_role_id_single(param[1])

        try:
            role = discord.utils.get(server.roles, id=int(income_role))
        except Exception as e:
            logger.info(e)
            await channel.send(f"{emoji_error}  " + _t("Rôle invalide attribué."))
            return

        amount = param[2]
        try:
            newAmount = []
            for char in amount:
                if char != ",":
                    newAmount.append(char)
            amount = "".join(newAmount)
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin salaire-role-ajouter <rôle> <montant>`",
                    color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin salaire-role-ajouter <rôle> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        try:
            status, create_role_return = await db_handler.new_income_role(user, channel, username, user_pfp, income_role, amount)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{create_role_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # ---------------------------
    #   REMOVE ROLE
    # ---------------------------

    elif command in ["remove-income-role", "delete-income-role", "remove-role-income", "delete-role-income"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1]: 
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin salaire-role-retirer <rôle>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        income_role_beta = str(param[1]) 
        income_role = ""
        for i in range(len(income_role_beta)):
            try:
                income_role += str(int(income_role_beta[i]))
            except:
                pass

        try:
            role = discord.utils.get(server.roles, id=int(income_role))
        except Exception as e:
            logger.info(e)
            await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
            return

        try:
            status, remove_role_return = await db_handler.remove_income_role(user, channel, username, user_pfp, income_role)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{remove_role_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

        color = discord.Color.from_rgb(102, 187, 106) 
        embed = discord.Embed(description=f"{emoji_worked}  Le rôle n'a pas de salaire.", color=color)
        embed.set_author(name=username, icon_url=user_pfp)
        embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
        await channel.send(embed=harmoniser(embed))

        return

    # ---------------------------
    #   REMOVE MONEY BY ROLE
    # ---------------------------

    elif command in ["remove-money-role", "remove-role-money"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        if "none" in param[1] or "none" in param[2]: 
            color = discord_error_rgb_code
            embed = discord.Embed(
                description=f"{emoji_error}  Il manque des arguments.\n\nUtilisation : `/admin argent-role <rôle> <montant>`",
                color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        amount = param[2]
        try:
            newAmount = []
            for char in amount:
                if char != ",":
                    newAmount.append(char)
            amount = "".join(newAmount)
            amount = int(amount)
            if amount < 1:
                color = discord_error_rgb_code
                embed = discord.Embed(
                    description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin argent-role <rôle> <montant>`",
                    color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except:
            color = discord_error_rgb_code
            embed = discord.Embed(
                description=f"{emoji_error}  Argument non valide `<montant>`.\n\nUtilisation : `/admin argent-role <rôle> <montant>`", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        income_role = await get_role_id_single(param[1])

        try:
            role = discord.utils.get(server.roles, id=int(income_role))
        except Exception as e:
            logger.info(e)
            await channel.send(f"{emoji_error}  " + _t("Le rôle attribué n’est pas valide. Réessaie."))
            return

        try:
            status, remove_money_role_return = await db_handler.remove_money_role(user, channel, username, user_pfp, server, income_role, amount)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{remove_money_role_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # ---------------------------
    #   LIST INCOME ROLES
    # ---------------------------

    elif command in ["list-roles", "list-income-roles", "list-role-income", "list-incomes", "list-role"]:
        try:
            status, list_roles_return = await db_handler.list_income_roles(user, channel, username, user_pfp, server)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{list_roles_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return

    # ---------------------------
    #   UPDATE INCOMES
    # ---------------------------

    elif command in ["update-income"]:
        if not (Gerant in staff_request):
            color = discord_error_rgb_code
            embed = discord.Embed(description=f"🔒 Nécessite le rôle {Gerant}", color=color)
            embed.set_author(name=username, icon_url=user_pfp)
            embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
            await channel.send(embed=harmoniser(embed))
            return

        try:
            status, update_incomes_return = await db_handler.update_incomes(user, channel, username, user_pfp, server)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{update_incomes_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)

        color = discord.Color.from_rgb(102, 187, 106) 
        embed = discord.Embed(description=f"{emoji_worked}  Les utilisateurs ayant des rôles enregistrés ont reçu leurs revenus (dans leur compte bancaire).", color=color)
        embed.set_author(name=username, icon_url=user_pfp)
        embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
        await channel.send(embed=harmoniser(embed))

        return


    # ---------------------------
    #   UPDATE INCOME FOR YOURSELF ONLY
    # ---------------------------

    elif command in ["collect", "get-salary", "update-income-solo"]:

        try:
            status, update_incomes_return = await db_handler.update_incomes_solo(user, channel, username, user_pfp, server, user_roles)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{update_incomes_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
        return
    
    
    # ---------------------------
    #   economy stats
    # ---------------------------

    elif command in ["stats", "economy-stats", "statistics"]:

        try:
            status, economy_stats_return = await db_handler.economy_stats(user, channel, username, user_pfp, server)
            if status == "error":
                color = discord_error_rgb_code
                embed = discord.Embed(description=f"{economy_stats_return}", color=color)
                embed.set_author(name=username, icon_url=user_pfp)
                embed.set_footer(text=f"{nom_bot} | {format_datetime(datetime.now(), format='d MMMM y à HH:mm', locale='fr_FR')}", icon_url=BOT_ICON)
                await channel.send(embed=harmoniser(embed))
                return
        except Exception as e:
            logger.info(e)
            await send_error(channel)
            
        return
    
    # ---------------------------
    # START/STOP/MAINTENANCE/POST
    # ---------------------------
    
    await handle_command(command, user, username, user_pfp, staff_request, channel, bot, logger, guild_id=message.guild.id, locale=locale)
    


# ---------------------------------------------------------------------------
# SLASH COMMANDS — arborescence regroupée (audit du 18 décembre 2026)
#
# 47 commandes à plat -> 17 de premier niveau. Les commandes grand
# public très utilisées restent en accès direct (help, ping, work,
# adventure, crime, rob, slut, blackjack, roulette, leaderboard) ;
# le reste est regroupé par univers : /banque, /boutique, /salaire,
# /post, /annonce, /admin, /config (+ /donnees RGPD : 18e de premier
# niveau). Doublons fusionnés :
# inventory + user-inventory -> /boutique inventaire [membre] ;
# give-item (transfert entre membres) -> /boutique donner, distinct de
# spawn-item (attribution par un gérant) -> /admin item-attribuer ;
# start/stop/maintenance/post -> /annonce depart/retour/maintenance/arret.
#
# Chaque commande construit ses paramètres et appelle
# executer_commande : logique métier unique, slash uniquement.
# ---------------------------------------------------------------------------



async def _refus_mp(interaction, texte):
    await interaction.response.send_message(
        f"{emoji_error}  " + texte, ephemeral=True)


async def _resoudre_mp(interaction, serveur_cible=None):
    """(guild, member, cfg) pour une commande MP, ou None après refus.

    Cible ponctuelle (paramètre serveur) : ne change pas le choix
    mémorisé. Sans cible : choix mémorisé, ou sélection automatique
    s'il n'y a qu'un serveur normal commun. Mode et appartenance
    revérifiés à chaque commande.
    """
    set_contexte_serveur(get_config(None),
                         locale=getattr(interaction, "locale", None))
    if serveur_cible:
        guild, membre, cfg, etat = mp_serveur.resoudre_cible_mp(
            bot, interaction.user.id, serveur_cible)
    else:
        guild, membre, cfg, etat = mp_serveur.resoudre_serveur_mp(
            bot, interaction.user.id)
    if etat in ("ok", "auto"):
        return guild, membre, cfg
    if etat == "rp":
        await _refus_mp(interaction, _t(
            "**{serveur}** est en mode RP : les commandes se font sur "
            "le serveur, pas en message privé.",
            cle="core.mp.serveur_rp", serveur=guild.name))
    elif etat == "parti":
        await _refus_mp(interaction, _t(
            "Tu n'es plus membre de **{serveur}** : choisis un autre "
            "serveur avec `/serveur choisir`.",
            cle="core.mp.plus_membre",
            serveur=guild.name if guild else "?"))
    elif etat == "invalide":
        await _refus_mp(interaction, _t(
            "Ce serveur n'est pas disponible en message privé : "
            "vérifie que tu en es toujours membre et que le bot y est "
            "présent, puis choisis-en un avec `/serveur choisir`.",
            cle="core.mp.serveur_invalide"))
    elif etat == "choix_requis":
        await _refus_mp(interaction, _t(
            "Choisis d'abord ton serveur avec `/serveur choisir`, "
            "puis relance ta commande.", cle="core.mp.choix_requis"))
    else:  # aucun serveur normal commun
        await _refus_mp(interaction, _t(
            "Tu n'as aucun serveur en mode normal en commun avec le "
            "bot. Rejoins un serveur où le bot est présent, ou "
            "demande à ses gérants de passer en mode normal.",
            cle="core.mp.aucun_serveur"))
    return None


async def _slash(interaction, nom, params=(), serveur_cible=None):
    """Point d'entrée commun des slash commands.

    Sur un serveur : comportement historique. En MP : seules les
    commandes d'économie personnelle (mp_serveur.COMMANDES_MP) sont
    acceptées, rattachées au serveur normal choisi ou ciblé ; le
    serveur concerné est indiqué dans la réponse.
    """
    guild = interaction.guild
    auteur = interaction.user
    etiquette = None
    if guild is None:
        if nom not in mp_serveur.COMMANDES_MP:
            set_contexte_serveur(
                get_config(None),
                locale=getattr(interaction, "locale", None))
            await _refus_mp(interaction, _t(
                "Cette commande s'utilise sur le serveur, pas en "
                "message privé.",
                cle="core.mp.commande_serveur_uniquement"))
            return
        resolu = await _resoudre_mp(interaction, serveur_cible)
        if resolu is None:
            return
        guild, auteur, cfg = resolu
        communs = [g for g, _m, _c in mp_serveur.serveurs_communs(
            bot, interaction.user.id)]
        etiquette = mp_serveur.etiquette_serveur(guild, communs)
        set_contexte_serveur(
            cfg, guild.name, locale=getattr(interaction, "locale", None))
    else:
        _contexte_interaction(interaction)
    await interaction.response.defer()
    param = [nom] + [str(x) for x in params]
    param += ["none"] * (4 - len(param))

    async def logique(salon):
        message = SimpleNamespace(
            author=auteur, channel=salon,
            guild=guild, content="",
            locale=getattr(interaction, "locale", None))
        await executer_commande([nom], param, message)

    attribution = _attribution(interaction, nom)
    if etiquette:
        attribution += "\n-# 🏠 " + _t(
            "Serveur : **{serveur}**", cle="core.mp.serveur_concerne",
            serveur=etiquette)

    # Le message d'origine n'est plus supprimé : le premier envoi
    # de la logique devient la réponse à l'interaction, préfixé
    # de qui a lancé la commande (voir reponses.py). Sans envoi
    # ou en cas d'erreur, la réponse est quand même garantie.
    await executer_slash_public(
        interaction, interaction.channel,
        attribution, logique,
        texte_erreur=f"{emoji_error}  " + _t(
            "Une erreur est survenue, réessaie ou contacte le staff.",
            cle="core.erreur_generique"),
        texte_sans_reponse="✅ " + _t("Commande exécutée."),
        logger=logger,
        mentions_autorisees=discord.AllowedMentions(users=False))


@bot.tree.error
async def on_app_command_error(interaction, error):
    # Toujours répondre, même si le contexte ou la traduction
    # plantent à leur tour : repli en français simple.
    logger.info(f"Erreur slash command : {error}")
    originale = getattr(error, "original", None)
    if originale is not None:
        logger.info(f"Erreur d'origine : {originale!r}")
    try:
        _contexte_interaction(interaction)
        if isinstance(error, app_commands.CommandOnCooldown):
            message = f"{emoji_error}  " + _t(
                "Doucement ! Réessaie dans {secondes} s.",
                secondes=nombre(round(error.retry_after)))
        elif isinstance(error, (app_commands.MissingPermissions,
                                app_commands.CheckFailure)):
            message = f"{emoji_error}  " + _t(
                "Tu n'as pas la permission d'utiliser cette commande "
                "ici.")
        elif isinstance(error, app_commands.BotMissingPermissions):
            message = f"{emoji_error}  " + _t(
                "Il me manque des permissions dans ce salon pour "
                "répondre correctement.")
        else:
            message = f"{emoji_error}  " + _t(
                "Une erreur est survenue, réessaie ou contacte le "
                "staff.", cle="core.erreur_generique")
    except Exception:
        message = ("❌ Une erreur est survenue, réessaie ou "
                   "contacte le staff.")
    await repondre_erreur(interaction, message, logger=logger)


async def _autocomplete_serveur_mp(interaction, current):
    """Serveurs normaux communs uniquement, homonymes désambiguïsés."""
    try:
        normaux = mp_serveur.serveurs_normaux(bot, interaction.user.id)
        communs = [g for g, _m, _c in mp_serveur.serveurs_communs(
            bot, interaction.user.id)]
    except Exception:
        return []
    choix = []
    for guild, _membre, _cfg in normaux:
        etiquette = mp_serveur.etiquette_serveur(guild, communs)
        if current.lower() in etiquette.lower():
            choix.append(app_commands.Choice(
                name=etiquette[:100], value=str(guild.id)))
    return choix[:25]


async def _autocomplete_item(interaction, current):
    try:
        guild_id = interaction.guild_id
        if guild_id is None:
            cible = getattr(interaction.namespace, "serveur", None)
            if cible:
                guild, _m, _c, etat = mp_serveur.resoudre_cible_mp(
                    bot, interaction.user.id, cible)
                guild_id = guild.id if etat == "ok" else None
            else:
                guild, _m, _c, etat = mp_serveur.resoudre_serveur_mp(
                    bot, interaction.user.id)
                guild_id = guild.id if etat in ("ok", "auto") else None
        if guild_id is None:
            return []
        database.set_current_guild(guild_id)
        items = db_handler._load_json().get("items", [])
    except Exception:
        return []
    noms = [i.get("name") or i.get("short_name") or i.get("item_name")
            for i in items if isinstance(i, dict)]
    return [app_commands.Choice(name=n, value=n) for n in noms
            if n and current.lower() in n.lower()][:25]


async def _autocomplete_annonce(interaction, current):
    try:
        if interaction.guild is None:
            return []
        cfg = _contexte_interaction(interaction)
        annonces, erreur = await lister_annonces(cfg, bot, limite=100)
        if erreur:
            return []
    except Exception:
        return []
    choix = []
    for annonce in annonces:
        etiquette = annonce["titre"][:100]
        if current.lower() in etiquette.lower():
            choix.append(app_commands.Choice(
                name=etiquette, value=annonce["id"]))
    return choix[:25]


MONTANT = "Montant, ou « all » pour tout miser, déposer ou retirer"
MEMBRE = "Membre du serveur concerné"
ITEM = "Nom court de l'item (voir /boutique catalogue)"
MODULES_ACTIVITE = [app_commands.Choice(name=m, value=m)
                    for m in ("slut", "crime", "work", "rob", "adventure")]

groupe_banque = app_commands.Group(
    name="banque", description="🏦 Solde, dépôts, retraits et dons")
groupe_boutique = app_commands.Group(
    name="boutique", description="🛍️ Boutique, inventaire et items")
groupe_salaire = app_commands.Group(
    name="salaire", description="🧾 Salaires des rôles")
groupe_annonce = app_commands.Group(
    name="annonce", description="📣 Annonces du bot (gérants)")
groupe_admin = app_commands.Group(
    name="admin", description="🛡️ Administration de l'économie (gérants)",
    default_permissions=discord.Permissions(manage_guild=True))
groupe_config = app_commands.Group(
    name="config", description="⚙️ Configuration du bot sur ce serveur",
    default_permissions=discord.Permissions(administrator=True))
groupe_donnees = app_commands.Group(
    name="donnees", description="🔐 Tes données personnelles (export, suppression)")
groupe_serveur = app_commands.Group(
    name="serveur",
    description="🏠 Serveur utilisé pour tes commandes en message privé")
for _groupe in (groupe_banque, groupe_boutique, groupe_salaire,
                groupe_annonce, groupe_admin, groupe_config, groupe_donnees,
                groupe_serveur):
    bot.tree.add_command(_groupe)


class ChoixServeurMpView(discord.ui.View):
    """Menu déroulant des serveurs normaux communs (MP)."""

    def __init__(self, auteur_id, normaux, communs, choix_actuel):
        super().__init__(timeout=180)
        self.auteur_id = auteur_id
        options = []
        for guild, _membre, _cfg in normaux[:25]:
            options.append(discord.SelectOption(
                label=mp_serveur.etiquette_serveur(guild, communs)[:100],
                value=str(guild.id),
                default=str(guild.id) == str(choix_actuel)))
        select = discord.ui.Select(
            placeholder=_t(
                "Choisis le serveur à utiliser pour tes commandes "
                "en message privé :", cle="core.mp.choisir_serveur"),
            options=options, min_values=1, max_values=1)
        select.callback = self._choisi
        self.add_item(select)

    async def interaction_check(self, interaction):
        return interaction.user.id == self.auteur_id

    async def _choisi(self, interaction):
        guild_id = self.children[0].values[0]
        guild, _membre, _cfg, etat = mp_serveur.resoudre_cible_mp(
            bot, interaction.user.id, guild_id)
        if etat != "ok":
            await interaction.response.send_message(
                f"{emoji_error}  " + _t(
                    "Ce serveur n'est pas disponible en message privé : "
                    "vérifie que tu en es toujours membre et que le bot "
                    "y est présent, puis choisis-en un avec "
                    "`/serveur choisir`.",
                    cle="core.mp.serveur_invalide"),
                ephemeral=True)
            return
        mp_serveur.choisir_serveur(interaction.user.id, guild.id)
        communs = [g for g, _m, _c in mp_serveur.serveurs_communs(
            bot, interaction.user.id)]
        await interaction.response.edit_message(
            content="✅ " + _t(
                "Serveur choisi pour tes commandes en message privé : "
                "**{serveur}**.", cle="core.mp.serveur_choisi",
                serveur=mp_serveur.etiquette_serveur(guild, communs)),
            view=None)


@groupe_serveur.command(
    name="choisir",
    description="🏠 Choisir le serveur utilisé en message privé")
@app_commands.describe(
    serveur="Serveur à utiliser pour tes commandes en message privé")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_serveur_choisir(interaction: discord.Interaction,
                                serveur: str = None):
    """Choix mémorisé du serveur MP (serveurs normaux communs)."""
    set_contexte_serveur(get_config(None),
                         locale=getattr(interaction, "locale", None))
    if serveur:
        guild, _membre, _cfg, etat = mp_serveur.resoudre_cible_mp(
            bot, interaction.user.id, serveur)
        if etat == "rp":
            await _refus_mp(interaction, _t(
                "**{serveur}** est en mode RP : les commandes se font "
                "sur le serveur, pas en message privé.",
                cle="core.mp.serveur_rp", serveur=guild.name))
            return
        if etat != "ok":
            await _refus_mp(interaction, _t(
                "Ce serveur n'est pas disponible en message privé : "
                "vérifie que tu en es toujours membre et que le bot y "
                "est présent, puis choisis-en un avec "
                "`/serveur choisir`.",
                cle="core.mp.serveur_invalide"))
            return
        mp_serveur.choisir_serveur(interaction.user.id, guild.id)
        communs = [g for g, _m, _c in mp_serveur.serveurs_communs(
            bot, interaction.user.id)]
        await interaction.response.send_message(
            "✅ " + _t(
                "Serveur choisi pour tes commandes en message privé : "
                "**{serveur}**.", cle="core.mp.serveur_choisi",
                serveur=mp_serveur.etiquette_serveur(guild, communs)),
            ephemeral=True)
        return
    normaux = mp_serveur.serveurs_normaux(bot, interaction.user.id)
    if not normaux:
        await _refus_mp(interaction, _t(
            "Tu n'as aucun serveur en mode normal en commun avec le "
            "bot. Rejoins un serveur où le bot est présent, ou "
            "demande à ses gérants de passer en mode normal.",
            cle="core.mp.aucun_serveur"))
        return
    communs = [g for g, _m, _c in mp_serveur.serveurs_communs(
        bot, interaction.user.id)]
    choix = mp_serveur.serveur_choisi(interaction.user.id)
    lignes = []
    if choix:
        for guild, _membre, _cfg in normaux:
            if str(guild.id) == choix:
                lignes.append(_t(
                    "Serveur actuel en message privé : **{serveur}**.",
                    cle="core.mp.serveur_actuel",
                    serveur=mp_serveur.etiquette_serveur(guild, communs)))
    lignes.append(_t(
        "Choisis le serveur à utiliser pour tes commandes en "
        "message privé :", cle="core.mp.choisir_serveur"))
    await interaction.response.send_message(
        "\n".join(lignes),
        view=ChoixServeurMpView(interaction.user.id, normaux, communs,
                                choix),
        ephemeral=True)


# --- Accès direct : grand public très utilisé -----------------------------

@bot.tree.command(name="help", description="📖 Aide et liste des commandes, par catégorie")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_help(interaction: discord.Interaction, serveur: str = None):
    await _slash(interaction, "help", serveur_cible=serveur)


# --- Données personnelles (RGPD) -------------------------------------------
# Chacun n'agit que sur ses propres données, sur le serveur courant,
# en message éphémère (visible de lui seul). Voir rgpd.py.

class ConfirmationSuppressionDonnees(discord.ui.View):
    """Confirmation explicite avant suppression définitive des données."""

    def __init__(self, auteur_id, guild_id=None):
        super().__init__(timeout=120)
        self.auteur_id = auteur_id
        self.guild_id = guild_id
        self.message = None
        self.langue = langue_contexte()
        self.confirmer.label = _t("Supprimer définitivement")
        self.annuler.label = _t("Annuler")

    async def interaction_check(self, interaction):
        return interaction.user.id == self.auteur_id

    def _desactiver(self):
        for enfant in self.children:
            enfant.disabled = True

    async def on_timeout(self):
        self._desactiver()
        if self.message is not None:
            try:
                await self.message.edit(
                    content=texte_localise(
                        "⏱️ Confirmation expirée : rien n'a été supprimé. "
                        "Relance `/donnees supprimer` si tu le souhaites.",
                        langue=self.langue),
                    embed=None, view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Supprimer définitivement",
                       style=discord.ButtonStyle.danger, emoji="🗑️")
    async def confirmer(self, interaction, bouton):
        _contexte_interaction(interaction)
        self._desactiver()
        await interaction.response.edit_message(view=self)
        try:
            # Même verrou que les commandes : pas de résurrection par
            # une écriture concurrente pendant la suppression.
            database.set_current_guild(
                self.guild_id or interaction.guild_id)
            async with db_handler.verrou_base():
                resume = await asyncio.to_thread(
                    rgpd.supprimer_donnees,
                    self.guild_id or interaction.guild_id,
                    interaction.user.id)
        except Exception as erreur:
            logger.info(f"RGPD : suppression impossible : {erreur}")
            await interaction.edit_original_response(
                content=f"{emoji_error}  " + _t(
                    "La suppression a échoué, rien n'a été effacé. "
                    "Réessaie ou contacte le staff."),
                embed=None, view=self)
            return
        details = []
        details.append(_t("ton compte économie sur ce serveur")
                       if resume["economie_supprimee"]
                       else _t("aucun compte économie sur ce serveur"))
        details.append(_t("ton solde vendeur")
                       if resume["solde_vendeur_supprime"]
                       else _t("aucun solde vendeur"))
        await interaction.edit_original_response(
            content=_t("✅ Suppression terminée : {details}.",
                       details=", ".join(details)) + "\n" + _t(
                    "Tes posts Discord, eux, restent en place : ce sont des "
                    "messages Discord, le bot ne les stocke pas. Tu peux "
                    "recréer un compte en rejouant (par exemple `/work`)."),
            embed=None, view=self)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def annuler(self, interaction, bouton):
        _contexte_interaction(interaction)
        self._desactiver()
        await interaction.response.edit_message(
            content=_t("Annulé : rien n'a été supprimé."),
            embed=None, view=self)


@groupe_donnees.command(
    name="exporter",
    description="🔐 Exporter tes données personnelles de ce serveur (JSON)")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_donnees_exporter(interaction: discord.Interaction,
                                 serveur: str = None):
    guild_id = interaction.guild_id
    nom_serveur = interaction.guild.name if interaction.guild else None
    if interaction.guild is None:
        resolu = await _resoudre_mp(interaction, serveur)
        if resolu is None:
            return
        guild, _membre, cfg = resolu
        guild_id, nom_serveur = guild.id, guild.name
        set_contexte_serveur(
            cfg, nom_serveur, locale=getattr(interaction, "locale", None))
    else:
        _contexte_interaction(interaction)
    await interaction.response.defer(ephemeral=True)
    try:
        donnees = await asyncio.to_thread(
            rgpd.exporter_donnees, guild_id, interaction.user.id)
    except Exception as erreur:
        logger.info(f"RGPD : export impossible : {erreur}")
        await interaction.followup.send(
            f"{emoji_error}  " + _t(
                "L'export a échoué, réessaie ou contacte le staff."),
            ephemeral=True)
        return
    fichier = discord.File(
        io.BytesIO(json.dumps(donnees, ensure_ascii=False, indent=2)
                   .encode("utf-8")),
        filename=f"mes-donnees-boukibot-{guild_id}.json")
    await interaction.followup.send(
        _t("🔐 Voici tes données personnelles pour **ce serveur** "
           "(compte économie : solde, inventaire, délais des activités) "
           "et ton éventuel solde vendeur.") + "\n" + _t(
           "Tes posts ne sont pas dans le fichier : ce sont des "
           "messages Discord, le bot ne les stocke pas."),
        file=fichier, ephemeral=True)


@groupe_donnees.command(
    name="supprimer",
    description="🗑️ Supprimer définitivement tes données personnelles de ce serveur")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_donnees_supprimer(interaction: discord.Interaction,
                                  serveur: str = None):
    guild_id = interaction.guild_id
    if interaction.guild is None:
        resolu = await _resoudre_mp(interaction, serveur)
        if resolu is None:
            return
        guild, _membre, cfg = resolu
        guild_id = guild.id
        set_contexte_serveur(
            cfg, guild.name, locale=getattr(interaction, "locale", None))
    else:
        _contexte_interaction(interaction)
    embed = creer_embed(
        "erreur", titre="🗑️ Supprimer tes données personnelles ?",
        description=(
            "Sur **ce serveur**, seront définitivement supprimés : ton "
            "solde (cash et banque), ton inventaire et les délais de tes "
            "activités (travail, crime, vol…). Ton éventuel solde vendeur "
            "sera aussi supprimé.\n\n"
            "**Irréversible** : rien ne pourra être restauré.\n"
            "Tes posts Discord ne seront **pas** supprimés automatiquement : "
            "ce sont des messages Discord, le bot ne les stocke pas.\n"
            "Tu pourras recréer un compte de zéro en rejouant, par exemple "
            "avec `/work`."))
    vue = ConfirmationSuppressionDonnees(interaction.user.id, guild_id)
    await interaction.response.send_message(
        embed=embed, view=vue, ephemeral=True)
    vue.message = await interaction.original_response()


@bot.tree.command(name="work", description="🛠️ Travailler et gagner de l'argent")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_work(interaction: discord.Interaction, serveur: str = None):
    await _slash(interaction, "work", serveur_cible=serveur)


@bot.tree.command(name="adventure", description="🧭 Partir à l'aventure, gain ou mésaventure")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_adventure(interaction: discord.Interaction, serveur: str = None):
    await _slash(interaction, "adventure", serveur_cible=serveur)


@bot.tree.command(name="crime", description="🕶️ Commettre un crime (rôle mafieux)")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_crime(interaction: discord.Interaction, serveur: str = None):
    await _slash(interaction, "crime", serveur_cible=serveur)


@bot.tree.command(name="rob", description="🕶️ Voler un membre (rôle mafieux)")
@app_commands.describe(membre=MEMBRE)
async def slash_rob(interaction: discord.Interaction, membre: discord.Member):
    await _slash(interaction, "rob", [f"<@{membre.id}>"])


@bot.tree.command(name="slut", description="🕶️ Travail de nuit (rôle mafieux)")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_slut(interaction: discord.Interaction, serveur: str = None):
    await _slash(interaction, "slut", serveur_cible=serveur)


@bot.tree.command(name="blackjack", description="🎲 Blackjack contre le croupier")
@app_commands.describe(montant=MONTANT)
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_blackjack(interaction: discord.Interaction, montant: str, serveur: str = None):
    await _slash(interaction, "blackjack", [montant], serveur_cible=serveur)


@bot.tree.command(name="roulette", description="🎲 Roulette : mise sur une case ou une couleur")
@app_commands.describe(montant=MONTANT, case="odd, even, noir, rouge ou un numéro de 0 à 36")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_roulette(interaction: discord.Interaction, montant: str, case: str, serveur: str = None):
    await _slash(interaction, "roulette", [montant, case], serveur_cible=serveur)


@bot.tree.command(name="leaderboard", description="🏆 Classement des fortunes du serveur")
@app_commands.describe(page="Numéro de page", mode="Classement par cash, banque ou total")
@app_commands.choices(mode=[app_commands.Choice(name="cash", value="-cash"),
                            app_commands.Choice(name="bank", value="-bank"),
                            app_commands.Choice(name="total", value="-total")])
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_leaderboard(interaction: discord.Interaction, page: app_commands.Range[int, 1, 100000] = None,
                            mode: app_commands.Choice[str] = None,
                            serveur: str = None):
    params = []
    if page is not None:
        params.append(page)
    if mode is not None:
        params.append(mode.value)
    await _slash(interaction, "leaderboard", params,
                 serveur_cible=serveur)


# --- /banque ---------------------------------------------------------------

@groupe_banque.command(name="solde", description="💰 Ton solde, ou celui d'un membre")
@app_commands.describe(membre="Membre à consulter (vide = toi)")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_balance(interaction: discord.Interaction,
                        membre: discord.User = None, serveur: str = None):
    # Solde d'un autre membre : serveur uniquement (visible sur place).
    if interaction.guild is None and membre is not None and \
            membre.id != interaction.user.id:
        await _slash(interaction, "user-balance", serveur_cible=serveur)
        return
    await _slash(interaction, "balance",
                 [f"<@{membre.id}>"] if membre else [],
                 serveur_cible=serveur)


@groupe_banque.command(name="deposer", description="🏦 Déposer ton cash à la banque")
@app_commands.describe(montant=MONTANT)
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_deposit(interaction: discord.Interaction, montant: str,
                        serveur: str = None):
    await _slash(interaction, "deposit", [montant], serveur_cible=serveur)


@groupe_banque.command(name="retirer", description="🏦 Retirer de l'argent de ta banque")
@app_commands.describe(montant=MONTANT)
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_withdraw(interaction: discord.Interaction, montant: str,
                         serveur: str = None):
    await _slash(interaction, "withdraw", [montant], serveur_cible=serveur)


@groupe_banque.command(name="donner", description="💸 Donner de l'argent à un membre")
@app_commands.describe(membre=MEMBRE, montant=MONTANT)
async def slash_give(interaction: discord.Interaction, membre: discord.Member, montant: str):
    await _slash(interaction, "give", [f"<@{membre.id}>", montant])


@groupe_banque.command(name="stats", description="📊 Statistiques économiques du serveur")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_stats(interaction: discord.Interaction,
                      serveur: str = None):
    await _slash(interaction, "stats", serveur_cible=serveur)


# --- /boutique -------------------------------------------------------------

@groupe_boutique.command(name="catalogue", description="🛍️ La boutique du serveur")
@app_commands.describe(item="Item à consulter en détail (optionnel)")
@app_commands.autocomplete(item=_autocomplete_item)
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_catalog(interaction: discord.Interaction, item: str = None,
                        serveur: str = None):
    await _slash(interaction, "catalog", [item] if item else [],
                 serveur_cible=serveur)


@groupe_boutique.command(name="acheter", description="🛍️ Acheter un item")
@app_commands.describe(item=ITEM, quantite="Quantité à acheter")
@app_commands.autocomplete(item=_autocomplete_item)
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_buy_item(interaction: discord.Interaction, item: str,
                         quantite: app_commands.Range[int, 1, 1000000] = 1, serveur: str = None):
    await _slash(interaction, "buy-item", [item, quantite],
                 serveur_cible=serveur)


@groupe_boutique.command(name="utiliser", description="🎒 Utiliser un item de ton inventaire")
@app_commands.describe(item=ITEM, quantite="Quantité à utiliser")
@app_commands.autocomplete(item=_autocomplete_item)
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_use(interaction: discord.Interaction, item: str,
                    quantite: app_commands.Range[int, 1, 1000000] = 1, serveur: str = None):
    await _slash(interaction, "use", [item, quantite],
                 serveur_cible=serveur)


@groupe_boutique.command(name="inventaire", description="🎒 Ton inventaire, ou celui d'un membre")
@app_commands.describe(membre="Membre à consulter (vide = toi)", page="Numéro de page")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_inventory(interaction: discord.Interaction,
                          membre: discord.User = None, page: app_commands.Range[int, 1, 100000] = None,
                          serveur: str = None):
    if membre is not None and membre.id != interaction.user.id:
        params = [f"<@{membre.id}>"]
        if page is not None:
            params.append(page)
        await _slash(interaction, "user-inventory", params,
                     serveur_cible=serveur)
    else:
        await _slash(interaction, "inventory",
                     [page] if page is not None else [],
                     serveur_cible=serveur)


@groupe_boutique.command(name="donner", description="🎁 Donner un de tes items à un membre")
@app_commands.describe(membre=MEMBRE, item=ITEM, quantite="Quantité à donner")
@app_commands.autocomplete(item=_autocomplete_item)
async def slash_give_item(interaction: discord.Interaction, membre: discord.Member,
                          item: str, quantite: app_commands.Range[int, 1, 1000000] = 1):
    await _slash(interaction, "give-item", [f"<@{membre.id}>", item, quantite])


# --- /salaire --------------------------------------------------------------

@groupe_salaire.command(name="recolter", description="🧾 Récolter le salaire de tes rôles")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_collect(interaction: discord.Interaction,
                        serveur: str = None):
    await _slash(interaction, "collect", serveur_cible=serveur)


@groupe_salaire.command(name="roles", description="🧾 Les rôles à salaire du serveur")
@app_commands.describe(
    serveur="Serveur ciblé en message privé (vide = serveur choisi "
            "avec /serveur choisir)")
@app_commands.autocomplete(serveur=_autocomplete_serveur_mp)
async def slash_list_roles(interaction: discord.Interaction,
                           serveur: str = None):
    await _slash(interaction, "list-roles", serveur_cible=serveur)


# --- /annonce (gérants) ----------------------------------------------------

async def _cfg_gerant_ou_refus(interaction):
    """Config du serveur si l'auteur peut gérer, sinon refus éphémère.

    Même périmètre que l'ancien dashboard : administrateur,
    « Gérer le serveur » ou rôle gérant configuré (voir
    apercu.peut_gerer). Retourne None après le refus.
    """
    cfg = _contexte_interaction(interaction)
    if interaction.guild is None or not apercu_demo.peut_gerer(
            interaction.user, cfg):
        await interaction.response.send_message(
            embed=embed_erreur(_t(
                "Cette commande est réservée aux administrateurs "
                "et gérants du serveur.",
                cle="core.apercu.admin_requis")),
            ephemeral=True)
        return None
    return cfg


@groupe_annonce.command(name="depart", description="📣 Annoncer le départ temporaire du bot (gérants)")
async def slash_start(interaction: discord.Interaction):
    await _slash(interaction, "start")


@groupe_annonce.command(name="retour", description="📣 Annoncer le retour du bot (gérants)")
async def slash_stop(interaction: discord.Interaction):
    await _slash(interaction, "stop")


@groupe_annonce.command(name="maintenance", description="📣 Annoncer une maintenance (gérants)")
async def slash_maintenance(interaction: discord.Interaction):
    await _slash(interaction, "maintenance")


@groupe_annonce.command(name="arret", description="📣 Publier l'annonce d'arrêt temporaire (gérants)")
async def slash_post(interaction: discord.Interaction):
    await _slash(interaction, "post")


@groupe_annonce.command(
    name="libre",
    description="📣 Publier une annonce libre, titre et message au choix (gérants)")
@app_commands.describe(titre="Titre de l'annonce",
                       message="Message de l'annonce")
async def slash_annonce_libre(
        interaction: discord.Interaction,
        titre: app_commands.Range[str, 1, 256],
        message: app_commands.Range[str, 1, 4000]):
    """Annonce titre + message personnalisés, sans site.

    Publiée dans le salon d'annonces configuré, avec le ping du
    rôle configuré s'il y en a un ; confirmation éphémère.
    """
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    publie, resultat = await publier_annonce_libre(
        cfg, bot, logger, titre, message)
    if not publie:
        textes = {
            "titre": _t("Le titre doit faire entre 1 et 256 caractères.",
                        cle="core.annonce_titre_invalide"),
            "message": _t(
                "Le message doit faire entre 1 et 4 000 caractères.",
                cle="core.annonce_message_invalide"),
            "salon_absent": _t(
                "Aucun salon d'annonces n'est réglé : choisis-le "
                "avec `/config serveur`, puis réessaie.",
                cle="core.annonce_salon_absent"),
            "envoi_refuse": _t(
                "Discord a refusé l'envoi : vérifie que je peux "
                "écrire dans le salon d'annonces.",
                cle="core.annonce_envoi_refuse"),
        }
        await interaction.response.send_message(
            embed=embed_erreur(textes.get(resultat, textes["envoi_refuse"])),
            ephemeral=True)
        return
    await interaction.response.send_message(
        "✅ " + _t("Annonce publiée dans {salon}.",
                   cle="core.annonce_libre_ok",
                   salon=f"<#{resultat}>"),
        ephemeral=True)


def _texte_erreur_annonce(code):
    textes = {
        "titre": _t("Le titre doit faire entre 1 et 256 caractères.",
                    cle="core.annonce_titre_invalide"),
        "message": _t("Le message doit faire entre 1 et 4 000 caractères.",
                      cle="core.annonce_message_invalide"),
        "salon_absent": _t(
            "Aucun salon d'annonces n'est réglé : choisis-le avec "
            "`/config serveur`, puis réessaie.",
            cle="core.annonce_salon_absent"),
        "introuvable": _t("Cette annonce n'existe plus dans le salon "
                          "d'annonces.", cle="core.annonce_introuvable"),
        "lecture_refusee": _t(
            "Discord a refusé la lecture des annonces : vérifie que "
            "je peux lire le salon d'annonces.",
            cle="core.annonce_lecture_refusee"),
        "envoi_refuse": _t(
            "Discord a refusé cette action : vérifie mes droits dans "
            "le salon d'annonces.", cle="core.annonce_envoi_refuse"),
    }
    return textes.get(code, textes["envoi_refuse"])


async def _refus_annonce(interaction, code):
    await interaction.response.send_message(
        embed=embed_erreur(_texte_erreur_annonce(code)), ephemeral=True)


@groupe_annonce.command(
    name="liste",
    description="📣 Lister les annonces en cours (gérants)")
async def slash_annonce_liste(interaction: discord.Interaction):
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    annonces, erreur = await lister_annonces(cfg, bot)
    if erreur:
        await _refus_annonce(interaction, erreur)
        return
    if not annonces:
        texte = _t("Aucune annonce en cours.",
                   cle="core.annonce_liste_vide")
    else:
        texte = "\n".join(
            f"• **{a['titre'][:120]}** — `{a['id']}`"
            for a in annonces[:25])
    await interaction.response.send_message(
        embed=creer_embed(
            "annonce",
            titre=_t("Annonces en cours", cle="core.annonce_liste_titre"),
            description=texte),
        ephemeral=True)


@groupe_annonce.command(
    name="modifier",
    description="📣 Modifier une annonce en cours (gérants)")
@app_commands.describe(annonce="Annonce à modifier",
                       titre="Nouveau titre",
                       message="Nouveau message")
@app_commands.autocomplete(annonce=_autocomplete_annonce)
async def slash_annonce_modifier(
        interaction: discord.Interaction, annonce: str,
        titre: app_commands.Range[str, 1, 256],
        message: app_commands.Range[str, 1, 4000]):
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    ok, resultat = await modifier_annonce(
        cfg, bot, logger, annonce, titre, message)
    if not ok:
        await _refus_annonce(interaction, resultat)
        return
    await interaction.response.send_message(
        "✅ " + _t("Annonce modifiée.", cle="core.annonce_modifiee_ok"),
        ephemeral=True)


@groupe_annonce.command(
    name="supprimer",
    description="📣 Supprimer une annonce en cours (gérants)")
@app_commands.describe(annonce="Annonce à supprimer")
@app_commands.autocomplete(annonce=_autocomplete_annonce)
async def slash_annonce_supprimer(
        interaction: discord.Interaction, annonce: str):
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    ok, resultat = await supprimer_annonce(cfg, bot, logger, annonce)
    if not ok:
        await _refus_annonce(interaction, resultat)
        return
    await interaction.response.send_message(
        "✅ " + _t("Annonce supprimée.",
                   cle="core.annonce_supprimee_ok"),
        ephemeral=True)


@groupe_annonce.command(
    name="dupliquer",
    description="📣 Dupliquer une annonce en cours (gérants)")
@app_commands.describe(annonce="Annonce à dupliquer")
@app_commands.autocomplete(annonce=_autocomplete_annonce)
async def slash_annonce_dupliquer(
        interaction: discord.Interaction, annonce: str):
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    ok, resultat = await dupliquer_annonce(cfg, bot, logger, annonce)
    if not ok:
        await _refus_annonce(interaction, resultat)
        return
    await interaction.response.send_message(
        "✅ " + _t("Annonce dupliquée.",
                   cle="core.annonce_dupliquee_ok"),
        ephemeral=True)


@groupe_annonce.command(
    name="copier",
    description="📣 Copier le texte d'une annonce (gérants)")
@app_commands.describe(annonce="Annonce à copier")
@app_commands.autocomplete(annonce=_autocomplete_annonce)
async def slash_annonce_copier(
        interaction: discord.Interaction, annonce: str):
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    annonces, erreur = await lister_annonces(cfg, bot)
    if erreur:
        await _refus_annonce(interaction, erreur)
        return
    choisie = next((a for a in annonces if a["id"] == str(annonce)),
                   None)
    if choisie is None:
        await _refus_annonce(interaction, "introuvable")
        return
    texte = choisie["titre"] + "\n\n" + choisie["message"]
    await interaction.response.send_message(
        "```\n" + texte.replace("```", "``​`")[:1900] + "\n```",
        ephemeral=True)


# --- /admin (gérants) ------------------------------------------------------

@groupe_admin.command(name="argent-ajouter", description="🛡️ Ajouter de l'argent à un membre (gérants)")
@app_commands.describe(membre=MEMBRE, montant="Montant à ajouter")
async def slash_add_money(interaction: discord.Interaction, membre: discord.Member, montant: int):
    await _slash(interaction, "add-money", [f"<@{membre.id}>", montant])


@groupe_admin.command(name="argent-retirer", description="🛡️ Retirer de l'argent à un membre (gérants)")
@app_commands.describe(membre=MEMBRE, montant="Montant à retirer", source="Retirer du cash ou de la banque")
@app_commands.choices(source=[app_commands.Choice(name="cash", value="cash"),
                              app_commands.Choice(name="bank", value="bank")])
async def slash_remove_money(interaction: discord.Interaction, membre: discord.Member,
                             montant: int, source: app_commands.Choice[str] = None):
    params = [f"<@{membre.id}>", montant]
    if source is not None:
        params.append(source.value)
    await _slash(interaction, "remove-money", params)


@groupe_admin.command(name="argent-role", description="🛡️ Retirer de l'argent à tous les membres d'un rôle (gérants)")
@app_commands.describe(role="Rôle concerné", montant="Montant à retirer à chacun")
async def slash_remove_money_role(interaction: discord.Interaction, role: discord.Role, montant: int):
    await _slash(interaction, "remove-money-role", [f"<@&{role.id}>", montant])


@groupe_admin.command(
    name="solde-ajuster",
    description="🛡️ Ajuster le cash et la banque d'un membre (gérants)")
@app_commands.describe(
    membre=MEMBRE,
    cash="Ajustement du cash : positif pour ajouter, négatif pour retirer",
    banque="Ajustement de la banque : positif pour ajouter, négatif pour retirer")
async def slash_solde_ajuster(
        interaction: discord.Interaction, membre: discord.Member,
        cash: app_commands.Range[int, -1000000000000, 1000000000000] = 0,
        banque: app_commands.Range[int, -1000000000000, 1000000000000] = 0):
    """Delta cash + banque en une fois, sans site.

    Même comportement que la modale solde de l'ancien dashboard :
    compte créé s'il n'existe pas encore, solde jamais sous zéro.
    Réponse éphémère, pseudo Discord global du membre.
    """
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    database.set_current_guild(interaction.guild.id)
    database.set_current_currency(cfg)
    async with db_handler.verrou_base():
        resultat = await asyncio.to_thread(
            db_handler.ajuster_solde, membre.id, cash, banque)
    lignes = []
    if resultat["created"]:
        lignes.append(_t("Compte créé pour **{membre}**.",
                         cle="core.solde_compte_cree",
                         membre=pseudo_discord(membre)))
    lignes.append(_t(
        "Solde de **{membre}** : cash {cash}, banque {banque}, "
        "total {total}.", cle="core.solde_ajuste",
        membre=pseudo_discord(membre),
        cash=montant(resultat["cash"]), banque=montant(resultat["bank"]),
        total=montant(resultat["total"])))
    if resultat["clamped"]:
        lignes.append(_t(
            "Un solde ne peut pas passer sous zéro : il a été "
            "ramené à zéro.", cle="core.solde_plafonne"))
    await interaction.response.send_message(
        "✅ " + "\n".join(lignes), ephemeral=True)


@groupe_admin.command(name="module-voir", description="🛡️ Afficher les réglages d'un module d'activité")
@app_commands.describe(module="Module à consulter")
@app_commands.choices(module=MODULES_ACTIVITE)
async def slash_module(interaction: discord.Interaction, module: app_commands.Choice[str]):
    await _slash(interaction, "module", [module.value])


@groupe_admin.command(name="module-regler", description="🛡️ Modifier la variable d'un module d'activité (gérants)")
@app_commands.describe(module="Module concerné", variable="Nom de la variable", valeur="Nouvelle valeur")
@app_commands.choices(module=MODULES_ACTIVITE)
async def slash_change(interaction: discord.Interaction, module: app_commands.Choice[str],
                       variable: str, valeur: str):
    await _slash(interaction, "change", [module.value, variable, valeur])


@groupe_admin.command(name="monnaie", description="🛡️ Nom, emoji et pluriel de la monnaie du serveur (gérants)")
@app_commands.describe(
    nom="Nom de la monnaie (ex. Pièce, Crédit…)",
    emoji="Emoji unicode (🪙) ou personnalisé (<:Piece:id>)",
    pluriel="Pluriel si différent du nom + s (ex. Pièces d'or)")
async def slash_change_currency(interaction: discord.Interaction,
                                nom: str = None, emoji: str = None,
                                pluriel: str = None):
    await _slash(interaction, "change-currency",
                 [emoji or "none", nom or "none", pluriel or "none"])


@groupe_admin.command(name="salaires-reset", description="🛡️ Activer ou non la réinitialisation des salaires (gérants)")
@app_commands.describe(actif="true pour activer, false pour désactiver")
async def slash_set_income_reset(interaction: discord.Interaction, actif: bool):
    await _slash(interaction, "set-income-reset", ["true" if actif else "false"])


@groupe_admin.command(name="salaires-distribuer", description="🛡️ Mettre à jour les salaires de tout le serveur (gérants)")
async def slash_update_income(interaction: discord.Interaction):
    await _slash(interaction, "update-income")


@groupe_admin.command(name="salaire-role-ajouter", description="🛡️ Ajouter un rôle à salaire (gérants)")
@app_commands.describe(role="Rôle concerné", salaire="Montant du salaire")
async def slash_add_income_role(interaction: discord.Interaction, role: discord.Role, salaire: int):
    await _slash(interaction, "add-income-role", [f"<@&{role.id}>", salaire])


@groupe_admin.command(name="salaire-role-retirer", description="🛡️ Retirer un rôle à salaire (gérants)")
@app_commands.describe(role="Rôle concerné")
async def slash_remove_income_role(interaction: discord.Interaction, role: discord.Role):
    await _slash(interaction, "remove-income-role", [f"<@&{role.id}>"])


@groupe_admin.command(name="item-creer", description="🛡️ Créer un item, assistant guidé dans le salon (gérants)")
async def slash_create_item(interaction: discord.Interaction):
    await _slash(interaction, "create-item")


@groupe_admin.command(name="item-supprimer", description="🛡️ Supprimer un item (gérants)")
@app_commands.describe(item=ITEM)
@app_commands.autocomplete(item=_autocomplete_item)
async def slash_delete_item(interaction: discord.Interaction, item: str):
    await _slash(interaction, "delete-item", [item])


def _roles_item_saisis(texte, guild):
    """IDs des rôles saisis pour un item, ou None si invalide.

    Mentions de rôles ou IDs séparés par des espaces ; « aucun »
    (ou « none ») vide la liste. Chaque rôle doit exister sur le
    serveur, comme dans l'ancien formulaire du dashboard.
    """
    import re
    texte = (texte or "").strip()
    if texte.lower() in ("aucun", "none"):
        return ["none"]
    ids = re.findall(r"<@&(\d{5,20})>|(?<!\d)(\d{5,20})(?!\d)", texte)
    ids = [mention or brut for mention, brut in ids]
    if not ids or len(ids) > 25:
        return None
    roles_serveur = {str(role.id) for role in guild.roles}
    if any(identifiant not in roles_serveur for identifiant in ids):
        return None
    return ids


@groupe_admin.command(
    name="item-modifier",
    description="🛡️ Modifier un item existant (gérants)")
@app_commands.describe(
    item=ITEM,
    nom_affichage="Nouveau nom affiché de l'item",
    prix="Nouveau prix de l'item",
    description="Nouvelle description de l'item",
    duree_jours="Nouvelle durée de vente, en jours",
    stock="Nouveau stock (-1 = illimité)",
    max_par_membre="Quantité maximum par membre (-1 = illimité)",
    solde_max="Solde maximum pour acheter (-1 = aucun)",
    message_achat="Message affiché après l'achat",
    image_url="Image de l'item (lien https, ou « aucune »)",
    vendeur="Membre vendeur de l'item",
    retirer_vendeur="Retirer le vendeur de l'item",
    roles_requis="Rôles requis : mentions séparées par un espace, ou « aucun »",
    roles_donnes="Rôles donnés à l'achat : mentions séparées par un espace, ou « aucun »",
    roles_retires="Rôles retirés à l'achat : mentions séparées par un espace, ou « aucun »",
    roles_exclus="Rôles exclus : mentions séparées par un espace, ou « aucun »")
@app_commands.autocomplete(item=_autocomplete_item)
async def slash_item_modifier(
        interaction: discord.Interaction, item: str,
        nom_affichage: app_commands.Range[str, 1, 200] = None,
        prix: app_commands.Range[int, 0, 1000000000000] = None,
        description: app_commands.Range[str, 0, 1000] = None,
        duree_jours: app_commands.Range[int, 0, 99999] = None,
        stock: app_commands.Range[int, -1, 1000000000] = None,
        max_par_membre: app_commands.Range[int, -1, 1000000000] = None,
        solde_max: app_commands.Range[int, -1, 1000000000000] = None,
        message_achat: app_commands.Range[str, 0, 500] = None,
        image_url: str = None,
        vendeur: discord.Member = None,
        retirer_vendeur: bool = False,
        roles_requis: str = None,
        roles_donnes: str = None,
        roles_retires: str = None,
        roles_exclus: str = None):
    """Édite un item existant, sans site : seuls les champs
    précisés changent, les inventaires des membres ne bougent pas.
    """
    cfg = await _cfg_gerant_ou_refus(interaction)
    if cfg is None:
        return
    updates = {}
    if nom_affichage is not None:
        updates["display_name"] = nom_affichage
    if prix is not None:
        updates["price"] = prix
    if description is not None:
        updates["description"] = description
    if duree_jours is not None:
        updates["duration"] = duree_jours
    if stock is not None:
        updates["amount_in_stock"] = "unlimited" if stock < 0 else stock
    if max_par_membre is not None:
        updates["max_amount"] = ("unlimited" if max_par_membre < 0
                                 else max_par_membre)
    if solde_max is not None:
        updates["maximum_balance"] = "none" if solde_max < 0 else solde_max
    if message_achat is not None:
        updates["reply_message"] = message_achat
    if image_url is not None:
        updates["item_img_url"] = ("EMPTY" if image_url.strip().lower()
                                   in ("aucune", "none")
                                   else image_url.strip())
    if retirer_vendeur:
        updates["vendeur"] = "none"
    elif vendeur is not None:
        updates["vendeur"] = vendeur.mention
    for champ, texte in (("required_roles", roles_requis),
                         ("given_roles", roles_donnes),
                         ("removed_roles", roles_retires),
                         ("excluded_roles", roles_exclus)):
        if texte is None:
            continue
        roles = _roles_item_saisis(texte, interaction.guild)
        if roles is None:
            await interaction.response.send_message(
                embed=embed_erreur(_t(
                    "Un des rôles choisis n'existe pas sur ce "
                    "serveur, vérifie-le puis réessaie.",
                    cle="core.item_roles_invalides")),
                ephemeral=True)
            return
        updates[champ] = roles
    if not updates:
        await interaction.response.send_message(
            embed=embed_erreur(_t(
                "Précise au moins un élément à modifier.",
                cle="core.item_aucun_changement")),
            ephemeral=True)
        return
    database.set_current_guild(interaction.guild.id)
    database.set_current_currency(cfg)
    async with db_handler.verrou_base():
        statut, resultat = await asyncio.to_thread(
            db_handler.modifier_item, item, updates)
    if statut == "error":
        textes = {
            "item_introuvable": _t(
                "Cet item n'existe plus dans la boutique. Vérifie "
                "son nom court avec `/boutique catalogue`.",
                cle="core.item_introuvable"),
            "aucun_changement": _t(
                "Précise au moins un élément à modifier.",
                cle="core.item_aucun_changement"),
        }
        await interaction.response.send_message(
            embed=embed_erreur(textes.get(resultat, _t(
                "Une des valeurs n'est pas acceptée, vérifie-la "
                "puis réessaie.", cle="core.item_valeur_invalide"))),
            ephemeral=True)
        return
    await interaction.response.send_message(
        "✅ " + _t("Item **{item}** mis à jour.",
                   cle="core.item_modifie",
                   item=resultat.get("display_name") or item),
        ephemeral=True)


@groupe_admin.command(name="item-attribuer", description="🛡️ Attribuer un item à un membre, sans l'acheter (gérants)")
@app_commands.describe(membre=MEMBRE, item=ITEM, quantite="Quantité à attribuer")
@app_commands.autocomplete(item=_autocomplete_item)
async def slash_spawn_item(interaction: discord.Interaction, membre: discord.Member,
                           item: str, quantite: app_commands.Range[int, 1, 1000000] = 1):
    await _slash(interaction, "spawn-item", [f"<@{membre.id}>", item, quantite])


@groupe_admin.command(name="item-retirer", description="🛡️ Retirer un item à un membre (gérants)")
@app_commands.describe(membre=MEMBRE, item=ITEM, quantite="Quantité à retirer")
@app_commands.autocomplete(item=_autocomplete_item)
async def slash_remove_user_item(interaction: discord.Interaction, membre: discord.Member,
                                 item: str, quantite: app_commands.Range[int, 1, 1000000]):
    await _slash(interaction, "remove-user-item", [f"<@{membre.id}>", item, quantite])


@groupe_admin.command(name="classement", description="🛡️ Mettre à jour le classement (gérants)")
async def slash_clean_leaderboard(interaction: discord.Interaction):
    await _slash(interaction, "clean-leaderboard")


@groupe_admin.command(
    name="apercu",
    description="🛡️ Aperçu de démonstration générique, sans données réelles (gérants)")
@app_commands.describe(type="Aperçu à générer : solde, leaderboard, boutique ou blackjack")
@app_commands.choices(type=[
    app_commands.Choice(name="solde", value="solde"),
    app_commands.Choice(name="leaderboard", value="leaderboard"),
    app_commands.Choice(name="boutique", value="boutique"),
    app_commands.Choice(name="blackjack", value="blackjack"),
])
async def slash_apercu(interaction: discord.Interaction,
                       type: app_commands.Choice[str]):
    """Aperçu fictif public, pour screens : aucun effet, aucune donnée."""
    cfg = get_config(interaction.guild.id) if interaction.guild else {}
    set_contexte_serveur(
        cfg,
        interaction.guild.name if interaction.guild else None,
        locale=str(getattr(interaction, "locale", "") or "") or None)
    if interaction.guild is None or not apercu_demo.peut_gerer(
            interaction.user, cfg):
        await interaction.response.send_message(
            embed=embed_erreur(texte_localise(
                "Cette commande est réservée aux administrateurs "
                "et gérants du serveur.",
                cle="core.apercu.admin_requis")),
            ephemeral=True)
        return
    embed = apercu_demo.embed_apercu(
        type.value, cfg,
        locale=str(getattr(interaction, "locale", "") or "") or None)
    await interaction.response.send_message(embed=embed)


# --- Nouveau serveur --------------------------------------------------------

@bot.event
async def on_guild_join(guild):
    """Nouveau serveur : mode générique par défaut, base isolée créée à
    la première commande, message d'accueil dans le salon système."""
    logger.info(f"Ajouté au serveur {guild.name} ({guild.id})")
    try:
        # Retour du bot : la marque de départ (et la purge programmée)
        # de ce serveur est retirée.
        await asyncio.to_thread(
            rgpd.purger_serveurs_partis,
            [g.id for g in bot.guilds] + [guild.id])
    except Exception as erreur:
        logger.info(f"RGPD : retrait de marque impossible : {erreur}")
    cfg = get_config(guild.id)
    set_contexte_serveur(
        cfg, guild.name,
        locale=getattr(guild, "preferred_locale", None))
    salon = guild.system_channel
    if salon is not None and salon.permissions_for(guild.me).send_messages:
        embed = creer_embed(
            "succes", titre=f"🎉 Merci de m'avoir ajouté ! {nom_bot} est prêt",
            description=(
                "Bienvenue dans l'économie du serveur ! Les commandes de "
                "base marchent tout de suite : `/help`, `/banque solde`, "
                "`/work`, `/blackjack`…\n\n"
                "**Administrateurs, deux réglages rapides :**\n"
                "• `/config serveur` — nom et emoji de la monnaie, salons, "
                "noms des rôles staff\n"
                "• `/config modules` — activer ou désactiver crime, jeux, "
                "boutique, salaires et posts\n"
                "• `/config personnaliser` — le nom, la photo et la "
                "description du bot sur **votre** serveur uniquement\n\n"
                "Par défaut : monnaie Pièce 🪙. Rôles, "
                "salons et emojis sont vides : complète-les avec "
                "`/config serveur` pour débloquer les "
                "commandes réservées."
            ),
            miniature=True)
        try:
            await salon.send(embed=harmoniser(embed))
        except discord.HTTPException:
            pass


@bot.event
async def on_guild_remove(guild):
    """Le bot a été retiré d'un serveur : on marque la date de départ.
    Les données du serveur seront purgées après 30 jours si le bot n'y
    revient pas (rgpd.purger_serveurs_partis, au démarrage). Le serveur
    historique n'est jamais marqué ni purgé."""
    if getattr(guild, "unavailable", False):
        return  # simple indisponibilité Discord, pas un départ
    logger.info(f"Retiré du serveur {guild.name} ({guild.id})")
    try:
        await asyncio.to_thread(rgpd.marquer_depart_serveur, guild.id)
    except Exception as erreur:
        logger.info(f"RGPD : marquage de départ impossible : {erreur}")


# --- /config (administrateurs) ---------------------------------------------

@groupe_config.command(
    name="serveur",
    description="⚙️ Monnaie, salons et rôles du bot sur ce serveur (administrateurs)")
@app_commands.describe(
    nom_serveur="Nom personnalisé du serveur affiché par le bot",
    nom_monnaie="Nom de la monnaie du serveur (ex. Pièce, Crédit…)",
    emoji_monnaie="Emoji unicode (🪙) ou personnalisé (<:Piece:id>)",
    pluriel_monnaie="Pluriel de la monnaie si différent du nom + s",
    salon_annonces="Salon des annonces du bot",
    salon_logs="Salon des logs du bot",
    salon_posts="Salon de publication des posts RP/HRP",
    role_gerant="Nom du rôle gérant (commandes staff)",
    role_mafieux="Nom du rôle mafieux (crime, rob, slut)",
    role_banque="Nom du rôle banque",
    role_ping_annonces="Rôle pingé lors des annonces du bot",
    emoji_succes="Emoji des messages de succès du serveur",
    emoji_erreur="Emoji des messages d'erreur du serveur",
    mode="Mode du serveur : normal (commandes en MP) ou RP "
         "(serveur uniquement)",
)
@app_commands.choices(mode=[
    app_commands.Choice(name="normal (commandes en message privé)",
                        value="normal"),
    app_commands.Choice(name="RP (serveur uniquement)", value="rp"),
])
async def slash_setup(interaction: discord.Interaction,
                      nom_serveur: app_commands.Range[str, 1, 100] = None,
                      nom_monnaie: str = None,
                      emoji_monnaie: str = None,
                      pluriel_monnaie: str = None,
                      salon_annonces: discord.TextChannel = None,
                      salon_logs: discord.TextChannel = None,
                      salon_posts: discord.TextChannel = None,
                      role_gerant: str = None,
                      role_mafieux: str = None,
                      role_banque: str = None,
                      role_ping_annonces: discord.Role = None,
                      emoji_succes: str = None,
                      emoji_erreur: str = None,
                      mode: app_commands.Choice[str] = None):
    _contexte_interaction(interaction)
    if interaction.guild is None or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Seul un administrateur du serveur peut configurer le bot.",
                cle="core.admin_uniquement"),
            ephemeral=True)
        return
    # Nom de rôle tapé avec un double espace ou un séparateur
    # voisin : on stocke le vrai nom du rôle du serveur. Un nom qui
    # ne correspond à aucun rôle est refusé en mots simples plutôt
    # que stocké tel quel et jamais reconnu ensuite.
    noms_roles = [role.name for role in interaction.guild.roles]
    roles_saisis = {}
    for libelle, valeur in (("gérant", role_gerant),
                            ("mafieux", role_mafieux),
                            ("banque", role_banque)):
        if valeur is None:
            roles_saisis[libelle] = None
            continue
        canonique = nom_role_canonique(valeur.strip(), noms_roles)
        if canonique is None:
            await interaction.response.send_message(
                f"{emoji_error}  " + _t(
                    "Le rôle {libelle} choisi n'existe pas sur ce "
                    "serveur, vérifie son nom exact dans les "
                    "paramètres du serveur.",
                    libelle=libelle),
                ephemeral=True)
            return
        roles_saisis[libelle] = canonique
    role_gerant = roles_saisis["gérant"]
    role_mafieux = roles_saisis["mafieux"]
    role_banque = roles_saisis["banque"]
    monnaie_updates, erreur = valider_monnaie(
        nom=nom_monnaie, emoji=emoji_monnaie, pluriel=pluriel_monnaie)
    if erreur and (nom_monnaie or emoji_monnaie or pluriel_monnaie):
        await interaction.response.send_message(
            f"{emoji_error}  {erreur}", ephemeral=True)
        return
    try:
        cfg = set_config(
            interaction.guild.id,
            # Nom personnalisé seulement s'il est précisé : sans lui,
            # le réglage actuel est gardé (jamais écrasé par le nom
            # Discord). /config vider le retire.
            nom_serveur=nom_serveur,
            salon_annonces=salon_annonces.id if salon_annonces else None,
            salon_logs=salon_logs.id if salon_logs else None,
            salon_posts=salon_posts.id if salon_posts else None,
            role_gerant=role_gerant,
            role_mafieux=role_mafieux,
            role_banque=role_banque,
            role_ping_annonces=(role_ping_annonces.id
                                if role_ping_annonces else None),
            emoji_worked=emoji_succes,
            emoji_error=emoji_erreur,
            mode=mode.value if mode else None,
            **(monnaie_updates or {}),
        )
    except ValueError as erreur_config:
        await interaction.response.send_message(
            f"{emoji_error}  {erreur_config}", ephemeral=True)
        return
    set_contexte_serveur(cfg, interaction.guild.name,
                         locale=getattr(interaction, "locale", None))
    embed = creer_embed(
        "staff",
        titre=_t("Configuration de {nom} pour ce serveur", nom=nom_bot),
        description="Les valeurs non précisées gardent leur réglage actuel "
                    "ou par défaut. Pense aussi à `/config modules` et "
                    "`/config personnaliser` pour donner au bot le nom et "
                    "la photo de ton serveur.",
        miniature=True)
    embed.add_field(
        name=_t("Nom du serveur"),
        value=cfg.get("nom_serveur") or interaction.guild.name,
        inline=True)
    embed.add_field(
        name=_t("Langue"),
        value=(f"{LANGUES[cfg['langue']][0]} (`{cfg['langue']}`)"
               if cfg.get("langue") in LANGUES
               else _t("automatique (locale Discord de chacun)")),
        inline=True)
    embed.add_field(
        name=_t("Mode"),
        value=(_t("RP — commandes sur le serveur uniquement")
               if cfg.get("mode") == "rp"
               else _t("Normal — commandes en message privé possibles")),
        inline=True)
    embed.add_field(name="Monnaie",
                    value=(f"{cfg['monnaie']} {cfg['nom_monnaie']} "
                           f"(pluriel : {pluriel_monnaie(cfg)})"),
                    inline=True)
    # Rôles/salons/emojis vides par défaut : « à compléter » plutôt
    # que des mentions cassées.
    def _ou_a_completer(valeur, mention=None):
        if not valeur:
            return _t("à compléter")
        return mention.format(valeur) if mention else str(valeur)
    embed.add_field(name="Rôle gérant",
                    value=_ou_a_completer(cfg["role_gerant"]), inline=True)
    embed.add_field(name="Rôle mafieux",
                    value=_ou_a_completer(cfg["role_mafieux"]), inline=True)
    embed.add_field(name="Salon annonces",
                    value=_ou_a_completer(cfg["salon_annonces"], "<#{}>"),
                    inline=True)
    embed.add_field(name="Salon logs",
                    value=_ou_a_completer(cfg["salon_logs"], "<#{}>"),
                    inline=True)
    embed.add_field(name="Salon posts",
                    value=_ou_a_completer(cfg["salon_posts"], "<#{}>"),
                    inline=True)
    embed.add_field(name="Rôle banque",
                    value=_ou_a_completer(cfg["role_banque"]), inline=True)
    embed.add_field(name="Ping annonces",
                    value=_ou_a_completer(cfg["role_ping_annonces"],
                                          "<@&{}>"),
                    inline=True)
    embed.add_field(name="Emojis succès / erreur",
                    value=(f"{cfg['emoji_worked'] or '—'} / "
                           f"{cfg['emoji_error'] or '—'}"),
                    inline=True)
    await interaction.response.send_message(embed=harmoniser(embed), ephemeral=True)


@groupe_config.command(
    name="vider",
    description="⚙️ Vider un champ de configuration (administrateurs)")
@app_commands.describe(champ="Champ à vider")
@app_commands.choices(champ=[
    app_commands.Choice(name=libelle, value=cle)
    for cle, libelle in CHAMPS_VIDABLES.items()])
async def slash_config_vider(interaction: discord.Interaction,
                             champ: app_commands.Choice[str]):
    """Remet un rôle, un salon ou un emoji à vide, sans site.

    La valeur vide est enregistrée : l'ancien réglage ne revient
    pas. Pour le nom personnalisé du serveur, le bot réaffiche le
    vrai nom Discord ; pour le pluriel, retour au pluriel automatique.
    """
    _contexte_interaction(interaction)
    if interaction.guild is None or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Seul un administrateur du serveur peut configurer le bot.",
                cle="core.admin_uniquement"),
            ephemeral=True)
        return
    cfg = vider_champ(interaction.guild.id, champ.value)
    set_contexte_serveur(cfg, interaction.guild.name,
                         locale=getattr(interaction, "locale", None))
    await interaction.response.send_message(
        "✅ " + _t("Le champ **{champ}** est maintenant vide.",
                   cle="core.config_champ_vide",
                   champ=_t(CHAMPS_VIDABLES[champ.value])),
        ephemeral=True)


@groupe_config.command(
    name="modules",
    description="⚙️ Activer ou désactiver un module sur ce serveur (administrateurs)")
@app_commands.describe(
    module="Module concerné",
    actif="true pour activer, false pour désactiver")
@app_commands.choices(module=[
    app_commands.Choice(name="crime (crime, rob, slut)", value="crime"),
    app_commands.Choice(name="jeux (blackjack, roulette)", value="jeux"),
    app_commands.Choice(name="boutique (catalogue, inventaire…)", value="boutique"),
    app_commands.Choice(name="salaires (rôles à salaire)", value="salaires"),
    app_commands.Choice(name="posts (post publier/modifier/supprimer)", value="posts"),
])
async def slash_config_modules(interaction: discord.Interaction,
                               module: app_commands.Choice[str], actif: bool):
    _contexte_interaction(interaction)
    if interaction.guild is None or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Seul un administrateur du serveur peut configurer les modules."),
            ephemeral=True)
        return
    cfg = set_config(interaction.guild.id,
                     modules={module.value: actif})
    set_contexte_serveur(cfg, interaction.guild.name,
                         locale=getattr(interaction, "locale", None))
    etat = _t("activé") + " ✅" if actif else _t("désactivé") + " ⛔"
    lignes = "\n".join(
        f"• **{nom}** : {_t('activé') if valeur else _t('désactivé')}"
        for nom, valeur in cfg["modules"].items())
    embed = creer_embed(
        "staff",
        titre=_t("Module {module} {etat}", module=module.value, etat=etat),
        description="État des modules sur ce serveur :\n" + lignes +
                    "\n\nLes commandes du module désactivé répondent "
                    "proprement et disparaissent de `/help`.",
        miniature=True)
    await interaction.response.send_message(embed=harmoniser(embed), ephemeral=True)


@groupe_config.command(
    name="langue",
    description="🌍 Langue du bot sur ce serveur, ou automatique (administrateurs)")
@app_commands.describe(
    langue="Langue imposée au serveur, ou automatique selon la locale Discord de chacun")
@app_commands.choices(langue=[
    app_commands.Choice(
        name="automatique (locale Discord de chacun)", value="auto"),
] + [app_commands.Choice(name=f"{nom} ({code})", value=code)
     for code, (nom, _locale, _sens) in LANGUES.items()])
async def slash_config_langue(
        interaction: discord.Interaction,
        langue: app_commands.Choice[str] = None):
    """Langue du serveur : réglée ici, sinon locale Discord de chacun.

    Sans argument : affiche le réglage actuel et la langue effective
    pour l'administrateur qui demande.
    """
    cfg = _contexte_interaction(interaction)
    if interaction.guild is None or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Seul un administrateur du serveur peut configurer le bot.",
                cle="core.admin_uniquement"),
            ephemeral=True)
        return
    if langue is not None:
        try:
            cfg = set_config(interaction.guild.id,
                             langue=langue.value)
        except ValueError as erreur_config:
            await interaction.response.send_message(
                f"{emoji_error}  {erreur_config}", ephemeral=True)
            return
        # Confirmation déjà dans la nouvelle langue du serveur.
        set_contexte_serveur(cfg, interaction.guild.name,
                             locale=getattr(interaction, "locale", None))
    reglee = cfg.get("langue") or ""
    embed = creer_embed(
        "staff", titre=_t("Langue du bot sur ce serveur"),
        description=_t(
            "Réglage actuel : **{reglage}**.\n"
            "Langue effective pour toi : **{effective}**.\n\n"
            "En automatique, chacun voit le bot dans sa langue Discord "
            "(repli français si elle n'est pas prise en charge). Une "
            "langue réglée ici s'impose à tout le serveur. Les "
            "descriptions des commandes slash suivent toujours la "
            "langue Discord de chacun.",
            reglage=(f"{LANGUES[reglee][0]} (`{reglee}`)" if reglee
                     else _t("automatique")),
            effective=(f"{LANGUES[langue_contexte()][0]} "
                       f"(`{langue_contexte()}`)")),
        miniature=True)
    await interaction.response.send_message(
        embed=harmoniser(embed), ephemeral=True)


@groupe_config.command(
    name="presence",
    description="⚙️ Textes « joue à » du bot (administrateurs du serveur historique)")
@app_commands.describe(
    texte="Texte à ajouter à la rotation ({serveurs} et {monnaie} acceptés)",
    type_activite="Type d'activité Discord pour ce texte",
    supprimer_numero="Numéro du texte à retirer (voir la liste sans argument)",
    reinitialiser="Revenir à la rotation par défaut")
@app_commands.choices(type_activite=[
    app_commands.Choice(name="joue à", value="playing"),
    app_commands.Choice(name="regarde", value="watching"),
    app_commands.Choice(name="écoute", value="listening"),
    app_commands.Choice(name="en compétition", value="competing"),
])
async def slash_config_presence(
        interaction: discord.Interaction, texte: str = None,
        type_activite: app_commands.Choice[str] = None,
        supprimer_numero: int = None, reinitialiser: bool = False):
    """Présence globale du bot : limite Discord, pas de statut par serveur.

    Réservé aux administrateurs du serveur historique (GUILD_ID) pour
    éviter qu'un serveur tiers change le statut vu par tout le monde.
    Sans argument : affiche la liste actuelle.
    """
    _contexte_interaction(interaction)
    if interaction.guild is None or \
            not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Seul un administrateur peut régler la présence."),
            ephemeral=True)
        return
    if not est_serveur_historique(interaction.guild.id):
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "La présence (« joue à ») est globale au bot : Discord "
                "ne permet pas un statut par serveur. Elle se règle "
                "donc uniquement depuis le serveur historique du bot."),
            ephemeral=True)
        return
    cfg = get_config(interaction.guild.id)
    set_contexte_serveur(cfg, interaction.guild.name,
                         locale=getattr(interaction, "locale", None))
    textes = charger_textes_presence()
    try:
        if reinitialiser:
            textes = enregistrer_textes_presence([])
        elif supprimer_numero is not None:
            if not 1 <= supprimer_numero <= len(textes):
                raise ValueError(
                    f"Numéro invalide : la liste compte {len(textes)} texte(s).")
            textes.pop(supprimer_numero - 1)
            textes = enregistrer_textes_presence(textes)
        elif texte:
            textes = enregistrer_textes_presence(textes + [{
                "type": type_activite.value if type_activite else "playing",
                "texte": texte}])
    except ValueError as erreur_presence:
        await interaction.response.send_message(
            f"{emoji_error}  {erreur_presence}", ephemeral=True)
        return
    if textes:
        lignes = "\n".join(
            f"{i}. `{entree['type']}` — {entree['texte']}"
            for i, entree in enumerate(textes, 1))
        description = ("Rotation personnalisée active (prise en compte "
                       "au prochain changement de statut) :\n" + lignes +
                       "\n\nPlaceholders : `{serveurs}`, `{monnaie}`. "
                       "Ajoute un texte avec `/config presence texte:…`, "
                       "retire-en un avec `supprimer_numero`, ou reviens "
                       "au défaut avec `reinitialiser`.")
    else:
        description = ("Rotation par défaut active. Ajoute un texte avec "
                       "`/config presence texte:…` ({serveurs} et "
                       "{monnaie} acceptés).")
    embed = creer_embed(
        "staff", titre="Présence (« joue à ») du bot",
        description=description, miniature=True)
    await interaction.response.send_message(
        embed=harmoniser(embed), ephemeral=True)


@groupe_config.command(
    name="personnaliser",
    description="⚙️ Nom, photo et description du bot sur CE serveur (administrateurs)")
@app_commands.describe(
    nom="Nom affiché du bot sur ce serveur (32 caractères max)",
    description="Description du bot sur ce serveur (190 caractères max)",
    photo="Photo de profil du bot sur ce serveur (image PNG, JPG, GIF ou WebP)",
    bannière="Bannière du profil du bot sur ce serveur (optionnel)",
    reinitialiser="Remettre le nom, la photo, la bannière et la description par défaut sur ce serveur",
)
async def slash_personnaliser(interaction: discord.Interaction,
                              nom: str = None,
                              description: str = None,
                              photo: discord.Attachment = None,
                              bannière: discord.Attachment = None,
                              reinitialiser: bool = False):
    """Profil du bot propre à ce serveur (PATCH /guilds/{id}/members/@me).

    Discord stocke ce profil par serveur : les autres serveurs gardent le
    nom, la photo et la description par défaut du bot.
    """
    import base64
    from discord.http import Route

    _contexte_interaction(interaction)
    if interaction.guild is None or not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Seul un administrateur du serveur peut personnaliser le bot."),
            ephemeral=True)
        return
    if not reinitialiser and nom is None and description is None and photo is None and bannière is None:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Précise au moins un élément à changer : nom, "
                "description, photo ou bannière (ou reinitialiser=True)."),
            ephemeral=True)
        return
    if nom is not None and not 1 <= len(nom.strip()) <= 32:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "Le nom doit faire entre 1 et 32 caractères."),
            ephemeral=True)
        return
    if description is not None and len(description) > 190:
        await interaction.response.send_message(
            f"{emoji_error}  " + _t(
                "La description doit faire 190 caractères maximum."),
            ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    async def image_data_uri(piece):
        if piece.content_type not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
            raise ValueError("format")
        if piece.size > 8 * 1024 * 1024:
            raise ValueError("taille")
        contenu = await piece.read()
        return f"data:{piece.content_type};base64," + base64.b64encode(contenu).decode()

    payload = {}
    faits = []
    try:
        if reinitialiser:
            payload = {"nick": None, "avatar": None, "banner": None, "bio": None}
            faits.append(_t("profil remis par défaut"))
        else:
            if nom is not None:
                payload["nick"] = nom.strip()
                faits.append(_t("nom : **{nom}**", nom=nom.strip()))
            if description is not None:
                payload["bio"] = description
                faits.append(_t("description mise à jour"))
            if photo is not None:
                payload["avatar"] = await image_data_uri(photo)
                faits.append(_t("photo de profil mise à jour"))
            if bannière is not None:
                payload["banner"] = await image_data_uri(bannière)
                faits.append(_t("bannière mise à jour"))
    except ValueError as erreur:
        message = (_t("Le fichier doit etre une image PNG, JPG, GIF ou WebP.")
                   if str(erreur) == "format"
                   else _t("L'image doit faire 8 Mo maximum."))
        await interaction.followup.send(f"{emoji_error}  {message}", ephemeral=True)
        return

    try:
        await bot.http.request(
            Route("PATCH", "/guilds/{guild_id}/members/@me",
                  guild_id=interaction.guild.id),
            json=payload,
            reason=f"Personnalisation du bot par {interaction.user} via /config personnaliser")
    except discord.Forbidden:
        await interaction.followup.send(
            f"{emoji_error}  " + _t(
                "Discord a refusé : vérifie que le bot a la permission "
                "Changer le pseudo sur ce serveur."), ephemeral=True)
        return
    except discord.HTTPException as erreur:
        await interaction.followup.send(
            f"{emoji_error}  " + _t(
                "Discord a refusé la personnalisation. "
                "Réessaie dans quelques minutes si tu viens de la "
                "changer plusieurs fois."),
            ephemeral=True)
        return

    embed = discord.Embed(
        title=_t("Profil du bot personnalisé pour {serveur}",
                 serveur=interaction.guild.name),
        description=(_t("Changements appliqués sur ce serveur "
                        "uniquement : {changements}.",
                        changements=", ".join(faits)) + "\n" + _t(
                     "Les autres serveurs gardent le profil par défaut du bot.")),
        color=discord.Color.green())
    embed.set_footer(text=nom_bot, icon_url=BOT_ICON)
    await interaction.followup.send(embed=harmoniser(embed), ephemeral=True)


bot.run(token)
