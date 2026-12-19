"""Filtre de titre des sources HTML (pages carrières) : seuls les liens d'offres IT sont gardés."""
import asyncio
import os

import psycopg2
import pytest

from app import filtre_titre, service
from app.config import settings
from app.filtre_titre import termes, titre_retenu
from app.scrapers import generic

FILTRE = termes("développeur, data, cloud, DevOps, cybersécurité, IT, SI")


@pytest.mark.parametrize(
    ("titre", "garde"),
    [
        ("Développeur logiciel WCS F/H Lyon", True),
        ("Developpeurs Java", True),  # sans accent, au pluriel
        ("CDI - IT&DATA Engineer (H/F)", True),  # « IT » et « data » collés à &
        ("Ingénieur Cloud & DevOps", True),
        ("Responsable cybersecurite", True),
        ("Chef de projet SI", True),
        ("Make it happen with us", False),  # « it » en minuscules n'est pas le sigle IT
        ("Update de la politique cookies", False),  # « data » dans un autre mot
        ("Contrôleur de gestion (H/F)", False),
        ("Situation géographique", False),  # « SI » au début d'un mot
    ],
)
def test_titre_retenu(titre, garde):
    assert titre_retenu(titre, FILTRE) is garde


def test_termes_nettoyes_et_sans_filtre_tout_passe():
    assert termes(" data, Data ;cloud\n\n IT ,it") == ["data", "cloud", "IT", "it"]
    assert termes(None) == []
    assert titre_retenu("N'importe quoi", []) is True


def test_le_scrape_html_n_ouvre_que_les_liens_retenus(monkeypatch):
    html = """<html><body>
      <a href="/fr/jobs/1-developpeur-java">Développeur Java confirmé H/F</a>
      <a href="/fr/jobs/2-controleur-gestion">Contrôleur de gestion H/F</a>
      <a href="/fr/jobs/3-data-engineer">Data Engineer - Paris</a>
    </body></html>"""
    ouverts: list[str] = []

    async def fetch_html(url, guard=None):
        return html

    async def details(url):
        ouverts.append(url)
        return None, None

    monkeypatch.setattr(generic, "fetch_html", fetch_html)
    monkeypatch.setattr(generic, "fetch_article_details", details)
    articles = asyncio.run(
        generic.scrape_generic_listing(
            "https://jobs.example.com/recherche",
            garder=lambda t: titre_retenu(t, FILTRE),
        )
    )

    assert [a.title for a in articles] == ["Développeur Java confirmé H/F", "Data Engineer - Paris"]
    assert len(ouverts) == 2


TEST_DB = os.environ.get("TEST_DATABASE_URL", "")


@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL absent")
def test_la_colonne_est_creee_puis_lue_et_modifiee(monkeypatch):
    monkeypatch.setattr(settings, "database_url", TEST_DB)
    conn = psycopg2.connect(TEST_DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT to_regclass('public.linkedin_auth_users')")
    assert cur.fetchone()[0] is None, "TEST_DATABASE_URL doit désigner une base vide"
    cur.execute("DROP TABLE IF EXISTS scraper_cron_essais, scraper_cron, scraper_articles, scraper_sites")
    cur.execute(
        """
        CREATE TABLE scraper_sites (
          id SERIAL PRIMARY KEY, name TEXT, url TEXT UNIQUE, scraper_type TEXT, enabled BOOLEAN,
          keywords JSONB DEFAULT '[]', keywords_mode TEXT DEFAULT 'any', parent_site_id INT,
          last_scraped_at TIMESTAMPTZ, created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ)
        """
    )
    cur.execute("CREATE TABLE scraper_articles (id SERIAL PRIMARY KEY, site_id INT)")
    cur.execute("INSERT INTO scraper_sites (name, url, scraper_type, enabled) VALUES ('Avant', 'https://a.example', 'generic', true)")

    filtre_titre.ensure_column()
    filtre_titre.ensure_column()  # rejouable

    avant = service.get_site(1)
    assert avant["title_filter"] == []
    site = service.create_site(
        "Vinci", "https://jobs.vinci.example", "generic", True, ["cac40"], "any", title_filter=["informatique", "data"]
    )
    assert site["title_filter"] == ["informatique", "data"]
    assert service.update_site(site["id"], {"title_filter": "cloud, IT"})["title_filter"] == ["cloud", "IT"]
    conn.close()
