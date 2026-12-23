"""Après le scrape d'un site carrières, le backend crée les fiches mission des offres relues."""
import asyncio

import httpx
import pytest

from app import fiches_mission
from app.config import settings


@pytest.fixture
def backend(monkeypatch):
    appels = []
    reponse = {"statut": 200, "corps": {"creees": 2, "existantes": 1}}

    def repondre(requete: httpx.Request) -> httpx.Response:
        appels.append(requete)
        return httpx.Response(reponse["statut"], json=reponse["corps"])

    vrai_client = httpx.AsyncClient

    def client(**kwargs):
        return vrai_client(transport=httpx.MockTransport(repondre), **kwargs)

    monkeypatch.setattr(fiches_mission.httpx, "AsyncClient", client)
    monkeypatch.setattr(settings, "backend_interne_url", "http://app:3000/")
    monkeypatch.setattr(settings, "linkedin_publish_cron_secret", "s3cret")
    return appels, reponse


def test_appelle_le_backend_avec_le_secret_et_rend_son_bilan(backend):
    appels, _ = backend

    bilan = asyncio.run(fiches_mission.creer_fiches(14))

    assert bilan == {"creees": 2, "existantes": 1}
    assert str(appels[0].url) == "http://app:3000/api/v2/tools/networking/internal/sites/14/fiches-offres"
    assert appels[0].headers["X-Cron-Secret"] == "s3cret"


def test_un_backend_en_erreur_ne_fait_pas_echouer_le_scrape(backend):
    _, reponse = backend
    reponse["statut"] = 500

    assert asyncio.run(fiches_mission.creer_fiches(14)) == {"erreur": "backend HTTP 500"}


@pytest.mark.parametrize("champ", ["backend_interne_url", "linkedin_publish_cron_secret"])
def test_sans_url_ni_secret_rien_n_est_appele(backend, monkeypatch, champ):
    appels, _ = backend
    monkeypatch.setattr(settings, champ, "")

    assert asyncio.run(fiches_mission.creer_fiches(14)) is None
    assert appels == []
