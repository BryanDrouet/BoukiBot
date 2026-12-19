# Auto-héberger BoukiBot

## Prérequis

- Une application Discord (portail développeur) avec un bot, les intents
  Server Members, Message Content et Presence activés.
- Docker + Docker Compose, ou Python 3.11.

## Avec Docker (recommandé)

```bash
git clone https://github.com/BryanDrouet/BoukiBot.git
cd BoukiBot
cp .env.example .env   # renseigne BOT_TOKEN (seul obligatoire)
docker compose up -d --build
docker compose logs -f
```

Les données vivent dans le volume `boukibot-db` : sauvegarde-le
régulièrement, il contient toute l'économie des serveurs.

## Sans Docker

```bash
pip install -r requirements.txt
cp .env.example .env
python main.py
```

## Inviter le bot

Remplace `CLIENT_ID` par l'ID de ton application :

```
https://discord.com/oauth2/authorize?client_id=CLIENT_ID&permissions=309506165824&integration_type=0&scope=bot+applications.commands
```

Puis, sur chaque serveur, un administrateur lance `/config serveur`
(nom personnalisé du serveur, monnaie, salons, rôles, emojis, mode),
`/config modules` et `/config langue`. `/config vider` remet un
rôle, un salon ou un emoji à vide.

## Gérer le bot

Ce dépôt contient le bot seul, sans site web : toute la gestion se
fait en slash commands : `/config …`, `/admin …` (dont
`/admin solde-ajuster` et `/admin item-modifier`) et
`/annonce libre` (titre + message personnalisés).

## Mises à jour

```bash
git pull
docker compose up -d --build
```

Ne change jamais `DATA_PSEUDONYM_SECRET` entre deux déploiements.
