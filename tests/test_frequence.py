"""Fréquence de mise à jour des sources : règle par défaut, créneaux à l'heure de Maurice, sources dues."""
import os
from datetime import datetime

import psycopg2
import pytest

from app import frequence, service
from app.config import settings
from app.cron import MAURICE
from app.frequence import a_scraper, dernier_creneau, effective, prochain_creneau, valider

CARRIERES = ["cac40", "recrutement", "interne"]
MARDI_6H = {"mode": "hebdomadaire", "jours": [2], "heure": "06:00"}


def maurice(*args) -> datetime:
    return datetime(*args, tzinfo=MAURICE)


def test_valider_normalise_et_refuse_l_illisible():
    assert valider(None) is None
    assert valider({"mode": "aucune", "heure": "x"}) == {"mode": "aucune"}
    assert valider({"mode": "hebdomadaire", "jours": [5, 2, 2, "9"], "heure": "06:00"}) == {
        "mode": "hebdomadaire",
        "jours": [2, 5],
        "heure": "06:00",
    }
    assert valider({"mode": "quotidienne", "heure": "23:59"}) == {"mode": "quotidienne", "heure": "23:59"}
    for brut in ({"mode": "hebdomadaire", "jours": [], "heure": "06:00"}, {"mode": "quotidienne", "heure": "6h"},
                 {"mode": "mensuelle", "heure": "06:00"}, "mardi"):
        with pytest.raises(ValueError):
            valider(brut)


def test_par_defaut_seules_les_pages_carrieres_ont_une_frequence():
    assert effective(None, CARRIERES) == MARDI_6H
    assert effective(None, ["recrutement"]) is None
    assert effective(None, ["GEO"]) is None
    assert effective({"mode": "aucune"}, CARRIERES) is None
    assert effective({"mode": "quotidienne", "heure": "07:30"}, ["GEO"]) == {"mode": "quotidienne", "heure": "07:30"}
    # Valeur abîmée en base : le défaut s'applique.
    assert effective({"mode": "?"}, CARRIERES) == MARDI_6H


def test_creneaux_a_l_heure_de_maurice():
    samedi = maurice(2026, 12, 19, 10, 0)
    assert dernier_creneau(MARDI_6H, samedi) == maurice(2026, 12, 15, 6, 0)
    assert prochain_creneau(MARDI_6H, samedi) == maurice(2026, 12, 22, 6, 0)
    mardi_5h59 = maurice(2026, 12, 22, 5, 59)
    assert dernier_creneau(MARDI_6H, mardi_5h59) == maurice(2026, 12, 15, 6, 0)
    mardi_6h = maurice(2026, 12, 22, 6, 0)
    assert dernier_creneau(MARDI_6H, mardi_6h) == mardi_6h
    assert prochain_creneau(MARDI_6H, mardi_6h) == maurice(2026, 12, 29, 6, 0)
    quotidienne = {"mode": "quotidienne", "heure": "06:00"}
    assert prochain_creneau(quotidienne, samedi) == maurice(2026, 12, 20, 6, 0)


def test_une_source_est_due_une_fois_par_creneau():
    mardi_7h = maurice(2026, 12, 22, 7, 0)
    source = {"keywords": CARRIERES, "update_frequency": None, "created_at": maurice(2026, 1, 1),
              "last_scraped_at": maurice(2026, 12, 19, 10, 0), "creneau": None}
    assert a_scraper(source, mardi_7h) == maurice(2026, 12, 22, 6, 0)
    # Déjà faite pour ce créneau.
    assert a_scraper({**source, "creneau": maurice(2026, 12, 22, 6, 0)}, mardi_7h) is None
    # Scrapée (bouton, passage quotidien) après le créneau : attend le suivant, pas de rafale au déploiement.
    assert a_scraper({**source, "last_scraped_at": maurice(2026, 12, 22, 6, 30)}, mardi_7h) is None
    # Ajoutée après le créneau.
    assert a_scraper({**source, "created_at": maurice(2026, 12, 22, 6, 40), "last_scraped_at": None}, mardi_7h) is None
    # Pas une page carrières, pas de fréquence propre.
    assert a_scraper({**source, "keywords": ["GEO"]}, mardi_7h) is None


TEST_DB = os.environ.get("TEST_DATABASE_URL", "")


@pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL absent")
def test_colonne_reglage_et_etat(monkeypatch):
    monkeypatch.setattr(settings, "database_url", TEST_DB)
    conn = psycopg2.connect(TEST_DB)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT to_regclass('public.linkedin_auth_users')")
    assert cur.fetchone()[0] is None, "TEST_DATABASE_URL doit désigner une base vide"
    cur.execute(
        "DROP TABLE IF EXISTS scraper_frequences, scraper_cron_essais, scraper_cron, scraper_articles, scraper_sites"
    )
    cur.execute(
        """
        CREATE TABLE scraper_sites (
          id SERIAL PRIMARY KEY, name TEXT, url TEXT UNIQUE, scraper_type TEXT, enabled BOOLEAN,
          keywords JSONB DEFAULT '[]', keywords_mode TEXT DEFAULT 'any', parent_site_id INT,
          title_filter JSONB NOT NULL DEFAULT '[]', refused_at TIMESTAMPTZ, manual_reason TEXT,
          last_scraped_at TIMESTAMPTZ, created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ)
        """
    )
    cur.execute("CREATE TABLE scraper_articles (id SERIAL PRIMARY KEY, site_id INT)")
    cur.execute(
        """INSERT INTO scraper_sites (name, url, scraper_type, enabled, keywords) VALUES
           ('Danone', 'https://danone.example', 'generic', true, '["recrutement","interne"]'),
           ('Blog', 'https://blog.example', 'rss', true, '["GEO"]'),
           ('Mission collective', 'https://www.collective.work/jobs/fr/a', 'generic', true, '["recrutement","interne"]')"""
    )

    frequence.ensure_tables()
    frequence.ensure_tables()  # rejouable

    assert service.get_site(1)["update_frequency"] is None
    quotidienne = {"mode": "quotidienne", "heure": "07:30"}
    assert service.update_site(2, {"update_frequency": quotidienne})["update_frequency"] == quotidienne
    # Un autre champ modifié ne touche pas à la fréquence ; null la remet au défaut.
    assert service.update_site(2, {"name": "Blog IA"})["update_frequency"] == quotidienne
    assert service.update_site(2, {"update_frequency": None})["update_frequency"] is None

    service.update_site(2, {"update_frequency": quotidienne})
    etat = frequence.etat(maurice(2026, 12, 19, 10, 0))
    assert [(s["nom"], s["par_defaut"], s["prochain"]) for s in etat["sources"]] == [
        ("Blog IA", False, maurice(2026, 12, 20, 7, 30)),
        ("Danone", True, maurice(2026, 12, 22, 6, 0)),
    ]
    assert etat["defaut"] == MARDI_6H

    # Création avec sa fréquence (import JSON) ou sans (défaut).
    mardi_vendredi = {"mode": "hebdomadaire", "jours": [2, 5], "heure": "06:00"}
    cree = service.create_site("Orange", "https://orange.example", "generic", True, ["recrutement"], update_frequency=mardi_vendredi)
    assert cree["update_frequency"] == mardi_vendredi
    assert service.create_site("Capgemini", "https://capgemini.example", "generic", True)["update_frequency"] is None
    cur.execute("DELETE FROM scraper_sites WHERE id > 3")

    service.update_site(1, {"update_frequency": {"mode": "aucune"}})
    assert [s["nom"] for s in frequence.etat(maurice(2026, 12, 19, 10, 0))["sources"]] == ["Blog IA"]
    # Elle référence scraper_sites : les autres tests de la base la recréent sans la connaître.
    cur.execute("DROP TABLE scraper_frequences")
    conn.close()
