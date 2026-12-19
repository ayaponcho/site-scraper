import asyncio

import pytest
from fastapi import HTTPException

from app.scrapers import generic
from app.sources_manuelles import SQL_PAS_MANUELLE, domaine_manuel, refuser_si_manuelle

OFFRE = "https://www.collective.work/jobs/fr/senior-it-project-program-manager-bilingue-tocp"


def test_domaine_manuel_sous_domaines_compris():
    assert domaine_manuel(OFFRE) == "collective.work"
    assert domaine_manuel("https://collective.work/") == "collective.work"
    assert domaine_manuel("https://notcollective.work/") is None
    assert domaine_manuel("https://collective.work.example.com/") is None
    assert domaine_manuel("https://careers.danone.com/") is None


def test_refus_sans_requete(monkeypatch):
    class Interdit:
        def __init__(self, *a, **k):
            raise AssertionError("aucune requête vers collective.work")

    monkeypatch.setattr(generic.httpx, "AsyncClient", Interdit)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(generic.fetch_html(OFFRE))
    assert exc.value.status_code == 409
    assert "extension Chrome" in exc.value.detail
    refuser_si_manuelle("https://careers.danone.com/")  # autre site : rien


def test_filtre_sql_echappe_le_point():
    assert "collective\\.work" in SQL_PAS_MANUELLE
