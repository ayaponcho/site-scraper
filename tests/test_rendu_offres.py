"""Site carrières dont la liste d'offres est chargée en JavaScript (SuccessFactors, Engie) : rendu Chromium."""

import asyncio

from app import service
from app.scrapers import generic, render

LISTE = "https://jobs.engie.example/search/?q="

# HTML reçu sans JavaScript : seulement les rubriques.
STATIQUE = """<html><body>
<a href="/go/young-professionals-us/9421555/">Young professionals</a>
<a href="/go/data-digital-it-us/9412455/">Data / Digital &amp; IT</a>
</body></html>"""

# Après rendu : les rubriques et les offres, en lien court `/job/Titre/id`.
RENDU = """<html><body>
<a href="/go/young-professionals-us/9421555/">Young professionals</a>
<a href="/job/Bauingenieur-Wasserbau/68665-en_US">Bauingenieur/in Wasserbau (m/w/d)</a>
<a href="/job/Market-Analyst/28042-en_US?feedId=1">Market Analyst - Madrid</a>
<a href="https://ailleurs.example/job/Autre/1">Offre d'un autre site</a>
</body></html>"""

# Page carrières servie avec ses offres (Danone) : pas besoin de rendu.
DANONE = """<html><body>
<a href="/fr-global/jobs.html">Toutes les offres du site</a>
<a href="/fr-global/jobs/cooler-admin-41979-en-us.html">Cooler Admin - Lagos</a>
<a href="/fr-global/jobs/documentation-officer-40523-en-us.html">Documentation Officer</a>
</body></html>"""


def _brancher(monkeypatch, statique: str, rendu: str = RENDU):
    rendus: list[str] = []

    async def fetch(url, guard=None):
        return statique

    async def rendre(url):
        rendus.append(url)
        return rendu

    async def publique(url):
        return True

    monkeypatch.setattr(generic, "fetch_html", fetch)
    monkeypatch.setattr(render, "render_html", rendre)
    monkeypatch.setattr(render, "is_public_url", publique)
    return rendus


def _scraper(offres: bool, url: str = LISTE):
    return asyncio.run(generic.scrape_generic_listing(url, fetch_insights=False, offres=offres))


def test_site_carrieres_en_javascript_rendu_et_seules_les_offres(monkeypatch):
    rendus = _brancher(monkeypatch, STATIQUE)
    articles = _scraper(offres=True)
    assert rendus == [LISTE]
    assert [a.title for a in articles] == ["Bauingenieur/in Wasserbau (m/w/d)", "Market Analyst - Madrid"]
    assert articles[0].url == "https://jobs.engie.example/job/Bauingenieur-Wasserbau/68665-en_US"


def test_source_ordinaire_jamais_rendue(monkeypatch):
    rendus = _brancher(monkeypatch, STATIQUE)
    articles = _scraper(offres=False)
    assert rendus == []
    assert [a.title for a in articles] == ["Young professionals", "Data / Digital & IT"]


def test_offres_dans_le_html_pas_de_rendu(monkeypatch):
    rendus = _brancher(monkeypatch, DANONE)
    articles = _scraper(offres=True, url="https://careers.danone.example/fr-global/jobs.html")
    assert rendus == []
    assert [a.title for a in articles] == ["Cooler Admin - Lagos", "Documentation Officer"]


def test_rendu_sans_offre_garde_le_html_recu(monkeypatch):
    rendus = _brancher(monkeypatch, STATIQUE, rendu=STATIQUE)
    articles = _scraper(offres=True)
    assert rendus == [LISTE]
    assert [a.title for a in articles] == ["Young professionals", "Data / Digital & IT"]


def test_rendu_en_echec_garde_le_html_recu(monkeypatch):
    _brancher(monkeypatch, STATIQUE)

    async def casse(url):
        raise RuntimeError("chromium absent")

    monkeypatch.setattr(render, "render_html", casse)
    articles = _scraper(offres=True)
    assert [a.title for a in articles] == ["Young professionals", "Data / Digital & IT"]


def test_service_passe_offres_pour_un_site_carrieres(monkeypatch):
    appels = []

    async def lister(url, fetch_insights=True, garder=None, offres=False):
        appels.append(offres)
        return []

    monkeypatch.setattr(service, "scrape_generic_listing", lister)
    base = {"scraper_type": "generic", "url": LISTE, "title_filter": None}
    asyncio.run(service._scrape_site_listing({**base, "keywords": ["recrutement", "interne"]}, False))
    asyncio.run(service._scrape_site_listing({**base, "keywords": ["data"]}, False))
    assert appels == [True, False]
