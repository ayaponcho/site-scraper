"""URL de recherche des offres d'un site carrières, en secours de l'URL de la source.

L'accueil d'un site carrières (jobs.engie.com) ne liste souvent que des rubriques ; la page de recherche
(`/search/?q=`) liste les offres. Elle n'est lue que pour une source « Offres internes » dont l'URL
principale ne donne aucune offre, même après rendu JavaScript.
"""

from __future__ import annotations

import logging
from urllib.parse import urlparse

from app.db import db_cursor

logger = logging.getLogger(__name__)

COLONNE_SQL = """
ALTER TABLE public.scraper_sites
  ADD COLUMN IF NOT EXISTS search_url text;
"""


def ensure_column() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(COLONNE_SQL)
    except Exception:
        logger.exception("Colonne scraper_sites.search_url non créée")


def valider(raw) -> str | None:
    """`None` : champ absent. `""` : URL retirée. Sinon une URL http(s) complète, sans espace."""
    if raw is None:
        return None
    texte = str(raw).strip()
    if not texte:
        return ""
    parsed = urlparse(texte)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or " " in texte:
        raise ValueError("URL de recherche : une adresse http(s) complète est attendue")
    if len(texte) > 2000:
        raise ValueError("URL de recherche trop longue")
    return texte
