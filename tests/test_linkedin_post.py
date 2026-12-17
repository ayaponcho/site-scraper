import asyncio
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from app import service
from app.scrapers import linkedin_post
from app.scrapers.linkedin_post import is_linkedin_post, parse_linkedin_post

URL = "https://www.linkedin.com/posts/camille-exemple_developpeur-share-1-abcd"
HTML = (Path(__file__).parent / "fixtures" / "linkedin_post.html").read_text(encoding="utf8")
CONNEXION = (
    '<title>LinkedIn Login</title><meta property="og:title" content="LinkedIn Login">'
    '<meta property="og:description" content="Connectez-vous">'
    '<meta property="og:url" content="https://www.linkedin.com/login">'
)


@pytest.mark.parametrize(
    "url, attendu",
    [
        (URL, True),
        ("https://fr.linkedin.com/posts/x-1", True),
        ("https://linkedin.com/feed/update/urn:li:activity:1/", True),
        ("https://www.linkedin.com/feed/update/urn%3Ali%3Aactivity%3A1", True),
        ("https://www.linkedin.com/posts/", False),
        ("https://www.linkedin.com/jobs/view/1", False),
        ("https://www.linkedin.com/in/x", False),
        ("https://fauxlinkedin.com/posts/x", False),
        ("https://linkedin.com.exemple.fr/posts/x", False),
        ("https://exemple.fr/?u=linkedin.com/posts/x", False),
    ],
)
def test_reconnait_un_post(url, attendu):
    assert is_linkedin_post(url) is attendu


def test_lit_titre_texte_et_date():
    article = parse_linkedin_post(HTML, URL)
    assert article.title == "Développeur senior Python & AWS | Collective.work | Camille Exemple"
    assert article.insights.startswith("[Mission freelance]\nBonjour à tous !")
    assert article.published_at == datetime(2026, 12, 14, 22, 20, 27, 601000, tzinfo=timezone.utc)
    assert article.url == URL


@pytest.mark.parametrize("script", ["", "pas du json", "[1, null]", '{"@graph": null}'])
def test_sans_donnees_structurees_utilise_les_balises_og(script):
    debut, reste = HTML.split('<script type="application/ld+json">')
    html = f'{debut}<script type="application/ld+json">{script}</script>{reste.split("</script>")[1]}'
    article = parse_linkedin_post(html, URL)
    assert article.insights == "[Mission freelance] Bonjour à tous !"
    assert article.published_at is None


@pytest.mark.parametrize("html", ["", CONNEXION])
def test_page_de_connexion_est_une_erreur(html):
    with pytest.raises(HTTPException) as err:
        parse_linkedin_post(html, URL)
    assert err.value.status_code == 502
    assert "demande une connexion" in err.value.detail


@pytest.mark.parametrize("code", [403, 429, 999])
def test_refus_de_linkedin(monkeypatch, code):
    requete = httpx.Request("GET", URL)

    async def refuse(url, guard=None):
        cause = httpx.HTTPStatusError("refus", request=requete, response=httpx.Response(code, request=requete))
        raise HTTPException(status_code=502, detail="générique") from cause

    monkeypatch.setattr(linkedin_post, "fetch_html", refuse)
    with pytest.raises(HTTPException) as err:
        asyncio.run(linkedin_post.scrape_linkedin_post(URL))
    assert f"({code})" in err.value.detail


@pytest.mark.parametrize(
    "type_, url, attendu",
    [
        ("generic", URL, "linkedin"),
        ("generic", "https://exemple.fr/blog", "generic"),
        ("generic", "https://www.gartner.com/en/insights", "gartner"),
        ("gartner", "https://exemple.fr", "gartner"),
        ("rss", "https://exemple.fr/feed", "rss"),
    ],
)
def test_aiguillage(monkeypatch, type_, url, attendu):
    for nom, fonction in {
        "linkedin": "scrape_linkedin_post",
        "generic": "scrape_generic_listing",
        "gartner": "scrape_gartner_listing",
        "rss": "scrape_rss_feed",
    }.items():

        async def faux(*_args, _nom=nom, **_kwargs):
            return _nom

        monkeypatch.setattr(service, fonction, faux)
    site = {"scraper_type": type_, "url": url, "keywords": ["x"]}
    assert asyncio.run(service._scrape_site_listing(site, fetch_insights=True)) == attendu


def test_un_refus_ne_marque_pas_la_source_traitee(monkeypatch):
    ecritures = []

    async def connexion(url, guard=None):
        return CONNEXION

    monkeypatch.setattr(linkedin_post, "fetch_html", connexion)
    monkeypatch.setattr(service, "get_site", lambda _id: {"scraper_type": "generic", "url": URL})
    monkeypatch.setattr(service, "enregistrer_articles", lambda *a: ecritures.append(a) or (0, 0))
    with pytest.raises(HTTPException):
        asyncio.run(service.scrape_site(1))
    assert ecritures == []
