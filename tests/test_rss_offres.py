import asyncio

from app import service
from app.scrapers import rss
from app.scrapers.base import ScrapedArticle

FLUX = """<?xml version="1.0"?><rss version="2.0"><channel><title>ENGIE</title>
<item><title>Data Scientist (F/H)- Stage - Lyon (Lyon, FR, 69004)</title><link>https://jobs.engie.example/job/1/</link></item>
<item><title>Health and Safety, Sr Advisor (HOUSTON, US, 77056)</title><link>https://jobs.engie.example/job/2/</link></item>
<item><title>Full Stack Developer .NET/Angular (Bucuresti, RO, 10145)</title><link>https://jobs.engie.example/job/3/</link></item>
</channel></rss>"""


class Reponse:
    content = FLUX.encode()

    def raise_for_status(self):
        return None


class Client:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return None

    async def get(self, url):
        return Reponse()


def test_flux_sans_filtre_garde_toutes_les_entrees(monkeypatch):
    monkeypatch.setattr(rss.httpx, "AsyncClient", Client)
    articles = asyncio.run(rss.scrape_rss_feed("https://jobs.engie.example/services/rss/job/", [], sans_filtre=True))
    assert len(articles) == 3


def test_flux_ordinaire_filtre_toujours_par_mots_cles(monkeypatch):
    monkeypatch.setattr(rss.httpx, "AsyncClient", Client)
    articles = asyncio.run(rss.scrape_rss_feed("https://jobs.engie.example/services/rss/job/", ["data"]))
    assert [a.title for a in articles] == ["Data Scientist (F/H)- Stage - Lyon (Lyon, FR, 69004)"]


def test_page_carrieres_en_rss_mots_cles_etiquettes_et_filtre_de_titre(monkeypatch):
    appels = []

    async def flux(url, keywords, keywords_mode="any", sans_filtre=False):
        appels.append((keywords, sans_filtre))
        return [
            ScrapedArticle(title="Data Scientist (F/H)", url="https://e.example/1"),
            ScrapedArticle(title="Health and Safety Advisor", url="https://e.example/2"),
            ScrapedArticle(title="Full Stack Developer .NET", url="https://e.example/3"),
        ]

    monkeypatch.setattr(service, "scrape_rss_feed", flux)
    site = {
        "scraper_type": "rss",
        "url": "https://jobs.engie.example/services/rss/job/?keywords=data",
        "keywords": ["recrutement", "interne", "cac40"],
        "title_filter": ["data", "developer"],
    }
    articles = asyncio.run(service._scrape_site_listing(site, fetch_insights=True))
    assert appels == [([], True)]
    assert [a.title for a in articles] == ["Data Scientist (F/H)", "Full Stack Developer .NET"]
