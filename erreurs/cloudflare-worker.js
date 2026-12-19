// Worker Cloudflare BoukiBot : page d'erreur stylée quand le proxy
// répond 502/503/504 (déploiement, conteneur arrêté) ou quand
// Cloudflare ne joint pas l'origine (520-527, 530).
// Routes : boukibot.example.com/* et admin-boukibot.example.com/*
// (les deux enregistrements DNS doivent être en mode proxy).
// Seules les visites de pages (GET/HEAD, Accept: text/html) sont
// remplacées : l'API JSON et les autres méthodes passent inchangées.

const CODES_REMPLACES = new Set([
  502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 527, 530,
]);

function pageErreur(code) {
  return `<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0a100b">
<meta name="robots" content="noindex">
<title>${code} — BoukiBot</title>
<style>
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
.carte-erreur { width:min(100%,26rem); background:var(--panneau);
  border:1px solid var(--bord); border-radius:var(--rayon-l);
  padding:2rem 1.5rem; display:flex; flex-direction:column;
  gap:1rem; text-align:center; }
.code-erreur { margin:0; color:var(--rouge); font-weight:800;
  font-size:clamp(3.5rem,18vw,5rem); line-height:1; }
.texte-erreur { margin:0; color:var(--muet); }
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
</style>
</head>
<body>
<main class="carte-erreur">
  <p class="code-erreur">${code}</p>
  <p class="texte-erreur">Temporairement indisponible, réessaie dans un instant.</p>
  <div class="actions-erreur">
    <a class="bouton-retour" id="bouton-retour" href="https://boukibot.example.com/">Retour</a>
    <a class="bouton-accueil" href="https://boukibot.example.com/">Retour à l'accueil</a>
  </div>
</main>
<script>
document.getElementById("bouton-retour")
  .addEventListener("click", function (e) {
    if (window.history.length > 1) {
      e.preventDefault();
      window.history.back();
    }
  });
</script>
</body>
</html>
`;
}

function reponseErreur(code, methode) {
  return new Response(methode === "HEAD" ? null : pageErreur(code), {
    status: code,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Retry-After": "30",
      "Cache-Control": "no-store",
      "X-Robots-Tag": "noindex",
    },
  });
}

export default {
  async fetch(request) {
    const visitePage =
      (request.method === "GET" || request.method === "HEAD") &&
      (request.headers.get("accept") || "").includes("text/html");

    let reponse;
    try {
      reponse = await fetch(request);
    } catch (e) {
      if (visitePage) return reponseErreur(503, request.method);
      throw e;
    }

    if (visitePage && CODES_REMPLACES.has(reponse.status)) {
      // Les codes 52x/530 sont générés par Cloudflare : on répond 503.
      const code = reponse.status >= 520 ? 503 : reponse.status;
      return reponseErreur(code, request.method);
    }
    return reponse;
  },
};
