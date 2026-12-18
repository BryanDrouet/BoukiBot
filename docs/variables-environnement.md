# Variables d'environnement

Aucune valeur réelle ici : copie `.env.example` vers `.env` et renseigne
tes propres valeurs. Ne commite jamais `.env`.

| Variable | Requise | Rôle |
|---|---|---|
| `BOT_TOKEN` | oui | Token du bot (portail développeur Discord > Bot). Secret. |
| `GUILD_ID` | non | ID du serveur historique (mode RP, base principale). Sans elle, tous les serveurs sont en mode générique. |
| `DATA_PSEUDONYM_SECRET` | recommandée | Secret HMAC de pseudonymisation des identifiants stockés. À créer avant le premier déploiement, ne jamais changer ensuite. Secret. |
| `BOUKIBOT_DATA_DIR` | non | Dossier des données persistantes (défaut : `database/` en local, volume Docker en production). |
| `DISCORD_CLIENT_ID` | dashboard | ID client OAuth2 de l'application Discord. |
| `DISCORD_CLIENT_SECRET` | dashboard | Secret client OAuth2. Secret. |
| `DASHBOARD_BASE_URL` | dashboard | URL publique de l'espace gérants, ex. `https://admin.exemple.fr`. |
| `PUBLIC_BASE_URL` | non | URL du site public, ex. `https://bot.exemple.fr`. |
| `DASHBOARD_PORT` | non | Port d'écoute du site/dashboard (défaut 8080). |
| `SESSION_SECRET` | dashboard | Secret de signature des sessions du dashboard. Secret. |
| `PRESENCE_ROTATION` | non | Active la présence tournante (`1`/`0`). |
| `PRESENCE_TEXTE` | non | Texte de présence unique prioritaire. |
| `PRESENCE_INTERVALLE_MINUTES` | non | Délai de rotation de la présence (défaut 5). |
| `SOURCE_COMMIT` / `GIT_COMMIT` | non | Commit déployé, affiché en court dans le log de démarrage. |

Le dashboard et le site public sont désactivés si une des variables
dashboard requises est absente ; le bot fonctionne sans.
