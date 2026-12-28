"""France Travail : URL de recherche → API, pagination, erreurs, et un seul passage automatique par jour."""
import asyncio
from datetime import datetime

import httpx
import pytest
from fastapi import HTTPException

from app import cron, frequence, service, source_refusee
from app.config import settings
from app.cron import MAURICE
from app.scrapers import france_travail as ft

URL = "https://candidat.francetravail.fr/offres/recherche?motsCles=data+engineer&lieux=75D,92D&offresPartenaires=true&rayon=10&tri=0"


def test_url_de_recherche_traduite():
    assert ft.parametres_api(URL) == {
        "motsCles": "data engineer", "departement": "75,92", "publieeDepuis": "3", "sort": "1",
    }
    base = "https://candidat.francetravail.fr/offres/recherche?"
    assert ft.parametres_api(base + "lieux=69123&rayon=20&emission=1&offresPartenaires=false") == {
        "commune": "69123", "distance": "20", "publieeDepuis": "1", "origineOffre": "1", "sort": "1",
    }
    assert ft.parametres_api(base + "motsCles=data&lieux=11R")["region"] == "11"
    assert ft.parametres_api(base + "motsCles=data&lieux=2AD")["departement"] == "2A"


@pytest.mark.parametrize("url", [
    "https://exemple.fr/offres/recherche?motsCles=data",
    "https://candidat.francetravail.fr/offres/recherche/detail/123ABCD",
    "https://candidat.francetravail.fr/offres/recherche",
    "https://candidat.francetravail.fr/offres/recherche?emission=1",
    "https://candidat.francetravail.fr/offres/recherche?motsCles=data&inconnu=1",
    "https://candidat.francetravail.fr/offres/recherche?motsCles=data&lieux=75D,11R",
    "https://candidat.francetravail.fr/offres/recherche?motsCles=data&lieux=XYZ",
])
def test_url_refusee(url):
    with pytest.raises(ValueError):
        ft.parametres_api(url)


def _offre(i):
    return {
        "id": f"20{i:04d}A", "intitule": f"Data engineer {i}" if i % 2 else f"Boulanger {i}",
        "description": "Mission complète.", "dateCreation": "2026-12-26T08:15:00.000Z",
        "entreprise": {"nom": "Exemple SA"}, "lieuTravail": {"libelle": "75 - PARIS"},
        "typeContratLibelle": "CDI", "salaire": {"libelle": "Annuel de 50000 Euros"},
    }


@pytest.fixture
def api(monkeypatch):
    """Branche un faux serveur ; rend les requêtes de recherche reçues."""
    monkeypatch.setattr(settings, "france_travail_client_id", "id")
    monkeypatch.setattr(settings, "france_travail_client_secret", "secret")
    vrai_client = httpx.AsyncClient

    async def sans_pause(_s):
        return None

    monkeypatch.setattr(ft.asyncio, "sleep", sans_pause)

    def brancher(repondre, token=None):
        recherches = []

        def handler(request):
            if str(request.url).startswith(ft.URL_TOKEN):
                corps = request.content.decode()
                assert request.url.params["realm"] == "/partenaire"
                assert "client_credentials" in corps and "api_offresdemploiv2" in corps
                return token or httpx.Response(200, json={"access_token": "jeton", "expires_in": 1499})
            assert request.headers["Authorization"] == "Bearer jeton"
            recherches.append(request.url.params)
            return repondre(len(recherches), request.url.params)

        monkeypatch.setattr(ft.httpx, "AsyncClient", lambda **k: vrai_client(transport=httpx.MockTransport(handler)))
        return recherches

    return brancher


def test_pages_et_contenu(api):
    def repondre(_n, params):
        debut, fin = map(int, params["range"].split("-"))
        offres = [_offre(i) for i in range(debut, min(fin + 1, 200))]
        return httpx.Response(206, json={"resultats": offres}, headers={"Content-Range": f"offres {debut}-{fin}/200"})

    recherches = api(repondre)
    articles = asyncio.run(ft.scrape_france_travail(URL, garder=lambda t: "Data" in t))
    assert [r["range"] for r in recherches] == ["0-149", "150-299"]
    assert len(articles) == 100
    assert articles[0].url == "https://candidat.francetravail.fr/offres/recherche/detail/200001A"
    assert "Société : Exemple SA" in articles[0].insights and articles[0].insights.endswith("Mission complète.")
    assert articles[0].published_at.isoformat() == "2026-12-26T08:15:00+00:00"


def test_aucune_offre(api):
    api(lambda n, p: httpx.Response(204))
    assert asyncio.run(ft.scrape_france_travail(URL)) == []


def test_429_reessaye(api):
    recherches = api(lambda n, p: httpx.Response(429) if n == 1 else httpx.Response(200, json={"resultats": [_offre(1)]}))
    assert len(asyncio.run(ft.scrape_france_travail(URL))) == 1
    assert len(recherches) == 2


def test_403_ne_classe_pas_la_source_refusee(api):
    api(lambda n, p: httpx.Response(403))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ft.scrape_france_travail(URL))
    assert "abonnée" in exc.value.detail
    assert not source_refusee.est_un_refus(exc.value)


def test_identifiants_refuses_ou_absents(api, monkeypatch):
    recherches = api(None, token=httpx.Response(400, json={"error_description": "Client authentication failed"}))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ft.scrape_france_travail(URL))
    assert "Client authentication failed" in exc.value.detail and not recherches
    monkeypatch.setattr(settings, "france_travail_client_secret", "")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ft.scrape_france_travail(URL))
    assert exc.value.status_code == 503


def test_service_passe_par_l_api(monkeypatch):
    appels = []

    async def lister(url, garder=None):
        appels.append((url, garder("Data engineer"), garder("Boulanger")))
        return []

    monkeypatch.setattr(ft, "scrape_france_travail", lister)
    site = {"scraper_type": "francetravail", "url": URL, "title_filter": ["data"], "keywords": []}
    asyncio.run(service._scrape_site_listing(site, False))
    assert appels == [(URL, True, False)]


def maurice(*args):
    return datetime(*args, tzinfo=MAURICE)


def test_un_seul_passage_par_jour():
    source = {"scraper_type": "francetravail", "keywords": [], "update_frequency": None,
              "created_at": maurice(2026, 12, 1), "last_scraped_at": maurice(2026, 12, 26, 6, 1),
              "creneau": maurice(2026, 12, 26, 6, 0), "debut": maurice(2026, 12, 26, 6, 0)}
    six_h = maurice(2026, 12, 27, 6, 0)
    assert frequence.a_scraper(source, maurice(2026, 12, 27, 5, 59)) is None
    assert frequence.a_scraper(source, six_h) == six_h
    # Lancée à 6 h, même en échec : plus rien avant demain, y compris si l'heure réglée change.
    lancee = {**source, "creneau": six_h, "debut": six_h}
    assert frequence.a_scraper(lancee, maurice(2026, 12, 27, 23, 59)) is None
    plus_tard = {**lancee, "update_frequency": {"mode": "quotidienne", "heure": "15:00"}}
    assert frequence.a_scraper(plus_tard, maurice(2026, 12, 27, 15, 1)) is None
    # Scrapée à la main à 5 h : le passage de 6 h est sauté.
    assert frequence.a_scraper({**source, "last_scraped_at": maurice(2026, 12, 27, 5, 0)}, six_h) is None
    # Service arrêté à 6 h : rattrapée au retour.
    assert frequence.a_scraper(source, maurice(2026, 12, 27, 8, 0)) == six_h


def test_creneau_deja_pris_par_un_autre_processus(monkeypatch):
    monkeypatch.setattr(frequence, "_noter", lambda *a: False)

    async def interdit(_id):
        raise AssertionError("ne doit pas scraper")

    monkeypatch.setattr(service, "scrape_site", interdit)
    asyncio.run(frequence._scraper({"id": 1, "url": URL}, maurice(2026, 12, 27, 6, 0)))


def test_passage_general_ignore_france_travail(monkeypatch):
    requetes = []

    class Curseur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=None):
            requetes.append(sql)

        def fetchall(self):
            return []

    monkeypatch.setattr(cron, "db_cursor", Curseur)
    cron._choisir()
    assert "s.scraper_type NOT IN ('francetravail', 'boamp')" in requetes[0]
