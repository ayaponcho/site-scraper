from app.db import db_cursor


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
