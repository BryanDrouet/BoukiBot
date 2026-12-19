# Variables d'environnement

Aucune valeur réelle ici : copie `.env.example` vers `.env` et renseigne
tes propres valeurs. Ne commite jamais `.env`.

| Variable | Requise | Rôle |
|---|---|---|
| `BOT_TOKEN` | oui | Token du bot (portail développeur Discord > Bot). Secret. |
| `GUILD_ID` | non | ID du serveur historique (mode RP, base principale). Sans elle, tous les serveurs sont en mode générique. |
| `DATA_PSEUDONYM_SECRET` | recommandée | Secret HMAC de pseudonymisation des identifiants stockés. À créer avant le premier déploiement, ne jamais changer ensuite. Secret. |
| `BOUKIBOT_DATA_DIR` | non | Dossier des données persistantes (défaut : `database/` en local, volume Docker en production). |
| `PRESENCE_ROTATION` | non | Active la présence tournante (`1`/`0`). |
| `PRESENCE_TEXTE` | non | Texte de présence unique prioritaire. |
| `PRESENCE_INTERVALLE_MINUTES` | non | Délai de rotation de la présence (défaut 5). |
| `SOURCE_COMMIT` / `GIT_COMMIT` | non | Commit déployé, affiché en court dans le log de démarrage. |

Ce dépôt contient le bot seul : aucune variable de site web n'est
requise, `BOT_TOKEN` suffit pour démarrer.
