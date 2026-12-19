from bs4 import BeautifulSoup

from app.scrapers.analyze import _extract_sections

MISSION = "Provide L2/L3 network support in collaboration with IT and DATA teams."


def _sections(html: str) -> list[str]:
    return [s["text"] for s in _extract_sections(BeautifulSoup(html, "lxml"))]


def test_page_offre_prend_l_article_de_la_mission_pas_l_en_tete():
    html = f"""<html><body>
      <article class="cmp-contentfragment"><h1>CDI - IT&amp;DATA Engineer</h1><span>France</span></article>
      <article class="cmp-contentfragment">
        <h2>About the job</h2>
        <p>The Global Technology and Infrastructure team recruits an IT and DATA Engineer.</p>
        <ul><li>{MISSION}</li></ul>
      </article>
      <article class="cmp-contentfragment"></article>
    </body></html>"""

    textes = _sections(html)

    assert textes[0] == "About the job"
    assert MISSION in textes


def test_sans_article_redige_reprend_main():
    html = f"""<html><body>
      <article><span>En-tête sans paragraphe</span></article>
      <main><h2>Mission</h2><ul><li>{MISSION}</li></ul></main>
    </body></html>"""

    assert _sections(html) == ["Mission", MISSION]


def test_un_seul_article_inchange():
    html = """<html><body><nav><p>Menu du site avec beaucoup de liens et de texte inutile.</p></nav>
      <article><h2>Titre</h2><p>Un paragraphe d'article assez long pour être gardé par l'extraction.</p></article>
    </body></html>"""

    assert _sections(html) == ["Titre", "Un paragraphe d'article assez long pour être gardé par l'extraction."]


def test_date_de_publication_d_une_offre():
    from app.scrapers.analyze import _collect_dates

    def publiee(html: str) -> list[tuple[str, str]]:
        dates = _collect_dates(BeautifulSoup(html, "lxml"), None)
        return [(d["source"], d["parsed"][:10]) for d in dates if d["kind"] == "published" and d["parsed"]]

    # Page Danone (AEM) : l'offre porte posted="<epoch ms>".
    danone = '<html><body><job-detail posted="1797422760000" jobID="35045"></job-detail></body></html>'
    assert publiee(danone) == [("attr.posted", "2026-12-16")]

    job_posting = """<html><head><script type="application/ld+json">
      {"@context": "https://schema.org", "@type": "JobPosting", "title": "Data Engineer", "datePosted": "2026-12-10"}
    </script></head><body></body></html>"""
    assert publiee(job_posting) == [("json-ld.datePosted", "2026-12-10")]
