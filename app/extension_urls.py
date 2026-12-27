import logging

from psycopg2.errors import UndefinedTable

from app import service
from app.db import db_cursor
from app.schemas import OffreLue
from app.scrapers.base import ScrapedArticle
from app.scrapers.linkedin_links import nom_source
from app.url_utils import page_key

logger = logging.getLogger(__name__)

# Copie de backend/migrations/20261217_scraper_extension_urls.sql, sans effet si la table existe.
TABLE_SQL = """
CREATE TABLE IF NOT EXISTS public.scraper_extension_urls (
  id SERIAL PRIMARY KEY,
  url TEXT NOT NULL UNIQUE,
  site_id INTEGER REFERENCES public.scraper_sites(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  done_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_scraper_extension_urls_a_lire
  ON public.scraper_extension_urls (created_at DESC)
  WHERE done_at IS NULL;
"""


def ensure_table() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(TABLE_SQL)
    except Exception:
        logger.exception("Table scraper_extension_urls non créée")


def table_ready() -> bool:
    try:
        with db_cursor() as cur:
            cur.execute("SELECT to_regclass('public.scraper_extension_urls') IS NOT NULL AS ok")
            return bool(cur.fetchone()["ok"])
    except Exception:
        return False


def list_pending(limit: int = 50) -> list[dict]:
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.url, u.site_id, u.created_at, s.name AS site_name
            FROM scraper_extension_urls u
            LEFT JOIN scraper_sites s ON s.id = u.site_id
            WHERE u.done_at IS NULL
            ORDER BY u.created_at DESC, u.id DESC
            LIMIT %s
            """,
            (limit,),
        )
        return [dict(row) for row in cur.fetchall()]


def add(url: str, site_id: int | None) -> dict:
    """Une URL déjà traitée redevient à lire. Une source supprimée entre-temps est ignorée."""
    with db_cursor() as cur:
        cur.execute(
            """
            INSERT INTO scraper_extension_urls (url, site_id)
            VALUES (%s, (SELECT id FROM scraper_sites WHERE id = %s))
            ON CONFLICT (url) DO UPDATE
              SET done_at = NULL,
                  created_at = NOW(),
                  site_id = COALESCE(EXCLUDED.site_id, scraper_extension_urls.site_id)
            RETURNING id, url, site_id, created_at
            """,
            (url, site_id),
        )
        return dict(cur.fetchone())


def _resume(offre: OffreLue) -> str | None:
    lignes = [
        ("Entreprise", offre.company),
        ("Lieu", offre.location),
        ("Mode de travail", offre.workplace),
        ("Tarif", offre.rate),
        ("Contrat", offre.contract),
        ("Compétences", offre.skills),
    ]
    faits = "\n".join(f"{nom} : {valeur}" for nom, valeur in lignes if valeur)
    return "\n\n".join(bloc for bloc in (faits, offre.need) if bloc) or None


def mark_read(url: str, site_id: int | None = None, offre: OffreLue | None = None, expiree: bool = False) -> dict:
    """Page enregistrée par l'extension : elle sort de la liste et ses sources deviennent « Traitée ».

    Une source en analyse « manuel » (email des sources à traiter à la main) ou refusée (403) quitte cet état.
    Avec une offre, son contenu devient l'article de la source, ajoutée si elle manque.
    `expiree` : la page dit que l'offre n'est plus disponible, ses sources deviennent « Terminée ». Rien n'est ajouté.
    """
    if expiree:
        offre = None
    key = page_key(url)
    source_ajoutee = False
    with db_cursor() as cur:
        cur.execute("SELECT id, url FROM scraper_sites")
        sources = [row for row in cur.fetchall() if row["id"] == site_id or page_key(row["url"]) == key]
        if offre and not sources:
            cur.execute(
                """
                INSERT INTO scraper_sites (name, url, scraper_type) VALUES (%s, %s, 'generic')
                ON CONFLICT (url) DO UPDATE SET updated_at = NOW()
                RETURNING id, url
                """,
                (nom_source(url), url),
            )
            sources = [cur.fetchone()]
            source_ajoutee = True
        site_ids = [row["id"] for row in sources]
        cur.execute(
            """
            UPDATE scraper_sites
               SET last_scraped_at = NOW(), updated_at = NOW(),
                   manual_reason = NULL, manual_since = NULL, refused_at = NULL,
                   closed_at = CASE WHEN %s THEN COALESCE(closed_at, NOW()) END
             WHERE id = ANY(%s)
            """,
            (expiree, site_ids),
        )
    if offre:
        # L'adresse de la source, pas celle de la page : un second clic retrouve le même article.
        for source in sources:
            article = ScrapedArticle(title=offre.title, url=source["url"], insights=_resume(offre))
            service.enregistrer_articles(source["id"], [article])
    # Transaction à part : sans la table de collecte, la source est quand même traitée.
    try:
        with db_cursor() as cur:
            cur.execute("SELECT id, url, site_id FROM scraper_extension_urls WHERE done_at IS NULL")
            url_ids = [
                row["id"]
                for row in cur.fetchall()
                if (site_id and row["site_id"] == site_id) or page_key(row["url"]) == key
            ]
            cur.execute("UPDATE scraper_extension_urls SET done_at = NOW() WHERE id = ANY(%s)", (url_ids,))
    except UndefinedTable:
        logger.warning("Table scraper_extension_urls absente : migration 20261217 à appliquer")
    return {"site_ids": site_ids, "article": offre is not None, "source_added": source_ajoutee}


def mark_done(url_id: int) -> bool:
    with db_cursor() as cur:
        cur.execute(
            """
            UPDATE scraper_extension_urls SET done_at = COALESCE(done_at, NOW())
            WHERE id = %s RETURNING id
            """,
            (url_id,),
        )
        return cur.fetchone() is not None
