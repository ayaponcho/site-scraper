import pytest
from fastapi.testclient import TestClient

from app import extension_urls
from app.auth import exiger_session
from app.main import app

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
