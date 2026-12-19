"""Suppression des articles d'une source : une sélection, ou tous."""
import os

import psycopg2
import pytest
from fastapi.testclient import TestClient

from app import service
from app.config import settings
from app.routes import sites

TEST_DB = os.environ.get("TEST_DATABASE_URL", "")
avec_base = pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL absent")


@pytest.fixture
def base(monkeypatch):
    monkeypatch.setattr(settings, "database_url", TEST_DB)
    conn = psycopg2.connect(TEST_DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT to_regclass('public.linkedin_auth_users')")
    assert cur.fetchone()[0] is None, "TEST_DATABASE_URL doit désigner une base vide"
    cur.execute("DROP TABLE IF EXISTS scraper_cron_essais, scraper_cron, scraper_articles, scraper_sites")
    cur.execute("CREATE TABLE scraper_articles (id SERIAL PRIMARY KEY, site_id INT, title TEXT)")
    cur.execute(
        "INSERT INTO scraper_articles (id, site_id, title) VALUES (1, 9, 'a'), (2, 9, 'b'), (3, 9, 'c'), (4, 8, 'autre')"
    )
    yield cur
    conn.close()


def _restants(cur):
    cur.execute("SELECT id FROM scraper_articles ORDER BY id")
    return [r[0] for r in cur.fetchall()]


@avec_base
def test_supprime_la_selection_sans_toucher_une_autre_source(base):
    assert service.supprimer_articles(9, [1, 3, 4]) == 2
    assert _restants(base) == [2, 4]


@avec_base
def test_supprime_tous_les_articles_de_la_source(base):
    assert service.supprimer_articles(9, None) == 3
    assert _restants(base) == [4]


@avec_base
def test_selection_vide_ne_supprime_rien(base):
    assert service.supprimer_articles(9, []) == 0
    assert _restants(base) == [1, 2, 3, 4]


def _client(monkeypatch, appels):
    from fastapi import FastAPI

    monkeypatch.setattr(service, "get_site", lambda site_id: {"id": site_id})
    monkeypatch.setattr(service, "supprimer_articles", lambda site_id, ids: appels.append((site_id, ids)) or 2)
    app = FastAPI()
    app.include_router(sites.router, prefix="/v1")
    return TestClient(app)


def test_route_selection_et_tout(monkeypatch):
    appels = []
    client = _client(monkeypatch, appels)
    assert client.post("/v1/sites/9/delete-articles", json={"article_ids": [1, 2]}).json() == {"supprimes": 2}
    assert client.post("/v1/sites/9/delete-articles", json={"tous": True}).json() == {"supprimes": 2}
    assert appels == [(9, [1, 2]), (9, None)]


def test_route_refuse_une_demande_sans_cible(monkeypatch):
    appels = []
    client = _client(monkeypatch, appels)
    assert client.post("/v1/sites/9/delete-articles", json={}).status_code == 400
    assert appels == []
