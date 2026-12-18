import os

"""Titre du statut Bot"""
Titre = "Gère l'économie du serveur"

"""Etat du statut Bot"""
Etat = "Créer par Bryan."

"""Nom du role de gérant du Bot"""
Gerant = "GBB・Gérant BoukiBot"

"""Nom du role des mafieux du Bot"""
Mafieux = "M・Mafieux"

"""Nom du role de la banque de l'état du Bot"""
Banque = "BDB・Banque Du Boukistan"

"""Nom du role de gérant des JO"""
JOs = "GJO •  Gérant JOem"

"""Nom du role des Ministres"""
Ministre = "M・Ministre"

"""Nom du role du Président de la République"""
President = "PR・Président de la République"

"""Nom du role du Premier Ministre"""
PremierMinistre = "PM・Premier Ministre"

"""Préfix des commandes du Bot"""
BOT_PREFIX = "+"

"""Nom du Bot"""
nom_bot = "BoukiBot"

"""Monnaie du Bot"""
monnaie = "🪙"

"""Nom de la monnaie du Bot au singulier"""
nom_monnaie = "Bouken"

"""Id du role de ping annonces du Bot"""
ping_annonces_bot = int(os.environ.get("PING_ANNONCES_ROLE_ID", "0"))

"""Token du Bot"""
token = os.environ.get("BOT_TOKEN", "")

"""Id du compte du Bot"""
id_bot = int(os.environ.get("DISCORD_CLIENT_ID", "0"))

"""Emoji du Bot pour les commandes réussies"""
emoji_worked = "✅"

"""Emoji du Bot pour les commandes échouées"""
emoji_error = "❌"

"""Id du channel d'annonce du Bot"""
channelBot = int(os.environ.get("CHANNEL_ANNONCES_ID", "0"))

"""Id du channel de logs du Bot"""
log_channel = int(os.environ.get("CHANNEL_LOGS_ID", "0"))

"""Id du channel du Feed BoukiTweets"""
TARGET_CHANNEL_ID = int(os.environ.get("CHANNEL_POSTS_ID", "0"))

"""Lien de l'image de la photo de profil de votre Bot"""
BOT_ICON = os.environ.get("BOT_ICON_URL", "").strip()  # sinon avatar Discord CDN size=128 (presentation.definir_icone_bot)
