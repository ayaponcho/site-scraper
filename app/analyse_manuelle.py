"""Analyse « manuel » : le serveur n'a pas pu lire la source seul, elle attend une relecture à la main.

Posée par le backend (emails du passage de 15 h, CAC40-28) avec la raison : lien LinkedIn sans le texte du post,
post sans offre… La source ne repasse plus seule (passage quotidien, fréquences). Un scrape réussi, lancé à la
main, lève l'état. L'email de 5 h (CAC40-29) liste ces sources.
"""

from __future__ import annotations

import logging

from app.db import db_cursor

logger = logging.getLogger(__name__)

# Copie de backend/migrations/20261220_scraper_sites_manual_reason.sql.
COLONNE_SQL = """
ALTER TABLE public.scraper_sites
  ADD COLUMN IF NOT EXISTS manual_reason text,
  ADD COLUMN IF NOT EXISTS manual_since timestamptz;
"""

# Filtre SQL des passages automatiques : la source n'attend pas une relecture à la main.
SQL_PAS_EN_MANUEL = "s.manual_reason IS NULL"


def ensure_column() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(COLONNE_SQL)
    except Exception:
        logger.exception("Colonnes scraper_sites.manual_reason / manual_since non créées")


def lever(site_id: int) -> None:
    with db_cursor() as cur:
        cur.execute(
            "UPDATE scraper_sites SET manual_reason = NULL, manual_since = NULL"
            " WHERE id = %s AND manual_reason IS NOT NULL",
            (site_id,),
        )
