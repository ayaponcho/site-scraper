"""Sites carrières Workday (`<tenant>.wdN.myworkdayjobs.com`) : la liste des offres se lit par leur API JSON.

La page HTML est construite en JavaScript et répond souvent 429 au serveur. L'API publique du même site,
`POST /wday/cxs/<tenant>/<site>/jobs`, rend les offres page par page avec les filtres de l'URL (`appliedFacets`).
Chaque offre garde l'adresse de sa page, dont le JobPosting est lu ensuite comme pour les autres sites.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from urllib.parse import parse_qsl, urlparse

import httpx

from app.config import settings
from app.scrape_errors import raise_http_for_scrape_error
from app.scrapers.base import ScrapedArticle

logger = logging.getLogger(__name__)

PAR_PAGE = 20  # maximum accepté par Workday
MAX_OFFRES = 500
PAUSE_ENTRE_PAGES = 0.5
ESSAIS = 3
ATTENTE_MAX = 20.0
_LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
# Paramètres d'URL qui ne sont pas des filtres.
_PAS_DES_FILTRES = {"q", "source", "redirect", "clientRequestID"}


def est_workday(url: str | None) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host.endswith(".myworkdayjobs.com")


def lire_url(url: str) -> dict:
    """Base de l'API, base des pages d'offre, filtres et texte cherché d'une URL de recherche Workday."""
    parsed = urlparse(url)
    host = parsed.hostname or ""
    tenant = host.split(".")[0]
    segments = [s for s in parsed.path.split("/") if s]
    locale = segments[0] if segments and _LOCALE.match(segments[0]) else None
    reste = segments[1:] if locale else segments
    if not reste:
        raise ValueError(f"URL Workday sans nom de site : {url}")
    site = reste[0]
    filtres: dict[str, list[str]] = {}
    texte = ""
    for cle, valeur in parse_qsl(parsed.query):
        if cle == "q":
            texte = valeur
        elif cle not in _PAS_DES_FILTRES and valeur:
            filtres.setdefault(cle, []).append(valeur)
    origine = f"{parsed.scheme}://{parsed.netloc}"
    return {
        "api": f"{origine}/wday/cxs/{tenant}/{site}/jobs",
        "pages": f"{origine}/{locale}/{site}" if locale else f"{origine}/{site}",
        "filtres": filtres,
        "texte": texte,
    }


def _attente(reponse: httpx.Response, essai: int) -> float:
    try:
        demandee = float(reponse.headers.get("Retry-After", ""))
    except ValueError:
        demandee = 2.0 * 2**essai
    return min(max(demandee, 1.0), ATTENTE_MAX)


async def _page(client: httpx.AsyncClient, api: str, corps: dict) -> dict:
    """Une page de résultats. 429 : attend (Retry-After) et réessaie, puis abandonne avec l'erreur HTTP."""
    for essai in range(ESSAIS):
        reponse = await client.post(api, json=corps)
        if reponse.status_code == 429 and essai < ESSAIS - 1:
            attente = _attente(reponse, essai)
            logger.info("Workday 429 sur %s : nouvel essai dans %.0f s", api, attente)
            await asyncio.sleep(attente)
            continue
        try:
            reponse.raise_for_status()
        except Exception as exc:
            raise_http_for_scrape_error(exc)
        return reponse.json()
    raise AssertionError("inaccessible")


async def scrape_workday_listing(url: str, garder: Callable[[str], bool] | None = None) -> list[ScrapedArticle]:
    """Offres de la recherche Workday `url`, filtres compris. `garder` : filtre de titre de la source."""
    cible = lire_url(url)
    articles: list[ScrapedArticle] = []
    vues: set[str] = set()
    async with httpx.AsyncClient(
        timeout=settings.scrape_timeout_seconds,
        headers={"User-Agent": settings.user_agent, "Accept": "application/json", "Content-Type": "application/json"},
        proxy=settings.scrape_http_proxy or None,
    ) as client:
        offset = 0
        # Workday ne donne le total qu'avec la première page (0 ensuite).
        total: int | None = None
        while offset < MAX_OFFRES:
            corps = {"appliedFacets": cible["filtres"], "limit": PAR_PAGE, "offset": offset, "searchText": cible["texte"]}
            donnees = await _page(client, cible["api"], corps)
            offres = donnees.get("jobPostings") or []
            for offre in offres:
                titre = str(offre.get("title") or "").strip()
                chemin = str(offre.get("externalPath") or "")
                if not titre or not chemin.startswith("/"):
                    continue
                lien = cible["pages"] + chemin
                if lien in vues or (garder and not garder(titre)):
                    continue
                vues.add(lien)
                articles.append(ScrapedArticle(title=titre[:500], url=lien))
            offset += PAR_PAGE
            if total is None and isinstance(donnees.get("total"), int):
                total = donnees["total"]
            if not offres or (total is not None and offset >= total):
                break
            await asyncio.sleep(PAUSE_ENTRE_PAGES)
    return articles
