"""Source refusée : le site a répondu 403 au serveur. Elle ne repasse plus seule et ne se relance pas à la main.

Seule l'URL de recherche des offres la débloque : la renseigner (ou la changer) lève le refus, et le scrape suivant
passe par elle (app/url_recherche.py). Un scrape réussi lève aussi le refus.
"""

from __future__ import annotations

import logging

import httpx
from fastapi import HTTPException

from app.db import db_cursor

logger = logging.getLogger(__name__)

# Copie de backend/migrations/20261220_scraper_sites_refused_at.sql.
COLONNE_SQL = """
ALTER TABLE public.scraper_sites
  ADD COLUMN IF NOT EXISTS refused_at timestamptz;
"""

# Filtre SQL des passages automatiques (quotidien, fréquences) : la source n'est pas refusée.
SQL_PAS_REFUSEE = "s.refused_at IS NULL"


def ensure_column() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(COLONNE_SQL)
    except Exception:
        logger.exception("Colonne scraper_sites.refused_at non créée")


def est_un_refus(exc: BaseException | None) -> bool:
    """Vrai si l'erreur vient d'une réponse 403, même convertie en HTTPException (raise_http_for_scrape_error)."""
    vues: set[int] = set()
    while exc is not None and id(exc) not in vues:
        vues.add(id(exc))
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403:
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def refuser_si_bloquee(site: dict) -> None:
    """409 sans appeler le site : source refusée et pas d'URL de recherche pour passer ailleurs."""
    if site.get("refused_at") and not site.get("search_url"):
        raise HTTPException(
            status_code=409,
            detail=(
                "Source refusée (403) : le site bloque le serveur. Renseignez « URL de recherche des offres » "
                f"dans les réglages de la source pour la scraper par là. {site['url']}"
            ),
        )


def noter(site_id: int, refusee: bool) -> None:
    with db_cursor() as cur:
        if refusee:
            cur.execute(
                "UPDATE scraper_sites SET refused_at = COALESCE(refused_at, now()) WHERE id = %s",
                (site_id,),
            )
        else:
            cur.execute(
                "UPDATE scraper_sites SET refused_at = NULL WHERE id = %s AND refused_at IS NOT NULL",
                (site_id,),
            )
