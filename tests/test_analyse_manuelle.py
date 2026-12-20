"""Analyse « manuel » : hors des passages automatiques, levée par un scrape réussi."""

import asyncio
from pathlib import Path

import pytest

from app import analyse_manuelle, cron, frequence, service, source_refusee


def test_passages_automatiques_sans_les_sources_en_manuel():
    import inspect

    assert "{SQL_PAS_EN_MANUEL}" in inspect.getsource(cron._choisir)
    assert "{SQL_PAS_EN_MANUEL}" in inspect.getsource(cron.etat)
    assert "{SQL_PAS_EN_MANUEL}" in inspect.getsource(frequence._sources)


def test_scrape_reussi_leve_le_manuel(monkeypatch):
    leves: list[int] = []
    site = {"id": 7, "url": "https://www.linkedin.com/posts/camille_offre-activity-1", "scraper_type": "generic",
            "keywords": ["recrutement", "linkedin"], "title_filter": None, "search_url": None, "refused_at": None,
            "manual_reason": "Lien sans le texte du post"}

    async def lister(_site, fetch_insights):
        return []

    async def rien(*_a):
        return 0

    monkeypatch.setattr(service, "get_site", lambda _id: site)
    monkeypatch.setattr(service, "_scrape_site_listing", lister)
    monkeypatch.setattr(service, "_add_linked_sources", rien)
    monkeypatch.setattr(service, "enregistrer_articles", lambda _id, _a: (0, 0))
    monkeypatch.setattr(source_refusee, "noter", lambda *_a, **_k: None)
    monkeypatch.setattr(analyse_manuelle, "lever", leves.append)
    asyncio.run(service.scrape_site(7))
    assert leves == [7]


def test_migration_identique_au_code():
    sql = Path(__file__).resolve().parents[2] / "backend" / "migrations" / "20261220_scraper_sites_manual_reason.sql"
    if not sql.exists():
        pytest.skip("dépôt backend absent")
    sans = lambda t: " ".join(l for l in t.split("\n") if not l.startswith("--") and "COMMENT" not in l).split()
    attendu = analyse_manuelle.COLONNE_SQL.split()
    assert sans(sql.read_text("utf-8"))[: len(attendu)] == attendu
