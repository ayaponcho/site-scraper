"""Offres avec JSON-LD JobPosting (Accor, Sanofi, Vinci, Kering) : la mission arrive entière au scrape."""
import asyncio
import json
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from app.scrapers import generic
from app.scrapers.job_posting import lire_job_posting

JOB = {
    "@context": "https://schema.org",
    "@type": "JobPosting",
    "title": "Technicien Support Informatique F/H",
    "datePosted": "2026-12-18",
    "employmentType": "Contrat à durée indéterminée",
    "jobLocation": {
        "@type": "Place",
        "address": {"addressLocality": "Le Lamentin", "addressRegion": "Martinique", "addressCountry": "FR"},
    },
    "description": "&lt;p&gt;Vos missions :&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Assurer le support N1/N2&lt;/li&gt;"
    "&lt;li&gt;Gérer le parc&amp;nbsp;informatique&lt;/li&gt;&lt;/ul&gt;&lt;p&gt;Profil : Bac+2.&lt;/p&gt;",
}


def _page(*objets) -> str:
    scripts = "".join(f'<script type="application/ld+json">{json.dumps(o)}</script>' for o in objets)
    return f"<html><head>{scripts}<meta name='description' content='Rejoignez VINCI Energies, leader des services.'></head><body></body></html>"


def test_lit_description_lieu_contrat_et_date():
    offre = lire_job_posting(BeautifulSoup(_page({"@type": "WebPage"}, JOB), "lxml"))

    assert offre is not None
    assert offre.description == "Vos missions :\n- Assurer le support N1/N2\n- Gérer le parc informatique\nProfil : Bac+2."
    assert offre.lieu == "Le Lamentin, Martinique, FR"
    assert offre.contrat == "Contrat à durée indéterminée"
    assert offre.publiee_le == datetime(2026, 12, 18, tzinfo=timezone.utc)
    assert offre.texte().startswith("Lieu : Le Lamentin, Martinique, FR · Contrat : Contrat à durée indéterminée\n\n")


def test_sans_job_posting_ou_sans_description_rien():
    assert lire_job_posting(BeautifulSoup(_page({"@type": "WebPage"}), "lxml")) is None
    assert lire_job_posting(BeautifulSoup(_page({**JOB, "description": ""}), "lxml")) is None


def test_le_scrape_garde_la_mission_entiere_et_la_date(monkeypatch):
    liste = '<html><body><a href="/fr/emploi/le-lamentin/technicien-support-informatique/1440">Technicien Support Informatique F/H</a></body></html>'
    pages = {
        "https://jobs.vinci.example/fr/recherche": liste,
        "https://jobs.vinci.example/fr/emploi/le-lamentin/technicien-support-informatique/1440": _page(JOB),
    }

    async def fetch_html(url, guard=None):
        return pages[url]

    monkeypatch.setattr(generic, "fetch_html", fetch_html)
    [article] = asyncio.run(generic.scrape_generic_listing("https://jobs.vinci.example/fr/recherche"))

    assert "- Assurer le support N1/N2" in article.insights
    assert article.published_at == datetime(2026, 12, 18, tzinfo=timezone.utc)


def test_page_sans_job_posting_garde_l_extrait_habituel(monkeypatch):
    async def fetch_html(url, guard=None):
        return _page({"@type": "WebPage"})

    monkeypatch.setattr(generic, "fetch_html", fetch_html)
    assert asyncio.run(generic.fetch_article_details("https://x.example/a/b/c")) == (
        "Rejoignez VINCI Energies, leader des services.",
        None,
    )
