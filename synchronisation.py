"""Synchronisation des slash commands : globale uniquement.

Historique : le bot copiait aussi ses commandes sur le serveur
historique (copy_global_to + sync guild) pour les rendre disponibles
immédiatement. Discord additionne alors commandes globales et
commandes propres au serveur dans l'autocomplétion : chaque commande
apparaissait en double sur ce serveur (100 entrées pour 50
endpoints). On ne synchronise donc plus qu'en global, et on purge
une fois les anciennes copies propres au serveur historique.
"""


def compter_endpoints(commandes):
    """Nombre d'endpoints : commandes directes + sous-commandes.

    `commandes` est la liste de premier niveau renvoyée par
    tree.sync() ou tree.get_commands() ; les groupes portent leurs
    sous-commandes dans `.commands`.
    """
    total = 0
    for commande in commandes or []:
        sous = getattr(commande, "commands", None) or []
        total += len(sous) if sous else 1
    return total


async def synchroniser_commandes(tree, guild=None, journaliser=None):
    """Purge les copies guild éventuelles, puis sync globale.

    Idempotent et sûr : la purge (clear_commands + sync guild vide)
    peut être répétée à chaque démarrage, elle ne touche pas aux
    commandes globales. Si elle échoue, on journalise et on continue
    vers la sync globale plutôt que de bloquer le démarrage.
    Retourne la liste des commandes globales synchronisées.
    """
    if guild is not None:
        try:
            tree.clear_commands(guild=guild)
            await tree.sync(guild=guild)
        except Exception as erreur:  # ne jamais bloquer le démarrage
            if journaliser is not None:
                journaliser(
                    "Purge des anciennes commandes du serveur "
                    f"historique impossible : {erreur}")
    return await tree.sync()
