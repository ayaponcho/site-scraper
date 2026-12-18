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
