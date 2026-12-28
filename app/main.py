import logging
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.auth import exiger_session
from app.config import settings
from app.db import check_db
from app.routes import articles, cron as cron_routes, extension_urls, internal, sites, url_analyze
from app.scrape_errors import rethrow_as_http
from app import extension_urls as collecte
from app import filtre_titre
from app import frequence
from app import cron, service
from app import url_recherche
from app import alert_email, sources_boamp
from app import source_refusee
from app import analyse_manuelle, offre_terminee

logger = logging.getLogger(__name__)

APP_VERSION = "0.3.41"


@asynccontextmanager
async def lifespan(_: FastAPI):
    collecte.ensure_table()
    filtre_titre.ensure_column()
    url_recherche.ensure_column()
    alert_email.ensure_column()
    source_refusee.ensure_column()
    analyse_manuelle.ensure_column()
    offre_terminee.ensure_column()
    frequence.ensure_tables()
    sources_boamp.ajouter()
    cron.demarrer()
    frequence.demarrer()
    yield
    await frequence.arreter()
    await cron.arreter()


app = FastAPI(
    title="Site Scraper API",
    description="Scraping de sites d'insights (Gartner, etc.) — prototype",
    version="0.1.0",
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]


def _cors_headers(request: Request) -> dict[str, str]:
    origin = request.headers.get("origin")
    if not origin:
        return {}
    if origins and origin not in origins and "*" not in origins:
        return {}
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Credentials": "true",
    }


app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Réponse JSON + CORS même sur erreur DB (évite « Failed to fetch » opaque)."""
    if isinstance(exc, HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=_cors_headers(request),
        )
    try:
        rethrow_as_http(exc)
    except HTTPException as http_exc:
        return JSONResponse(
            status_code=http_exc.status_code,
            content={"detail": http_exc.detail},
            headers=_cors_headers(request),
        )
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": str(exc)},
        headers=_cors_headers(request),
    )

# Tout /v1 demande une session ; seul /health reste public.
SESSION = [Depends(exiger_session)]

app.include_router(sites.router, prefix="/v1", dependencies=SESSION)
app.include_router(articles.router, prefix="/v1", dependencies=SESSION)
app.include_router(extension_urls.router, prefix="/v1", dependencies=SESSION)
app.include_router(url_analyze.router, prefix="/v1", dependencies=SESSION)
app.include_router(cron_routes.router, prefix="/v1", dependencies=SESSION)
# Secret partagé, pas de session : le backend relit les offres même si l'onglet est fermé.
app.include_router(internal.router, prefix="/v1")


@app.get("/health")
def health():
    return {"status": "ok", "database": check_db(), "collecte": collecte.table_ready(), "version": APP_VERSION, "boamp": sources_boamp.etat()}


@app.post("/v1/scrape-all", dependencies=SESSION)
async def scrape_all(background: BackgroundTasks, sync: bool = False):
    if sync:
        results = await service.scrape_all_enabled()
        return {"results": results}

    async def _job():
        await service.scrape_all_enabled()

    background.add_task(_job)
    return {"status": "started"}
