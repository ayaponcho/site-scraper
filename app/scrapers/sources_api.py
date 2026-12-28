"""Sources lues par une API publique : une recherche, un seul passage automatique par jour (app/frequence.py)."""

from __future__ import annotations

from app.scrapers import boamp, france_travail

TYPES = (france_travail.TYPE, boamp.TYPE)
# Filtre SQL du passage quotidien général : ces sources ont leur propre passage.
SQL_PAS_API = f"s.scraper_type NOT IN ({', '.join(repr(t) for t in TYPES)})"


def valider_url(scraper_type: str, url: str) -> None:
    """ValueError : filtre inconnu ou recherche sans critère. Sans effet pour un autre type de source."""
    if scraper_type == france_travail.TYPE:
        france_travail.parametres_api(url)
    elif scraper_type == boamp.TYPE:
        boamp.filtre_api(url)
