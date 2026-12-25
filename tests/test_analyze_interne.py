"""Le backend relit une offre sans session : seul le secret partagé ouvre la route."""
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app)

ANALYSE = {
    "article_id": 12,
    "url": "https://careers.danone.com/job/12",
    "analyzed_at": "2026-12-25T12:00:00Z",
    "persisted": True,
    "http_status": 200,
    "fields": [],
    "dates_found": [],
    "sections": [{"type": "paragraph", "text": "Mission"}],
    "tags": [],
    "warnings": [],
    "key_points": None,
}


def test_sans_secret_la_relecture_interne_est_refusee(monkeypatch):
    monkeypatch.setattr(settings, "linkedin_publish_cron_secret", "s3cret")
    assert client.post("/v1/internal/articles/12/analyze").status_code == 401


def test_avec_le_secret_la_relecture_interne_analyse_l_offre(monkeypatch):
    monkeypatch.setattr(settings, "linkedin_publish_cron_secret", "s3cret")

    async def analyse(article_id, persist=True, refetch=False):
        assert article_id == 12 and persist and refetch
        return ANALYSE

    monkeypatch.setattr("app.routes.internal.service.analyze_article", analyse)
    reponse = client.post(
        "/v1/internal/articles/12/analyze?persist=true&refetch=true",
        headers={"X-Cron-Secret": "s3cret"},
    )
    assert reponse.status_code == 200
    assert reponse.json()["analysis"]["article_id"] == 12
