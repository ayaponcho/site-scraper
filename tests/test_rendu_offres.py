"""Site carrières dont la liste d'offres est chargée en JavaScript (SuccessFactors, Engie) : rendu Chromium."""

import asyncio

from app import service
from app.scrapers import generic, render

LISTE = "https://jobs.engie.example/search/?q="
ACCUEIL = "https://jobs.engie.example/"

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

    async def lister(url, fetch_insights=True, garder=None, offres=False, url_recherche=None):
        appels.append((offres, url_recherche))
        return []

    monkeypatch.setattr(service, "scrape_generic_listing", lister)
    base = {"scraper_type": "generic", "url": ACCUEIL, "title_filter": None, "search_url": LISTE}
    asyncio.run(service._scrape_site_listing({**base, "keywords": ["recrutement", "interne"]}, False))
    asyncio.run(service._scrape_site_listing({**base, "keywords": ["data"]}, False))
    assert appels == [(True, LISTE), (False, None)]


def test_url_de_recherche_lue_en_premier(monkeypatch):
    lues: list[str] = []
    rendus: list[str] = []

    async def fetch(url, guard=None):
        lues.append(url)
        return STATIQUE

    async def rendre(url):
        rendus.append(url)
        return RENDU if url == LISTE else STATIQUE

    async def publique(url):
        return True

    monkeypatch.setattr(generic, "fetch_html", fetch)
    monkeypatch.setattr(render, "render_html", rendre)
    monkeypatch.setattr(render, "is_public_url", publique)
    articles = asyncio.run(
        generic.scrape_generic_listing(ACCUEIL, fetch_insights=False, offres=True, url_recherche=LISTE)
    )
    # La recherche donne les offres : l'accueil n'est jamais appelé.
    assert lues == [LISTE]
    assert rendus == [LISTE]
    assert [a.title for a in articles] == ["Bauingenieur/in Wasserbau (m/w/d)", "Market Analyst - Madrid"]


def test_recherche_sans_offre_lit_l_accueil(monkeypatch):
    lues: list[str] = []
    danone = "https://careers.danone.example/fr-global/jobs.html"

    async def fetch(url, guard=None):
        lues.append(url)
        return DANONE if url == danone else STATIQUE

    async def rendre(url):
        return STATIQUE

    async def publique(url):
        return True

    monkeypatch.setattr(generic, "fetch_html", fetch)
    monkeypatch.setattr(render, "render_html", rendre)
    monkeypatch.setattr(render, "is_public_url", publique)
    articles = asyncio.run(generic.scrape_generic_listing(danone, fetch_insights=False, offres=True, url_recherche=LISTE))
    assert lues == [LISTE, danone]
    assert [a.title for a in articles] == ["Cooler Admin - Lagos", "Documentation Officer"]


def test_recherche_vide_garde_les_rubriques(monkeypatch):
    _brancher(monkeypatch, STATIQUE, rendu=STATIQUE)
    articles = asyncio.run(
        generic.scrape_generic_listing(ACCUEIL, fetch_insights=False, offres=True, url_recherche=LISTE)
    )
    assert [a.title for a in articles] == ["Young professionals", "Data / Digital & IT"]


def test_validation_url_de_recherche():
    import pytest
    from app.schemas import SiteUpdate

    assert SiteUpdate(search_url="  https://jobs.engie.com/search/?q=  ").search_url == "https://jobs.engie.com/search/?q="
    assert SiteUpdate(search_url="").search_url == ""
    assert SiteUpdate().search_url is None
    with pytest.raises(ValueError):
        SiteUpdate(search_url="jobs.engie.com/search")


def test_creation_avec_url_de_recherche():
    import pytest
    from app.schemas import SiteCreate

    base = {"name": "Engie", "url": "https://jobs.engie.com/"}
    assert SiteCreate(**base, search_url=" https://jobs.engie.com/search/?q= ").search_url == "https://jobs.engie.com/search/?q="
    assert SiteCreate(**base, search_url="").search_url is None
    assert SiteCreate(**base).search_url is None
    with pytest.raises(ValueError):
        SiteCreate(**base, search_url="pas une url")


def test_create_site_ecrit_la_colonne(monkeypatch):
    requetes = []

    class Curseur:
        def execute(self, sql, valeurs=None):
            requetes.append((sql, valeurs))

        def fetchone(self):
            return {"id": 1, "name": "Engie", "url": "https://jobs.engie.com/", "scraper_type": "generic",
                    "enabled": True, "last_scraped_at": None, "created_at": None,
                    "search_url": "https://jobs.engie.com/search/?q="}

    class Contexte:
        def __enter__(self):
            return Curseur()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(service, "db_cursor", lambda: Contexte())
    site = service.create_site("Engie", "https://jobs.engie.com/", "generic", True,
                               search_url="https://jobs.engie.com/search/?q=")
    sql, valeurs = requetes[0]
    assert "search_url" in sql and "https://jobs.engie.com/search/?q=" in valeurs
    assert site["search_url"] == "https://jobs.engie.com/search/?q="


def test_page_carrieres_en_erreur_lit_l_url_de_recherche(monkeypatch):
    from fastapi import HTTPException

    async def fetch(url, guard=None):
        if url == ACCUEIL:
            raise HTTPException(status_code=502, detail="Page introuvable (404)")
        return RENDU

    monkeypatch.setattr(generic, "fetch_html", fetch)
    articles = asyncio.run(
        generic.scrape_generic_listing(ACCUEIL, fetch_insights=False, offres=True, url_recherche=LISTE)
    )
    assert [a.title for a in articles] == ["Bauingenieur/in Wasserbau (m/w/d)", "Market Analyst - Madrid"]


def test_page_carrieres_en_erreur_sans_secours_garde_l_erreur(monkeypatch):
    import pytest
    from fastapi import HTTPException

    async def fetch(url, guard=None):
        raise HTTPException(status_code=502, detail="Page introuvable (404)")

    _brancher(monkeypatch, STATIQUE, rendu=STATIQUE)
    monkeypatch.setattr(generic, "fetch_html", fetch)
    with pytest.raises(HTTPException):
        asyncio.run(generic.scrape_generic_listing(ACCUEIL, fetch_insights=False, offres=True, url_recherche=LISTE))
    with pytest.raises(HTTPException):
        asyncio.run(generic.scrape_generic_listing(ACCUEIL, fetch_insights=False, offres=False))
