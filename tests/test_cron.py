"""Logique du passage quotidien. Le SQL n'est joué que si TEST_DATABASE_URL désigne une base jetable."""
import asyncio
import os
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import psycopg2
import pytest
from fastapi.testclient import TestClient

from app import cron, service
from app.auth import exiger_session
from app.config import settings
from app.main import app

TEST_DB = os.environ.get("TEST_DATABASE_URL", "")
avec_base = pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL absent")


def utc(*champs):
    return datetime(*champs, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("maintenant", "du", "prochain"),
    [
        # 9 h 29 à Maurice : le passage du jour n'a pas encore eu lieu.
        (utc(2026, 12, 17, 5, 29), date(2026, 12, 16), utc(2026, 12, 17, 5, 30)),
        (utc(2026, 12, 17, 5, 30), date(2026, 12, 17), utc(2026, 12, 18, 5, 30)),
        # 22 h UTC : déjà le lendemain à Maurice.
        (utc(2026, 12, 17, 22, 0), date(2026, 12, 17), utc(2026, 12, 18, 5, 30)),
    ],
)
def test_neuf_heures_trente_a_maurice(maintenant, du, prochain):
    assert cron.dernier_jour_du(maintenant) == du
    assert cron.prochain_passage(maintenant) == prochain


@pytest.fixture
def client():
    app.dependency_overrides[exiger_session] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("quantite", [0, 51, "beaucoup", None])
def test_quantite_refusee(client, quantite):
    assert client.patch("/v1/cron", json={"quantite": quantite}).status_code == 422


def test_passage_deja_en_cours(client, monkeypatch):
    monkeypatch.setattr(cron, "forcer", lambda: False)
    assert client.post("/v1/cron/run").status_code == 409


@pytest.fixture
def base(monkeypatch):
    monkeypatch.setattr(settings, "database_url", TEST_DB)
    monkeypatch.setattr(cron, "_passage", None)
    conn = psycopg2.connect(TEST_DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT to_regclass('public.linkedin_auth_users')")
    assert cur.fetchone()[0] is None, "TEST_DATABASE_URL doit désigner une base vide"
    cur.execute("DROP TABLE IF EXISTS scraper_cron_essais, scraper_cron, scraper_articles, scraper_sites")
    cur.execute(
        """
        CREATE TABLE scraper_sites (
          id SERIAL PRIMARY KEY, name TEXT, url TEXT, enabled BOOLEAN DEFAULT true,
          last_scraped_at TIMESTAMPTZ, created_at TIMESTAMPTZ DEFAULT now(),
          scraper_type TEXT NOT NULL DEFAULT 'generic', refused_at TIMESTAMPTZ, manual_reason TEXT,
          keywords JSONB NOT NULL DEFAULT '[]'::jsonb)
        """
    )
    cur.execute(
        """
        INSERT INTO scraper_sites (id, name, url, enabled, last_scraped_at, created_at) VALUES
          (1, 'ancienne', 'https://a.example', true, NULL, '2026-01-01'),
          (2, 'refusée', 'https://b.example', true, NULL, '2026-01-02'),
          (3, 'récente', 'https://www.linkedin.com/posts/x_y', true, NULL, '2026-01-03'),
          (4, 'traitée', 'https://d.example', true, now(), '2026-01-04'),
          (5, 'désactivée', 'https://e.example', false, NULL, '2026-01-05')
        """
    )
    appels = []

    async def scrape_site(site_id):
        appels.append(site_id)
        if site_id == 2:
            requete = httpx.Request("GET", "https://b.example")
            raise httpx.HTTPStatusError("403", request=requete, response=httpx.Response(403, request=requete))
        cur.execute("UPDATE scraper_sites SET last_scraped_at = now() WHERE id = %s", (site_id,))
        return {"new_articles": 1, "author": {"name": "Camille Exemple", "url": ""}}

    monkeypatch.setattr(service, "scrape_site", scrape_site)
    cron.preparer()
    yield cur, appels
    conn.close()


@avec_base
def test_derniers_ajouts_puis_les_suivants(base):
    _, appels = base

    async def deux_passages():
        assert cron.forcer()
        assert cron.etat()["en_cours"]
        assert not cron.forcer()
        await cron._passage
        premier = cron.etat()
        assert cron.forcer()
        await cron._passage
        return premier

    premier = asyncio.run(deux_passages())
    # La source refusée repasse derrière celle qui n'a jamais été essayée.
    assert appels == [3, 2, 1, 2]
    assert (premier["en_cours"], premier["a_traiter"], premier["origine"]) == (False, 2, "manuel")
    assert [r["ok"] for r in premier["resultats"]] == [True, False]
    assert premier["resultats"][0]["auteur"] == "Camille Exemple"
    assert premier["resultats"][1]["erreur"].startswith("Accès refusé (403)")
    assert premier["fin"] >= premier["debut"]


@avec_base
def test_rotation_des_pages_carrieres(base):
    cur, appels = base
    cur.execute(
        """
        INSERT INTO scraper_sites (id, name, url, last_scraped_at, created_at, keywords) VALUES
          (6, 'carrières vue il y a 10 j', 'https://f.example', now() - interval '10 days', '2026-01-06', '["cac40", "Recrutement"]'),
          (7, 'carrières vue il y a 20 j', 'https://g.example', now() - interval '20 days', '2026-01-07', '["recrutement"]'),
          (8, 'carrières vue hier', 'https://h.example', now() - interval '1 day', '2026-01-08', '["recrutement"]'),
          (9, 'blog vu il y a 30 j', 'https://i.example', now() - interval '30 days', '2026-01-09', '["ia"]')
        """
    )
    cur.execute("UPDATE scraper_cron SET quantite = 50")
    assert (cron.etat()["a_traiter"], cron.etat()["a_reprendre"]) == (3, 2)

    async def deux_passages():
        assert cron.forcer()
        await cron._passage
        assert cron.forcer()
        await cron._passage

    asyncio.run(deux_passages())
    # Jamais essayées (récentes d'abord), puis pages carrières de la plus ancienne à la plus récente.
    # Ni celle vue hier, ni le blog. Au second passage, seule la source refusée reste à reprendre.
    assert appels == [3, 2, 1, 7, 6, 2]
    assert cron.etat()["a_reprendre"] == 0


@avec_base
def test_quantite_enregistree(base, client):
    _, appels = base
    assert client.patch("/v1/cron", json={"quantite": 1}).json()["quantite"] == 1
    cron.preparer()  # un redémarrage ne remet pas la valeur par défaut

    async def passage():
        cron.forcer()
        await cron._passage

    asyncio.run(passage())
    assert appels == [3]


@avec_base
def test_un_seul_passage_par_jour(base, monkeypatch):
    cur, appels = base
    monkeypatch.setattr(cron, "PAUSE_SECONDES", 0.02)

    async def surveiller():
        cron.demarrer()
        await asyncio.sleep(0.3)
        await cron.arreter()

    # Juste installé : aucun passage avant le prochain 9 h 30.
    asyncio.run(surveiller())
    assert appels == []
    cur.execute("UPDATE scraper_cron SET dernier_jour = dernier_jour - 1")
    asyncio.run(surveiller())
    assert appels == [3, 2]
    assert cron.etat()["origine"] == "cron"


@avec_base
def test_passage_coupe_par_un_redemarrage(base):
    cur, _ = base
    cur.execute("UPDATE scraper_cron SET debut = now(), fin = NULL")
    cron.preparer()
    etat = cron.etat()
    assert etat["fin"] is not None and not etat["en_cours"]


def test_migration_identique_au_code():
    sql = Path(__file__).parents[2] / "backend" / "migrations" / "20261217_scraper_cron.sql"
    if not sql.exists():
        pytest.skip("dépôt backend absent")
    sans_blancs = lambda t: "".join(l for l in t.split("\n") if not l.startswith("--")).split()
    assert sans_blancs(sql.read_text("utf-8")) == sans_blancs(cron.TABLES_SQL)


def test_expression_a_9_h_30():
    assert cron.EXPRESSION == "30 9 * * *"
