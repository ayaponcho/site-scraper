import asyncio
from pathlib import Path

import pytest

from app import service
from app.schemas import ScrapeResult
from app.scrapers.linkedin_post import _auteur, parse_linkedin_post

URL = "https://www.linkedin.com/posts/camille-exemple_developpeur-share-1-abcd"
HTML = (Path(__file__).parent / "fixtures" / "linkedin_post.html").read_text(encoding="utf8")
CAMILLE = {"name": "Camille Exemple", "url": "https://www.linkedin.com/in/camille-exemple"}


def test_lit_l_auteur_du_post():
    assert parse_linkedin_post(HTML, URL).author == CAMILLE


@pytest.mark.parametrize(
    "author",
    [
        None,
        "Camille",
        [],
        {"name": "Camille"},
        {"name": "", "url": "https://www.linkedin.com/in/camille"},
        {"name": "Exemple SA", "url": "https://www.linkedin.com/company/exemple"},
        {"name": "Camille", "url": "https://exemple.fr/in/camille"},
        {"name": "Camille", "url": "https://[x/in/camille"},
    ],
)
def test_ignore_un_auteur_qui_n_est_pas_une_personne(author):
    assert _auteur({"author": author}) is None


def test_le_scrape_rend_l_auteur(monkeypatch):
    async def lecture(site, fetch_insights):
        return [parse_linkedin_post(HTML, URL)]

    async def liens(site, articles):
        return 1

    monkeypatch.setattr(service, "get_site", lambda _id: {"url": URL})
    monkeypatch.setattr(service, "_scrape_site_listing", lecture)
    monkeypatch.setattr(service, "_add_linked_sources", liens)
    monkeypatch.setattr(service, "enregistrer_articles", lambda *a: (1, 0))
    resultat = ScrapeResult(**asyncio.run(service.scrape_site(1)))
    assert resultat.author.model_dump() == CAMILLE
    assert resultat.new_sources == 1
