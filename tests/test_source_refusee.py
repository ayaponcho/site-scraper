"""Source refusée (403) : plus de relance, sauf par l'URL de recherche des offres."""

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from app import service, source_refusee
from app.scrape_errors import raise_http_for_scrape_error

ACCUEIL = "https://corporate.arcelormittal.example/careers"
RECHERCHE = "https://emfg.fa.em4.oraclecloud.example/hcmUI/CandidateExperience/en/sites/CX_4001/jobs"


def _erreur_http(status: int) -> HTTPException:
    requete = httpx.Request("GET", ACCUEIL)
    erreur = httpx.HTTPStatusError("refus", request=requete, response=httpx.Response(status, request=requete))
    try:
        raise_http_for_scrape_error(erreur)
    except HTTPException as exc:
        return exc
    raise AssertionError("HTTPException attendue")


def test_refus_reconnu_apres_conversion():
    assert source_refusee.est_un_refus(_erreur_http(403))
    assert not source_refusee.est_un_refus(_erreur_http(404))
    assert not source_refusee.est_un_refus(_erreur_http(429))
    assert not source_refusee.est_un_refus(RuntimeError("autre"))


def test_refusee_sans_url_de_recherche_bloque_sans_appel():
    with pytest.raises(HTTPException) as exc:
        source_refusee.refuser_si_bloquee({"url": ACCUEIL, "refused_at": "2026-12-20", "search_url": None})
    assert exc.value.status_code == 409
    assert "URL de recherche des offres" in exc.value.detail
    source_refusee.refuser_si_bloquee({"url": ACCUEIL, "refused_at": "2026-12-20", "search_url": RECHERCHE})
    source_refusee.refuser_si_bloquee({"url": ACCUEIL, "refused_at": None, "search_url": None})


def _site(**champs) -> dict:
    return {"id": 96, "url": ACCUEIL, "scraper_type": "generic", "keywords": ["recrutement", "interne"],
            "title_filter": None, "search_url": None, "refused_at": None, **champs}


def _brancher(monkeypatch, site: dict, lister):
    notes: list[bool] = []
    monkeypatch.setattr(service, "get_site", lambda _id: site)
    monkeypatch.setattr(service, "_scrape_site_listing", lister)
    monkeypatch.setattr(source_refusee, "noter", lambda _id, refusee: notes.append(refusee))
    monkeypatch.setattr(service, "enregistrer_articles", lambda _id, articles: (0, 0))

    async def relire(_id):
        return None

    async def liees(_site, _articles):
        return 0

    monkeypatch.setattr(service, "_relire_offres", relire)
    monkeypatch.setattr(service, "_add_linked_sources", liees)
    return notes


def test_403_marque_la_source_refusee(monkeypatch):
    async def lister(site, fetch_insights):
        raise _erreur_http(403)

    notes = _brancher(monkeypatch, _site(), lister)
    with pytest.raises(HTTPException):
        asyncio.run(service.scrape_site(96))
    assert notes == [True]


def test_autre_erreur_ne_marque_pas(monkeypatch):
    async def lister(site, fetch_insights):
        raise _erreur_http(429)

    notes = _brancher(monkeypatch, _site(), lister)
    with pytest.raises(HTTPException):
        asyncio.run(service.scrape_site(96))
    assert notes == []


def test_refusee_sans_recherche_ne_scrape_pas(monkeypatch):
    async def lister(site, fetch_insights):
        raise AssertionError("aucun appel au site")

    _brancher(monkeypatch, _site(refused_at="2026-12-20"), lister)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(service.scrape_site(96))
    assert exc.value.status_code == 409


def test_scrape_reussi_par_la_recherche_leve_le_refus(monkeypatch):
    async def lister(site, fetch_insights):
        return []

    notes = _brancher(monkeypatch, _site(refused_at="2026-12-20", search_url=RECHERCHE), lister)
    asyncio.run(service.scrape_site(96))
    assert notes == [False]


def test_nouvelle_url_de_recherche_leve_le_refus(monkeypatch):
    requetes = []

    class Curseur:
        def execute(self, sql, valeurs=None):
            requetes.append((sql, valeurs))

        def fetchone(self):
            return {"id": 96}

    class Contexte:
        def __enter__(self):
            return Curseur()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(service, "db_cursor", lambda: Contexte())
    monkeypatch.setattr(service, "get_site", lambda _id: _site(refused_at="2026-12-20"))
    service.update_site(96, {"search_url": RECHERCHE})
    sql, valeurs = requetes[-1]
    assert "refused_at = %(refused_at)s" in sql and valeurs["refused_at"] is None

    requetes.clear()
    monkeypatch.setattr(service, "get_site", lambda _id: _site(refused_at="2026-12-20", search_url=RECHERCHE))
    service.update_site(96, {"search_url": RECHERCHE, "name": "ArcelorMittal"})
    sql, _ = requetes[-1]
    assert "refused_at" not in sql


def test_migration_identique_au_code():
    sql = Path(__file__).resolve().parents[2] / "backend" / "migrations" / "20261220_scraper_sites_refused_at.sql"
    if not sql.exists():
        pytest.skip("dépôt backend absent")
    sans_commentaires = lambda t: " ".join(l for l in t.split("\n") if not l.startswith("--") and "COMMENT" not in l).split()
    attendu = source_refusee.COLONNE_SQL.split()
    assert sans_commentaires(sql.read_text("utf-8"))[: len(attendu)] == attendu
