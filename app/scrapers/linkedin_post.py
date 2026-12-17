"""Lecture d'un post LinkedIn public, sans compte : un post = un article."""
import json
import re
from datetime import datetime
from urllib.parse import unquote, urlparse

import httpx
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from fastapi import HTTPException

from app.scrapers.base import ScrapedArticle
from app.scrapers.generic import fetch_html
from app.scrapers.linkedin_links import extract_post_links

POST_PATHS = ("/posts/", "/feed/update/")
# 999 : code maison de LinkedIn pour les requêtes automatisées.
REFUS = (401, 403, 429, 999)


def is_linkedin_post(url: str) -> bool:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return False
    path = unquote(parsed.path)
    return any(path.startswith(p) and len(path) > len(p) for p in POST_PATHS)


def _illisible(raison: str) -> HTTPException:
    return HTTPException(
        status_code=502,
        detail=f"Post LinkedIn non lu : {raison} La source reste à traiter.",
    )


def _json_ld_post(soup: BeautifulSoup) -> dict:
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.string or "", strict=False)
        except ValueError:
            continue
        if isinstance(data, dict):
            data = data.get("@graph", [data])
        for item in data if isinstance(data, list) else []:
            if isinstance(item, dict) and str(item.get("articleBody") or "").strip():
                return item
    return {}


def _meta(soup: BeautifulSoup, name: str) -> str:
    tag = soup.select_one(f'meta[property="{name}"]')
    return str(tag.get("content") or "").strip() if tag else ""


def _auteur(post: dict) -> dict[str, str] | None:
    """Personne seulement : une page entreprise n'est pas un contact."""
    brut = post.get("author")
    if not isinstance(brut, dict):
        return None
    nom = re.sub(r"\s+", " ", str(brut.get("name") or "")).strip()
    try:
        parsed = urlparse(str(brut.get("url") or "").strip())
        hote = (parsed.hostname or "").lower()
    except ValueError:
        return None
    profil = re.match(r"^/in/([^/]+)", parsed.path)
    if not nom or not profil or (hote != "linkedin.com" and not hote.endswith(".linkedin.com")):
        return None
    return {"name": nom[:200], "url": f"https://www.linkedin.com/in/{profil.group(1)}"}


def _parse_date(raw) -> datetime | None:
    try:
        return date_parser.isoparse(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


def parse_linkedin_post(html: str, url: str) -> ScrapedArticle:
    soup = BeautifulSoup(html, "lxml")
    post = _json_ld_post(soup)
    texte = str(post.get("articleBody") or "").strip()
    # La page de connexion a aussi des balises og : on les lit seulement si elles décrivent un post.
    og_post = is_linkedin_post(_meta(soup, "og:url"))
    if not texte and og_post:
        texte = _meta(soup, "og:description")
    if not texte:
        raise _illisible("LinkedIn demande une connexion, ou le post n'est plus public.")

    titre = (
        (_meta(soup, "og:title") if og_post else "")
        or str(post.get("headline") or "").strip()
        or texte.splitlines()[0]
    )
    return ScrapedArticle(
        title=re.sub(r"\s+", " ", titre)[:500],
        url=url,
        insights=texte,
        published_at=_parse_date(post.get("datePublished")),
        links=extract_post_links(html),
        author=_auteur(post),
    )


async def scrape_linkedin_post(url: str) -> list[ScrapedArticle]:
    try:
        html = await fetch_html(url)
    except HTTPException as exc:
        cause = exc.__cause__
        if isinstance(cause, httpx.HTTPStatusError) and cause.response.status_code in REFUS:
            raise _illisible(
                f"LinkedIn refuse la lecture automatique ({cause.response.status_code})."
            ) from exc
        raise
    return [parse_linkedin_post(html, url)]
