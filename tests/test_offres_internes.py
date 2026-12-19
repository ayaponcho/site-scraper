"""Site carrières (« recrutement » + « interne ») : ses offres se relisent au scrape. Titre d'une page d'offre."""
import asyncio
import json
import os

import psycopg2
import pytest
from bs4 import BeautifulSoup

from app import service
from app.config import settings
from app.scrapers.analyze import _extract_title

TEST_DB = os.environ.get("TEST_DATABASE_URL", "")
avec_base = pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL absent")


def _titre(html: str) -> str | None:
    return _extract_title(BeautifulSoup(html, "lxml"), None)[0]


def test_page_d_offre_le_h1_de_l_intitule_pas_celui_de_la_famille():
    html = """<html><head><title>CDI - IT&amp;DATA Engineer (H/F)</title>
      <meta property="og:title" content="CDI - IT&amp;DATA Engineer (H/F)"></head>
      <body><h1>Information Technology</h1><h1>CDI - IT&amp;DATA Engineer (H/F)</h1></body></html>"""
    assert _titre(html) == "CDI - IT&DATA Engineer (H/F)"


def test_un_seul_h1_reste_le_titre():
    html = """<html><head><meta property="og:title" content="Mon blog | Article"></head>
      <body><h1>Le vrai titre de l'article</h1></body></html>"""
    assert _titre(html) == "Le vrai titre de l'article"


@pytest.mark.parametrize(
    ("keywords", "attendu"),
    [(["cac40", "Recrutement", " interne "], True), (["recrutement"], False), ([], False)],
)
def test_offres_internes(keywords, attendu):
    assert service.est_offres_internes({"keywords": keywords}) is attendu


@pytest.fixture
def base(monkeypatch):
    monkeypatch.setattr(settings, "database_url", TEST_DB)
    conn = psycopg2.connect(TEST_DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT to_regclass('public.linkedin_auth_users')")
    assert cur.fetchone()[0] is None, "TEST_DATABASE_URL doit désigner une base vide"
    cur.execute("DROP TABLE IF EXISTS scraper_cron_essais, scraper_cron, scraper_articles, scraper_sites")
    cur.execute("CREATE TABLE scraper_sites (id SERIAL PRIMARY KEY, name TEXT)")
    cur.execute(
        """
        CREATE TABLE scraper_articles (
          id SERIAL PRIMARY KEY, site_id INT, title TEXT, analysis_json JSONB,
          scraped_at TIMESTAMPTZ DEFAULT now())
        """
    )
    relue = json.dumps({"http_status": 200, "sections": [{"type": "heading", "text": "About the job"}]})
    non_chargee = json.dumps({"http_status": 0, "sections": []})
    cur.execute(
        """
        INSERT INTO scraper_articles (id, site_id, title, analysis_json, scraped_at) VALUES
          (1, 9, 'jamais relue', NULL, '2026-12-01'),
          (2, 9, 'déjà relue', %s, '2026-12-02'),
          (3, 9, 'page non chargée', %s, '2026-12-03'),
          (4, 9, 'refusée', NULL, '2026-12-04'),
          (5, 8, 'autre source', NULL, '2026-12-05')
        """,
        (relue, non_chargee),
    )
    yield cur
    conn.close()


@avec_base
def test_relit_les_offres_jamais_chargees_sans_s_arreter_sur_un_echec(base, monkeypatch):
    relues = []

    async def analyze_article(article_id, *, persist, refetch):
        assert persist and refetch
        relues.append(article_id)
        if article_id == 4:
            raise ValueError("HTTP 403")
        return {"sections": [{"type": "paragraph", "text": "Mission"}] if article_id == 1 else []}

    monkeypatch.setattr(service, "analyze_article", analyze_article)
    bilan = asyncio.run(service._relire_offres(9))

    # Les plus récentes d'abord ; ni l'offre déjà relue, ni celle d'une autre source.
    assert relues == [4, 3, 1]
    assert bilan == {"relues": 2, "avec_texte": 1, "echecs": ["refusée : HTTP 403"]}
