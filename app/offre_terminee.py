"""Offre fermée : sa page dit qu'elle n'est plus disponible. L'extension Chrome le constate, l'analyse passe à « Terminée »."""

from __future__ import annotations

import logging

from app.db import db_cursor

logger = logging.getLogger(__name__)

COLONNE_SQL = """
ALTER TABLE public.scraper_sites
  ADD COLUMN IF NOT EXISTS closed_at timestamptz;
COMMENT ON COLUMN public.scraper_sites.closed_at IS
  'Date à laquelle la page a dit que l''offre n''est plus disponible. NULL : offre ouverte, ou source sans offre unique.';
"""


def ensure_column() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(COLONNE_SQL)
    except Exception:
        logger.exception("Colonne scraper_sites.closed_at non créée")
