"""Une offre dont la page répond 410 Gone est retirée, sans garder l'ancien texte."""
import asyncio

from app import service


def test_une_page_410_supprime_l_article(monkeypatch):
    supprimes = []

    monkeypatch.setattr(
        service,
        "get_article",
        lambda article_id: {
            "id": article_id,
            "site_id": 101,
            "title": "Auditeur Qualiopi (F-H-X)",
            "url": "https://jobs.bureauveritas.com/job/219961",
            "insights": "Apply for Auditeur Qualiopi",
            "analysis_json": {"sections": [{"type": "paragraph", "text": "ancien texte"}]},
        },
    )

    async def page(_url):
        return {
            "http_status": 0,
            "fields": [],
            "dates_found": [],
            "sections": [],
            "tags": [],
            "warnings": [
                "Impossible de charger la page : 502: Erreur HTTP 410 lors du téléchargement : https://jobs.bureauveritas.com/job/219961"
            ],
        }

    def supprimer(site_id, ids):
        supprimes.append((site_id, ids))
        return 1

    monkeypatch.setattr(service, "analyze_article_page", page)
    monkeypatch.setattr(service, "supprimer_articles", supprimer)

    resultat = asyncio.run(service.analyze_article(594, persist=True, refetch=True))

    assert supprimes == [(101, [594])]
    assert resultat["http_status"] == 410
    assert resultat["supprime"] is True
    assert resultat["sections"] == []
