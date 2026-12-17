import asyncio
from pathlib import Path
from urllib.parse import quote

import pytest

from app import service
from app.scrapers.base import ScrapedArticle
from app.scrapers.linkedin_links import MAX_LIENS, cle_url, extract_post_links, nom_source

HTML = (Path(__file__).parent / "fixtures" / "linkedin_post.html").read_text(encoding="utf8")


def lien(url, redirige=True, nom="public_post-text"):
    href = f"https://www.linkedin.com/redir/redirect?url={quote(url, safe='')}&urlhash=x" if redirige else url
    return f'<a data-tracking-control-name="{nom}" href="{href.replace("&", "&amp;")}">x</a>'


def test_garde_seulement_le_lien_de_l_auteur():
    assert extract_post_links(HTML) == ["https://www.exemple-offres.fr/jobs/developpeur-python?id=42"]


def test_carte_et_texte_identiques_donnent_un_seul_lien():
    html = lien("http://exemple.fr/offre/") + lien(
        "https://www.exemple.fr/offre", nom="public_post_feed-article-content"
    )
    assert extract_post_links(html) == ["https://www.exemple.fr/offre"]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/in/camille-exemple",
        "https://www.linkedin.com/company/exemple",
        "https://www.linkedin.com/feed/hashtag/freelance",
        "https://www.linkedin.com/jobs/view/",
        "https://lnkd.in/exemple",
        "http://localhost/x",
        "http://site-scraper:8080/health",
        "https://exemple.fr:8443/x",
        "https://user:pass@exemple.fr/x",
        "https://exemple.fr:port/x",
        "http://[::1/x",
        "javascript:alert(1)",
        "mailto:a@exemple.fr",
        "",
        "https://exemple.fr/" + "a" * 2100,
    ],
)
def test_liens_ignores(url):
    assert extract_post_links(lien(url) + lien(url, redirige=False)) == []


def test_garde_une_offre_linkedin():
    url = "https://www.linkedin.com/jobs/view/1234567890"
    assert extract_post_links(lien(url + "/?trk=public_post", redirige=False)) == [url + "/"]


def test_nombre_de_liens_limite():
    html = "".join(lien(f"https://exemple.fr/{i}") for i in range(30))
    assert len(extract_post_links(html)) == MAX_LIENS


def test_post_sans_lien():
    assert extract_post_links("<p>rien</p>") == []


def test_cle_et_nom():
    assert cle_url("HTTP://www.Exemple.fr/Offre/") == cle_url("https://exemple.fr/offre")
    assert nom_source("https://www.exemple.fr/jobs/d%C3%A9v/") == "exemple.fr · jobs/dév"


def test_adresse_interne_jamais_ajoutee(monkeypatch):
    def interdit():
        raise AssertionError("aucune écriture attendue")

    monkeypatch.setattr(service, "db_cursor", interdit)
    article = ScrapedArticle(
        title="t", url="u", links=["http://127.0.0.1/x", "http://169.254.169.254/latest", "http://10.0.0.5/x"]
    )
    assert asyncio.run(service._add_linked_sources({"id": 1, "keywords": []}, [article])) == 0
