from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient
from psycopg2.errors import UndefinedTable

from app import extension_urls
from app.auth import exiger_session
from app.main import app
from app.url_utils import page_key

client = TestClient(app)


@pytest.fixture(autouse=True)
def session():
    app.dependency_overrides[exiger_session] = lambda: None
    yield
    app.dependency_overrides.clear()


def test_ajoute_une_url(monkeypatch):
    recu = []
    monkeypatch.setattr(extension_urls, "add", lambda url, site_id: recu.append((url, site_id)) or {"id": 1})
    r = client.post("/v1/extension-urls", json={"url": "https://offres.example/jobs/1", "site_id": 4})
    assert r.status_code == 201
    assert recu == [("https://offres.example/jobs/1", 4)]


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///etc/passwd", "", None])
def test_refuse_ce_qui_n_est_pas_une_page_web(url):
    assert client.post("/v1/extension-urls", json={"url": url}).status_code == 422


def test_marque_lue(monkeypatch):
    monkeypatch.setattr(extension_urls, "mark_done", lambda url_id: url_id == 1)
    assert client.post("/v1/extension-urls/1/done").status_code == 200
    assert client.post("/v1/extension-urls/2/done").status_code == 404


@pytest.mark.parametrize(
    ("a", "b", "meme"),
    [
        ("https://www.collective.work/jobs/fr/dev-v3i2", "https://collective.work/jobs/fr/dev-v3i2/?utm_source=x", True),
        ("https://fr.linkedin.com/jobs/view/dev-python-at-acme-4012", "https://www.linkedin.com/jobs/view/4012/?trk=x", True),
        ("https://www.collective.work/jobs/fr/dev-v3i2", "https://www.collective.work/jobs/fr/dev-v3i3", False),
        ("https://www.linkedin.com/jobs/search/?keywords=a", "https://www.linkedin.com/jobs/search/?keywords=b", False),
        ("https://www.cadremploi.fr/emploi/detail_offre?offreId=156", "https://cadremploi.fr/emploi/detail_offre?utm_source=x&offreId=156", True),
        ("https://www.cadremploi.fr/emploi/detail_offre?offreId=156", "https://www.cadremploi.fr/emploi/detail_offre?offreId=157", False),
        ("https://www.cadremploi.fr/emploi/liste_offres?tyc=7", "https://www.cadremploi.fr/emploi/liste_offres?tyc=8", False),
        ("https://notlinkedin.com/jobs/view/4012", "https://www.linkedin.com/jobs/view/4012", False),
        (
            "https://www.linkedin.com/posts/venturatiago_wnqfamily-share-7539625693828145152-Z1tQ",
            "https://www.linkedin.com/feed/update/urn:li:share:7539625693828145152/",
            True,
        ),
        (
            "https://www.linkedin.com/posts/venturatiago_wnqfamily-share-7539625693828145152-Z1tQ",
            "https://www.linkedin.com/posts/autre_post-activity-7539625693828145999-AbCd",
            False,
        ),
    ],
)
def test_meme_page(a, b, meme):
    assert (page_key(a) == page_key(b)) is meme


def test_page_enregistree_traite_la_source(monkeypatch):
    requetes = []

    class Curseur:
        def execute(self, sql, params=None):
            requetes.append((sql, params))

        def fetchall(self):
            if "scraper_sites" in requetes[-1][0]:
                return [{"id": 40, "url": "https://www.collective.work/jobs/fr/dev"}, {"id": 41, "url": "https://autre.example/"}]
            return [
                {"id": 7, "url": "https://collective.work/jobs/fr/dev/", "site_id": None},
                {"id": 8, "url": "https://autre.example/", "site_id": 41},
            ]

    monkeypatch.setattr(extension_urls, "db_cursor", lambda: nullcontext(Curseur()))
    r = client.post("/v1/extension-urls/read", json={"url": "https://www.collective.work/jobs/fr/dev?utm=1"})
    assert r.json()["site_ids"] == [40]
    assert [p for sql, p in requetes if sql.lstrip().startswith("UPDATE")] == [(False, [40]), ([7],)]
    # Une source en analyse « manuel » ou refusée quitte cet état pour afficher « Traitée ».
    maj = next(sql for sql, _ in requetes if sql.lstrip().startswith("UPDATE scraper_sites"))
    assert "manual_reason = NULL" in maj and "refused_at = NULL" in maj and "last_scraped_at = NOW()" in maj

    # Adresse redirigée : l'id de la source suffit.
    requetes.clear()
    r = client.post("/v1/extension-urls/read", json={"url": "https://autre.example/nouvelle", "site_id": 41})
    assert r.json()["site_ids"] == [41]
    assert [p for sql, p in requetes if sql.lstrip().startswith("UPDATE")] == [(False, [41]), ([8],)]

    # « Cette offre n'est plus disponible » : la source passe à « Terminée », sans article même si une offre est jointe.
    requetes.clear()
    r = client.post("/v1/extension-urls/read", json={"url": "https://autre.example/", "expired": True, "offer": OFFRE})
    assert r.json() == {"site_ids": [41], "article": False, "source_added": False}
    assert [p for sql, p in requetes if sql.lstrip().startswith("UPDATE")] == [(True, [41]), ([8],)]


def test_offre_expiree_sans_source_n_en_cree_pas(monkeypatch):
    class Curseur:
        def execute(self, sql, params=None):
            assert "INSERT" not in sql

        def fetchall(self):
            return []

    monkeypatch.setattr(extension_urls, "db_cursor", lambda: nullcontext(Curseur()))
    r = client.post("/v1/extension-urls/read", json={"url": "https://a.example/1", "expired": True, "offer": OFFRE})
    assert r.json()["site_ids"] == []


def test_source_traitee_meme_sans_la_table_de_collecte(monkeypatch):
    requetes = []

    class Curseur:
        def execute(self, sql, params=None):
            if "scraper_extension_urls" in sql:
                raise UndefinedTable("relation absente")
            requetes.append((sql, params))

        def fetchall(self):
            return [{"id": 40, "url": "https://www.collective.work/jobs/fr/dev"}]

    monkeypatch.setattr(extension_urls, "db_cursor", lambda: nullcontext(Curseur()))
    assert extension_urls.mark_read("https://www.collective.work/jobs/fr/dev")["site_ids"] == [40]
    assert requetes[-1][1] == (False, [40])


def test_l_api_demarre_meme_sans_base(monkeypatch):
    def panne():
        raise RuntimeError("base injoignable")

    monkeypatch.setattr(extension_urls, "db_cursor", panne)
    with TestClient(app) as demarree:
        assert demarree.get("/health").json()["collecte"] is False


OFFRE = {
    "title": "Dev <b>Python</b>", "company": "Inspiire", "location": "Paris", "rate": "500 €/j",
    "contract": "Freelance", "need": "Le besoin\n- API <script>x</script>" + "a" * 30000,
}


@pytest.mark.parametrize("connue", [True, False])
def test_offre_devient_l_article_de_la_source(monkeypatch, connue):
    requetes, articles = [], []

    class Curseur:
        def execute(self, sql, params=None):
            requetes.append(sql)

        def fetchall(self):
            lu = "scraper_sites" in requetes[-1] and connue
            return [{"id": 40, "url": "https://www.collective.work/jobs/fr/dev"}] if lu else []

        def fetchone(self):
            return {"id": 50, "url": "https://www.collective.work/jobs/fr/dev"}

    monkeypatch.setattr(extension_urls, "db_cursor", lambda: nullcontext(Curseur()))
    monkeypatch.setattr(extension_urls.service, "enregistrer_articles", lambda i, a: articles.append((i, a[0])))
    r = client.post("/v1/extension-urls/read", json={"url": "https://collective.work/jobs/fr/dev/", "offer": OFFRE})
    assert r.json() == {"site_ids": [40 if connue else 50], "article": True, "source_added": not connue}
    [(site_id, article)] = articles
    assert site_id == (40 if connue else 50)
    assert (article.title, article.url) == ("Dev Python", "https://www.collective.work/jobs/fr/dev")
    assert article.insights.startswith(
        "Entreprise : Inspiire\nLieu : Paris\nTarif : 500 €/j\nContrat : Freelance\n\nLe besoin\n- API x"
    )
    assert len(article.insights) < 20200


def test_offre_sans_titre_refusee():
    r = client.post("/v1/extension-urls/read", json={"url": "https://a.example/1", "offer": {"title": "<b></b> "}})
    assert r.status_code == 422
