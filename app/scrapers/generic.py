import logging
import re
from collections.abc import Callable
from datetime import datetime
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.scrape_errors import raise_http_for_scrape_error
from app.sources_manuelles import refuser_si_manuelle
from app.scrapers.base import ScrapedArticle
from app.scrapers.job_posting import lire_job_posting
from app.url_utils import canonical_article_url

logger = logging.getLogger(__name__)

ARTICLE_PATH_HINTS = (
    "/article/",
    "/articles/",
    "/insights/",
    "/blog/",
    "/news/",
    "/research/",
    "/report/",
    "/webinar/",
    "/podcast/",
)


def _normalize_url(base: str, href: str) -> str | None:
    if not href or href.startswith(("#", "javascript:", "mailto:")):
        return None
    absolute = urljoin(base, href.split("?")[0].split("#")[0].rstrip("/"))
    parsed = urlparse(absolute)
    if parsed.scheme not in ("http", "https"):
        return None
    return absolute


LISTING_PATH_EXCLUDES = (
    "/tag/",
    "/category/",
    "/author/",
    "/page/",
    "/search/",
    "/newsletter",
)


def _looks_like_article(url: str, base_host: str) -> bool:
    parsed = urlparse(url)
    base_norm = base_host.lower().removeprefix("www.")
    host_norm = (parsed.netloc or "").lower().removeprefix("www.")
    if host_norm and host_norm != base_norm:
        return False
    path = parsed.path.lower()
    if any(ex in path for ex in LISTING_PATH_EXCLUDES):
        return False
    if path.startswith("/reports/tag"):
        return False
    if "datareportal.com" in host_norm:
        if not path.startswith("/reports/") or path.startswith("/reports/tag"):
            return False
    if any(hint in path for hint in ARTICLE_PATH_HINTS):
        return True
    segments = [s for s in path.split("/") if s]
    if len(segments) >= 3 and segments[-1] not in ("marketing", "insights", "en"):
        return True
    return False


def _extract_insights_from_soup(soup: BeautifulSoup) -> str | None:
    for selector in (
        'meta[name="description"]',
        'meta[property="og:description"]',
        'meta[name="twitter:description"]',
    ):
        tag = soup.select_one(selector)
        if tag and tag.get("content"):
            text = tag["content"].strip()
            if len(text) > 40:
                return text

    for selector in (
        "article p",
        ".article-body p",
        ".content p",
        "main p",
        "p",
    ):
        paragraphs = [
            p.get_text(" ", strip=True)
            for p in soup.select(selector)
            if len(p.get_text(strip=True)) > 60
        ]
        if paragraphs:
            return " ".join(paragraphs[:3])[:2000]
    return None


async def fetch_html(url: str, guard=None) -> str:
    """`guard` : fonction async appelée avant chaque requête, redirections comprises."""
    refuser_si_manuelle(url)
    headers = {
        "User-Agent": settings.user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,fr;q=0.8",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Upgrade-Insecure-Requests": "1",
    }
    parsed = urlparse(url)
    if parsed.netloc.endswith("gartner.com"):
        headers["Referer"] = f"{parsed.scheme}://{parsed.netloc}/"

    async with httpx.AsyncClient(
        timeout=settings.scrape_timeout_seconds,
        follow_redirects=True,
        headers=headers,
        proxy=settings.scrape_http_proxy or None,
        event_hooks={"request": [guard] if guard else []},
    ) as client:
        try:
            response = await client.get(url)
            response.raise_for_status()
        except Exception as exc:
            raise_http_for_scrape_error(exc)
        return response.text


async def fetch_article_insights(url: str) -> str | None:
    insights, _ = await fetch_article_details(url)
    return insights


async def fetch_article_details(url: str) -> tuple[str | None, datetime | None]:
    """Extrait et date de publication de la page. Offre avec JobPosting : sa description complète."""
    try:
        html = await fetch_html(url)
        soup = BeautifulSoup(html, "lxml")
        offre = lire_job_posting(soup)
        if offre:
            return offre.texte(), offre.publiee_le
        return _extract_insights_from_soup(soup), None
    except Exception as exc:
        logger.warning("Could not fetch insights for %s: %s", url, exc)
        return None, None


# Chemin d'une page d'offre sur un site carrières : `/job/Titre/68670-en_US` (SuccessFactors),
# `/fr-global/jobs/titre-41979.html` (Danone)…
OFFRE_PATH_HINTS = (
    "/job/",
    "/jobs/",
    "/offre/",
    "/offres/",
    "/offre-",
    "/emploi/",
    "/emplois/",
    "/vacancy/",
    "/vacancies/",
    "/position/",
    "/positions/",
)


def _ressemble_a_une_offre(url: str, base_host: str) -> bool:
    parsed = urlparse(url)
    host_norm = (parsed.netloc or "").lower().removeprefix("www.")
    if host_norm and host_norm != base_host.lower().removeprefix("www."):
        return False
    path = parsed.path.lower()
    return any(hint in path and not path.endswith(hint) for hint in OFFRE_PATH_HINTS)


def _liens(html: str, list_url: str, offres: bool) -> list[tuple[str, str]]:
    """(titre, url) des liens qui ressemblent à des articles, ou à des offres pour un site carrières."""
    soup = BeautifulSoup(html, "lxml")
    base_host = urlparse(list_url).netloc
    seen: set[str] = set()
    liens: list[tuple[str, str]] = []

    for anchor in soup.find_all("a", href=True):
        url = _normalize_url(list_url, anchor.get("href", ""))
        if not url or url in seen:
            continue

        title = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True))
        if len(title) < 12:
            parent = anchor.find_parent(["h1", "h2", "h3", "h4", "article", "li"])
            if parent:
                title = re.sub(r"\s+", " ", parent.get_text(" ", strip=True))

        retenu = _looks_like_article(url, base_host) or (offres and _ressemble_a_une_offre(url, base_host))
        if len(title) < 12 or not retenu:
            continue
        seen.add(url)
        liens.append((title, url))
    return liens


async def _liens_apres_javascript(list_url: str) -> list[tuple[str, str]]:
    """Liens de la page affichée dans Chromium. Vide si le rendu échoue : on garde alors le HTML reçu."""
    from app.scrapers.render import is_public_url, render_html

    try:
        if not await is_public_url(list_url):
            return []
        return _liens(await render_html(list_url), list_url, offres=True)
    except Exception as exc:
        logger.warning("Rendu JavaScript impossible pour %s : %s", list_url, exc)
        return []


def _seulement_les_offres(liens: list[tuple[str, str]], page_url: str) -> list[tuple[str, str]]:
    host = urlparse(page_url).netloc
    return [(t, u) for t, u in liens if _ressemble_a_une_offre(u, host)]


async def _offres_de_la_recherche(url: str) -> list[tuple[str, str]]:
    """Offres de la page de recherche : HTML reçu, sinon après rendu JavaScript. Vide en cas d'échec."""
    try:
        statiques = _seulement_les_offres(_liens(await fetch_html(url), url, offres=True), url)
    except Exception as exc:
        logger.warning("Page de recherche illisible %s : %s", url, exc)
        statiques = []
    if statiques:
        return statiques
    return _seulement_les_offres(await _liens_apres_javascript(url), url)


async def scrape_generic_listing(
    list_url: str,
    fetch_insights: bool = True,
    garder: Callable[[str], bool] | None = None,
    offres: bool = False,
    url_recherche: str | None = None,
) -> list[ScrapedArticle]:
    """`garder` : filtre de titre de la source, appliqué avant d'ouvrir le lien.

    `offres` : site carrières (« recrutement » et « interne »). Les liens d'offre courts sont gardés, et si le
    HTML reçu n'en contient aucun (liste chargée en JavaScript, SuccessFactors…), la page est rendue dans Chromium.
    `url_recherche` : page de recherche des offres, lue si l'URL de la source n'en donne aucune même rendue
    (accueil carrières qui ne liste que des rubriques).
    """
    try:
        html = await fetch_html(list_url)
    except Exception:
        # Page carrières en erreur (404, 403…) : sa page de recherche peut encore donner les offres.
        trouvees = await _offres_de_la_recherche(url_recherche) if offres and url_recherche else []
        if not trouvees:
            raise
        html, liens = "", trouvees
    else:
        liens = _liens(html, list_url, offres)
    if html and offres and not _seulement_les_offres(liens, list_url):
        # Après rendu, seules les offres : les rubriques (`/go/young-professionals/…`) ne donneraient pas de fiche.
        trouvees = _seulement_les_offres(await _liens_apres_javascript(list_url), list_url)
        if not trouvees and url_recherche:
            trouvees = await _offres_de_la_recherche(url_recherche)
        if trouvees:
            liens = trouvees

    seen: set[str] = set()
    articles: list[ScrapedArticle] = []
    for title, url in liens:
        if garder and not garder(title):
            continue

        url = canonical_article_url(url)
        if url in seen:
            continue

        seen.add(url)
        insights, publiee_le = (await fetch_article_details(url)) if fetch_insights else (None, None)

        articles.append(ScrapedArticle(title=title[:500], url=url, insights=insights, published_at=publiee_le))

    return articles
