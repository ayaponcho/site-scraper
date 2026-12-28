"""Ajout unique des deux sources BOAMP, lues dès le premier démarrage."""
from datetime import datetime, timedelta

from app import frequence, sources_boamp
from app.cron import MAURICE
from app.scrapers import sources_api


class Curseur:
    def __init__(self, deja_fait):
        self.deja_fait, self.requetes, self.rowcount = deja_fait, [], 1

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.requetes.append(sql)

    def fetchone(self):
        return None if self.deja_fait else {"nom": sources_boamp.AJOUT}


def test_ajout_une_seule_fois(monkeypatch):
    for deja_fait, attendu in ((False, 2), (True, 0)):
        cur = Curseur(deja_fait)
        monkeypatch.setattr(sources_boamp, "db_cursor", lambda c=cur: c)
        assert sources_boamp.ajouter() == attendu
        assert sum("INTO scraper_sites" in r for r in cur.requetes) == attendu


def test_echec_sans_bloquer_le_demarrage(monkeypatch):
    def panne():
        raise RuntimeError("base arrêtée")

    monkeypatch.setattr(sources_boamp, "db_cursor", panne)
    assert sources_boamp.ajouter() == 0


def test_urls_valides_et_lues_tout_de_suite():
    for _nom, url in sources_boamp.SOURCES:
        sources_api.valider_url("boamp", url)
    for heure in (0, 5, 6, 21):
        maintenant = datetime(2026, 12, 28, heure, 30, tzinfo=MAURICE)
        source = {"scraper_type": "boamp", "keywords": sources_boamp.MOTS_CLES, "created_at": maintenant - timedelta(days=1)}
        assert frequence.a_scraper(source, maintenant) is not None
