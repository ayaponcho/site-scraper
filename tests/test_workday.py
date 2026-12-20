"""Sites carrières Workday : offres lues par l'API JSON, filtres de l'URL compris, 429 réessayé."""

import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException

from app import service
from app.scrapers import workday

AIRBUS = (
    "https://ag.wd3.myworkdayjobs.com/fr-FR/Airbus?locationCountry=54c5"
    "&jobFamilyGroup=f581a&jobFamilyGroup=f581b&q=data"
)


def test_lire_url():
    cible = workday.lire_url(AIRBUS)
    assert cible["api"] == "https://ag.wd3.myworkdayjobs.com/wday/cxs/ag/Airbus/jobs"
    assert cible["pages"] == "https://ag.wd3.myworkdayjobs.com/fr-FR/Airbus"
    assert cible["filtres"] == {"locationCountry": ["54c5"], "jobFamilyGroup": ["f581a", "f581b"]}
    assert cible["texte"] == "data"
    sans_langue = workday.lire_url("https://acme.wd1.myworkdayjobs.com/External")
    assert sans_langue["pages"] == "https://acme.wd1.myworkdayjobs.com/External"
    assert sans_langue["api"].endswith("/wday/cxs/acme/External/jobs")


def test_est_workday():
    assert workday.est_workday(AIRBUS)
    assert not workday.est_workday("https://myworkdayjobs.com.example.org/x")
    assert not workday.est_workday(None)


def _brancher(monkeypatch, repondre):
    corps: list[dict] = []
    vrai_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        corps.append(json.loads(request.content))
        return repondre(len(corps), corps[-1])

    monkeypatch.setattr(workday.httpx, "AsyncClient", lambda **k: vrai_client(transport=httpx.MockTransport(handler)))

    async def sans_pause(_s):
        return None

    monkeypatch.setattr(workday.asyncio, "sleep", sans_pause)
    return corps


def _offre(i: int) -> dict:
    return {"title": f"Data engineer {i}" if i % 2 else f"Mécanicien {i}", "externalPath": f"/job/Toulouse/Offre_{i}"}


def test_pages_jusqu_au_total_donne_par_la_premiere(monkeypatch):
    def repondre(n, corps):
        debut = corps["offset"]
        offres = [_offre(i) for i in range(debut, min(debut + 20, 45))]
        # Comme Workday : le total n'est donné qu'avec la première page.
        return httpx.Response(200, json={"total": 45 if debut == 0 else 0, "jobPostings": offres})

    corps = _brancher(monkeypatch, repondre)
    articles = asyncio.run(workday.scrape_workday_listing(AIRBUS, garder=lambda t: "data" in t.lower()))
    assert [c["offset"] for c in corps] == [0, 20, 40]
    assert corps[0]["appliedFacets"]["jobFamilyGroup"] == ["f581a", "f581b"]
    assert corps[0]["searchText"] == "data"
    assert len(articles) == 22
    assert articles[0].url == "https://ag.wd3.myworkdayjobs.com/fr-FR/Airbus/job/Toulouse/Offre_1"


def test_429_reessaye_puis_lit(monkeypatch):
    def repondre(n, corps):
        if n == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        return httpx.Response(200, json={"total": 1, "jobPostings": [_offre(1)]})

    corps = _brancher(monkeypatch, repondre)
    articles = asyncio.run(workday.scrape_workday_listing(AIRBUS))
    assert len(corps) == 2 and len(articles) == 1


def test_429_persistant_donne_l_erreur_http(monkeypatch):
    _brancher(monkeypatch, lambda n, c: httpx.Response(429))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(workday.scrape_workday_listing(AIRBUS))
    assert "429" in exc.value.detail


def test_service_passe_par_workday(monkeypatch):
    appels = []

    async def lister(url, garder=None):
        appels.append(url)
        return []

    async def generique(*a, **k):
        raise AssertionError("pas de lecture HTML pour Workday")

    monkeypatch.setattr(service, "scrape_workday_listing", lister)
    monkeypatch.setattr(service, "scrape_generic_listing", generique)
    site = {"scraper_type": "generic", "url": AIRBUS, "title_filter": None, "keywords": ["recrutement", "interne"]}
    asyncio.run(service._scrape_site_listing(site, False))
    recherche = "https://ag.wd3.myworkdayjobs.com/en-US/Airbus?jobFamilyGroup=x"
    asyncio.run(service._scrape_site_listing({**site, "url": "https://www.airbus.com/careers", "search_url": recherche}, False))
    assert appels == [AIRBUS, recherche]
