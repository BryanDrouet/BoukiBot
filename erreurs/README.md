# Pages d'erreur BoukiBot

Design : carte centrée façon modal, gros code d'erreur, texte court,
boutons « Retour » et « Retour à l'accueil ». Aucune navbar, aucun
footer, aucun bouton info. CSS/JS 100 % inline, aucune ressource
externe, pour s'afficher même quand le site ne répond pas.

## Ce qui est branché dans le code

- Le middleware de `dashboard.py` rend cette page pour les erreurs
  HTTP non-API (404, etc.) et pour l'erreur interne 500 non-API.
  L'API reste en JSON, les redirections 3xx sont inchangées.
- Route `GET /erreur/{status}` et `GET /erreur/{status}.html`
  (statut 400-599), accessible sur l'hôte public et l'admin.

## Solution retenue côté infra : Cloudflare

Pendant un déploiement, c'est le proxy Coolify/Traefik qui répond
503/504 avant même d'atteindre le bot : le code ci-dessus ne peut
pas couvrir ce cas tout seul.

La personnalisation du fallback Coolify se règle à l'échelle du
**serveur entier** ; l'owner du VPS (Antonin/totolol24) l'a refusée
le 18 décembre 2026 (plusieurs équipes, 50 à 100 applications sur
le même serveur). On ne touche donc à rien côté proxy Coolify.

Solution retenue, entièrement côté `example.com` :

1. Enregistrements DNS `boukibot` et `admin-boukibot` en mode
   **proxy Cloudflare** (nuage orange) au lieu de DNS only.
2. Worker `cloudflare-worker.js` déployé sur les routes
   `boukibot.example.com/*` et `admin-boukibot.example.com/*`.
   Il laisse passer toutes les requêtes et remplace uniquement
   les réponses 502/503/504 (et 520-527, 530 quand Cloudflare ne
   joint pas l'origine) par la page stylée, pour les visites de
   pages (GET/HEAD avec `Accept: text/html`). L'API JSON du
   dashboard et les autres méthodes passent inchangées, donc la
   récupération automatique du dashboard sans F5 continue de
   fonctionner. Réponse de remplacement : même statut (503 pour
   les codes Cloudflare 52x/530), `Retry-After: 30`,
   `Cache-Control: no-store`, `X-Robots-Tag: noindex`.

`coolify-503.html` est conservé comme référence du design (HTML
autonome prêt à coller), mais il n'est pas appliqué dans Coolify.
