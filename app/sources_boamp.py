"""Ajoute une seule fois les deux recherches BOAMP au tableau des sources de la veille.

Le repère `scraper_ajouts` retient que c'est fait : une source supprimée ensuite ne revient pas au redémarrage.
"""

from __future__ import annotations

import logging

import psycopg2.extras

from app.db import db_cursor
from app.scrapers import boamp

logger = logging.getLogger(__name__)

AJOUT = "boamp-2026-12"
# Mêmes noms et URL que `src/features/scraper/sourcesBoamp.ts` (front-tgm) : la popin d'ajout y voit des doublons.
_INFORMATIQUE = (
    "refine.dc=163&refine.dc=453&refine.dc=186&refine.dc=171"
    "&motsCles=CRM,relation+client,marketing,emailing,Salesforce,tierce+maintenance+applicative"
)
_BASE = "https://www.boamp.fr/pages/recherche/?refine.type_avis="
SOURCES = (
    ("BOAMP · marchés informatiques", f"{_BASE}1&{_INFORMATIQUE}"),
    ("BOAMP · marchés attribués", f"{_BASE}6&{_INFORMATIQUE}"),
)
MOTS_CLES = ["marché public"]


def ajouter() -> int:
    """Au démarrage. Rend le nombre ajouté. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS public.scraper_ajouts "
                "(nom TEXT PRIMARY KEY, fait_le TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
            cur.execute(
                "INSERT INTO scraper_ajouts (nom) VALUES (%s) ON CONFLICT (nom) DO NOTHING RETURNING nom", (AJOUT,)
            )
            if cur.fetchone() is None:
                return 0
            ajoutees = 0
            for nom, url in SOURCES:
                # Datée de la veille : le planificateur voit le passage de 6 h comme manqué et la lit tout de suite.
                cur.execute(
                    """
                    INSERT INTO scraper_sites (name, url, scraper_type, keywords, created_at)
                    VALUES (%s, %s, %s, %s, now() - interval '1 day')
                    ON CONFLICT (url) DO NOTHING
                    """,
                    (nom, url, boamp.TYPE, psycopg2.extras.Json(MOTS_CLES)),
                )
                ajoutees += cur.rowcount
        logger.info("Sources BOAMP ajoutées : %s", ajoutees)
        return ajoutees
    except Exception:
        logger.exception("Sources BOAMP non ajoutées")
        return 0


def etat() -> dict[str, int] | None:
    """Nombre de sources BOAMP et d'avis enregistrés, pour /health. None : base illisible."""
    try:
        with db_cursor() as cur:
            cur.execute(
                """
                SELECT count(DISTINCT s.id)::int AS sources, count(a.id)::int AS avis
                FROM scraper_sites s LEFT JOIN scraper_articles a ON a.site_id = s.id
                WHERE s.scraper_type = %s
                """,
                (boamp.TYPE,),
            )
            return dict(cur.fetchone())
    except Exception:
        return None
