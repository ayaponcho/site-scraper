"""Source Email : créée avec ses adresses, jamais lue par URL."""
import asyncio
from contextlib import contextmanager

import psycopg2.errors
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import cron, frequence, service
from app.db_errors import raise_if_db_error
from app.schemas import SiteCreate

URL = "https://exemple.com/#jobs@exemple.com"
SITE = {"id": 7, "name": "Alertes", "url": URL, "scraper_type": "email", "alert_email": "jobs@exemple.com", "keywords": []}


def test_adresse_obligatoire_a_la_creation():
    site = SiteCreate(name="Alertes", url=URL, scraper_type="email", alert_email="Jobs@Exemple.com")
    assert site.alert_email == "jobs@exemple.com"
    assert str(site.url) == URL
    for vide in (None, "", " , "):
        with pytest.raises(ValidationError, match="Au moins une adresse"):
            SiteCreate(name="Alertes", url=URL, scraper_type="email", alert_email=vide)


@pytest.mark.parametrize(
    "actuel, champs",
    [(SITE, {"alert_email": ""}), ({**SITE, "scraper_type": "generic", "alert_email": None}, {"scraper_type": "email"})],
)
def test_adresse_obligatoire_a_la_modification(monkeypatch, actuel, champs):
    monkeypatch.setattr(service, "get_site", lambda _id: actuel)
    with pytest.raises(ValueError, match="Au moins une adresse"):
        service.update_site(7, champs)


def test_jamais_lue_par_url(monkeypatch):
    async def interdit(*_a, **_k):
        raise AssertionError("ne doit pas lire l'URL")

    monkeypatch.setattr(service, "get_site", lambda _id: SITE)
    monkeypatch.setattr(service, "_scrape_site_listing", interdit)
    with pytest.raises(HTTPException) as erreur:
        asyncio.run(service.scrape_site(7))
    assert erreur.value.status_code == 409


def test_exclue_de_tous_les_passages(monkeypatch):
    requetes = []

    class Curseur:
        def execute(self, sql, _params=None):
            requetes.append(sql)

        def fetchall(self):
            return []

    @contextmanager
    def db():
        yield Curseur()

    for module in (cron, frequence, service):
        monkeypatch.setattr(module, "db_cursor", db)
    cron._choisir()
    frequence._sources()
    asyncio.run(service.scrape_all_enabled())
    assert len(requetes) == 3
    assert all("s.scraper_type <> 'email'" in sql for sql in requetes)


def test_url_deja_prise():
    with pytest.raises(HTTPException) as erreur:
        raise_if_db_error(psycopg2.errors.UniqueViolation("duplicate key"))
    assert erreur.value.status_code == 409
