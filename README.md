# Site Scraper — prototype

Service Docker dédié au scraping de pages listing (Gartner Marketing, etc.) : récupération du **titre**, de l’**URL** et des **insights** (meta description / extrait) en base PostgreSQL.

## Démarrage rapide

### 1. Lancer PostgreSQL + API (tout-en-un)

```bash
cd d:/dev/docker/site-scraper
docker compose up --build
```

Le compose démarre :
- **PostgreSQL** sur le port hôte `5434` (base `sendit`, tables créées automatiquement)
- **API scraper** sur http://127.0.0.1:3020/health

### 2. Migration manuelle (seulement si vous utilisez une base externe)

Si vous préférez la base `tgm-deploy-db` au lieu du Postgres embarqué :

```bash
docker exec -i tgm-deploy-db psql -U postgres -d sendit < ../backend/migrations/20260526_site_scraper.sql
```

Puis dans `docker-compose.yml`, remplacez `DATABASE_URL` par votre URL et commentez le service `db`.

### Session obligatoire

Toutes les routes `/v1` demandent une session TargetMania (cookie `tgm_session` ou `Authorization: Bearer`).
Seul `/health` est public. `JWT_SECRET` doit être celui du backend ; absent, l'API répond 503.

### 3. Interface Vue (front-tgm)

Le proxy Vite `/site-scraper-api` pointe vers le port **3020**.

```bash
cd d:/dev/vuejs/front-tgm
npm run dev
```

Pages :
- `/tools/scraper/sites` — ajouter / scraper des sites
- `/tools/scraper/articles` — liste + détail (titre, URL, insights)

## API

| Méthode | Route | Description |
|---------|-------|-------------|
| GET | `/v1/sites` | Liste des sites |
| POST | `/v1/sites` | Créer un site |
| POST | `/v1/sites/{id}/scrape?sync=true` | Lancer un scrape |
| GET | `/v1/articles?site_id=&limit=&offset=` | Articles |
| GET | `/v1/articles/{id}` | Détail article |

## Types de scraper

- **gartner** — sélecteurs orientés gartner.com (fallback générique)
- **francetravail** — API « Offres d'emploi v2 » de francetravail.io, un seul passage automatique par jour (6 h, Maurice).
  URL de la source : une recherche `https://candidat.francetravail.fr/offres/recherche?motsCles=…&lieux=75D`.
  Demande `FRANCE_TRAVAIL_CLIENT_ID` et `FRANCE_TRAVAIL_CLIENT_SECRET`
- **boamp** — avis de marchés publics, API ouverte du BOAMP (sans clé), un seul passage automatique par jour (6 h, Maurice).
  URL de la source : une recherche `https://www.boamp.fr/pages/recherche/?refine.type_avis=1&refine.dc=163&motsCles=CRM`
  (`refine.type_avis` : 1 = avis de marché, 6 = résultats ; `motsCles` : termes cherchés en plus dans l'objet).
- **email** — aucune page lue : les offres arrivent des adresses `alert_email` (obligatoires), relevées par le backend
  chaque jour à 9 h (Maurice). Jamais scrapée, ni à la main ni par un passage. L'URL sert à reconnaître les liens des offres
- **generic** — liens d’articles détectés par heuristiques URL + titres

> Note : certains sites (dont Gartner) peuvent bloquer les requêtes HTTP simples. Pour la prod, prévoir Playwright headless dans un profil Docker séparé.

## Intégration tgm-deploy

1. Service `site-scraper` dans `tgm-deploy/docker-compose.prod.yml` (déjà prévu).
2. Nginx : copier `tgm-deploy/nginx/snippets/site-scraper-proxy.conf.example` dans le vhost front.
3. Migration : `backend/migrations/20260526_site_scraper.sql` sur la base `sendit`.
4. Clone serveur : `git clone git@github.com:ayaponcho/site-scraper.git` au même niveau que `tgm-deploy`.

## Audit d'une landing

`POST /v1/analyze-url/audit` lit d'abord le HTML. S'il est presque vide (page construite en JavaScript),
la page est ouverte dans Chromium sans fenêtre. L'audit reçoit tout le texte, titres et boutons compris.
Page illisible : réponse 422, aucun audit n'est inventé. Adresses internes : réponse 400.

En local hors Docker : `playwright install --only-shell chromium`.

## GitHub Actions

| Workflow | Déclencheur | Rôle |
|----------|-------------|------|
| `ci.yml` | push / PR sur main | compileall + docker build |
| `deploy-ssh.yml` | push main (app/**) ou manuel | SSH → pull + rebuild sur OVH |

**Secrets** (repo `site-scraper` → Settings → Secrets) — mêmes que les autres projets :

- `SSH_HOST`
- `SSH_USER`
- `SSH_PRIVATE_KEY`
- `DEPLOY_PATH` — chemin de **tgm-deploy** (ex. `/home/debian/tgm-deploy`)

Optionnel : `SSH_PORT` (défaut 22).
