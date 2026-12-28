import json
import logging
from datetime import datetime, timezone

import psycopg2.extras

from app import alert_email as emails_offres, analyse_manuelle, fiches_mission, filtre_titre, source_refusee
from app.db import db_cursor
from app.scrapers.analyze import analyze_article_page
from app.llm_key_points import extract_key_points, normalize_key_points
from app.scrapers.base import ScrapedArticle
from app.scrapers import boamp, france_travail, sources_api
from app.scrapers.gartner import scrape_gartner_listing
from app.scrapers.generic import scrape_generic_listing
from app.scrapers.linkedin_links import cle_url, nom_source
from app.scrapers.linkedin_post import is_linkedin_post, scrape_linkedin_post
from app.scrapers.workday import est_workday, scrape_workday_listing
from app.scrapers.render import is_public_url
from app.sources_manuelles import refuser_si_manuelle
from app.scrapers.rss import scrape_rss_feed
from app.url_utils import canonical_article_url

logger = logging.getLogger(__name__)


def _normalize_keywords(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return [k.strip() for k in raw.split(",") if k.strip()]
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        seen: set[str] = set()
        for item in raw:
            k = str(item).strip()
            if not k:
                continue
            key = k.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(k)
        return out
    return []


def _row_to_site(row: dict) -> dict:
    mode = row.get("keywords_mode") or "any"
    if mode not in ("any", "all"):
        mode = "any"
    return {
        "id": row["id"],
        "name": row["name"],
        "url": row["url"],
        "scraper_type": row["scraper_type"],
        "enabled": row["enabled"],
        "last_scraped_at": row["last_scraped_at"],
        "created_at": row["created_at"],
        "article_count": row.get("article_count", 0),
        "parent_site_id": row.get("parent_site_id"),
        "keywords": _normalize_keywords(row.get("keywords")),
        "title_filter": filtre_titre.termes(row.get("title_filter")),
        "search_url": row.get("search_url") or None,
        "alert_email": row.get("alert_email") or None,
        # Le site a répondu 403 : voir app/source_refusee.py.
        "refused_at": row.get("refused_at"),
        # L'offre n'est plus disponible : voir app/offre_terminee.py.
        "closed_at": row.get("closed_at"),
        # Analyse « manuel » : raison, et depuis quand. Voir app/analyse_manuelle.py.
        "manual_reason": row.get("manual_reason") or None,
        "manual_since": row.get("manual_since"),
        # Vide : fréquence par défaut (app/frequence.py).
        "update_frequency": row.get("update_frequency"),
        "keywords_mode": mode,
    }


def list_sites() -> list[dict]:
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT s.*, COUNT(a.id)::int AS article_count
            FROM scraper_sites s
            LEFT JOIN scraper_articles a ON a.site_id = s.id
            GROUP BY s.id
            ORDER BY s.created_at DESC
            """
        )
        return [_row_to_site(row) for row in cur.fetchall()]


def get_site(site_id: int) -> dict | None:
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT s.*, COUNT(a.id)::int AS article_count
            FROM scraper_sites s
            LEFT JOIN scraper_articles a ON a.site_id = s.id
            WHERE s.id = %s
            GROUP BY s.id
            """,
            (site_id,),
        )
        row = cur.fetchone()
        return _row_to_site(row) if row else None


def create_site(
    name: str,
    url: str,
    scraper_type: str,
    enabled: bool,
    keywords: list[str] | None = None,
    keywords_mode: str = "any",
    title_filter: list[str] | None = None,
    update_frequency: dict | None = None,
    search_url: str | None = None,
    alert_email: str | None = None,
) -> dict:
    kw = _normalize_keywords(keywords)
    if scraper_type == "rss" and not kw:
        raise ValueError("Au moins un mot-clé est obligatoire pour un flux RSS")
    sources_api.valider_url(scraper_type, url)
    mode = keywords_mode if keywords_mode in ("any", "all") else "any"

    colonnes = ["name", "url", "scraper_type", "enabled", "keywords", "keywords_mode", "title_filter"]
    valeurs = [
        name,
        url,
        scraper_type,
        enabled,
        psycopg2.extras.Json(kw),
        mode,
        psycopg2.extras.Json(filtre_titre.termes(title_filter)),
    ]
    # Sans fréquence, la colonne garde null (défaut) : pas besoin de la nommer.
    if search_url:
        colonnes.append("search_url")
        valeurs.append(search_url)
    if alert_email:
        colonnes.append("alert_email")
        valeurs.append(alert_email)
    if update_frequency is not None:
        colonnes.append("update_frequency")
        valeurs.append(psycopg2.extras.Json(update_frequency))

    with db_cursor() as cur:
        cur.execute(
            f"INSERT INTO scraper_sites ({', '.join(colonnes)}) VALUES ({', '.join(['%s'] * len(valeurs))}) RETURNING *",
            valeurs,
        )
        row = cur.fetchone()
        return _row_to_site({**row, "article_count": 0})


def update_site(site_id: int, fields: dict) -> dict | None:
    allowed = {
        "name",
        "url",
        "scraper_type",
        "enabled",
        "keywords",
        "keywords_mode",
        "title_filter",
        "search_url",
        "alert_email",
    }
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    # Fréquence : null est une valeur (retour au défaut), pas un champ absent.
    if "update_frequency" in fields:
        frequence = fields["update_frequency"]
        updates["update_frequency"] = None if frequence is None else psycopg2.extras.Json(frequence)
    if not updates:
        return get_site(site_id)

    current = get_site(site_id)
    if not current:
        return None

    if "keywords" in updates:
        updates["keywords"] = _normalize_keywords(updates["keywords"])
        updates["keywords"] = psycopg2.extras.Json(updates["keywords"])

    if "search_url" in updates:
        # "" : URL de recherche retirée.
        updates["search_url"] = updates["search_url"] or None
        # Nouvelle URL de recherche : la source refusée (403) repart, le scrape suivant passe par elle.
        if updates["search_url"] and updates["search_url"] != current.get("search_url"):
            updates["refused_at"] = None

    if "alert_email" in updates:
        # "" : adresse retirée.
        updates["alert_email"] = updates["alert_email"] or None

    if "title_filter" in updates:
        updates["title_filter"] = psycopg2.extras.Json(filtre_titre.termes(updates["title_filter"]))

    if "keywords_mode" in updates and updates["keywords_mode"] not in ("any", "all"):
        updates["keywords_mode"] = "any"

    next_type = updates.get("scraper_type", current["scraper_type"])
    next_kw = (
        _normalize_keywords(fields.get("keywords"))
        if "keywords" in fields and fields.get("keywords") is not None
        else current.get("keywords") or []
    )
    if next_type == "rss" and not next_kw:
        raise ValueError("Au moins un mot-clé est obligatoire pour un flux RSS")
    if next_type == emails_offres.TYPE and not updates.get("alert_email", current.get("alert_email")):
        raise ValueError(emails_offres.ADRESSE_REQUISE)
    if "url" in updates or "scraper_type" in updates:
        sources_api.valider_url(next_type, updates.get("url", current["url"]))

    set_clause = ", ".join(f"{key} = %({key})s" for key in updates)
    updates["id"] = site_id

    with db_cursor() as cur:
        cur.execute(
            f"""
            UPDATE scraper_sites
            SET {set_clause}, updated_at = now()
            WHERE id = %(id)s
            RETURNING *
            """,
            updates,
        )
        row = cur.fetchone()
    # Relu après le commit : une autre connexion ne voit pas encore la modification dans la transaction.
    return get_site(site_id) if row else None


def delete_site(site_id: int) -> bool:
    with db_cursor() as cur:
        cur.execute("DELETE FROM scraper_sites WHERE id = %s RETURNING id", (site_id,))
        return cur.fetchone() is not None


def list_articles(
    site_id: int | None,
    limit: int,
    offset: int,
    *,
    q: str | None = None,
    keyword: str | None = None,
    has_analysis: bool | None = None,
    scraper_type: str | None = None,
    since_hours: int | None = None,
) -> tuple[list[dict], int]:
    params: list = []
    clauses: list[str] = []

    if site_id is not None:
        clauses.append("a.site_id = %s")
        params.append(site_id)

    q_clean = (q or "").strip()
    if q_clean:
        clauses.append("(a.title ILIKE %s OR COALESCE(a.insights, '') ILIKE %s OR a.url ILIKE %s)")
        like = f"%{q_clean}%"
        params.extend([like, like, like])

    kw_clean = (keyword or "").strip()
    if kw_clean:
        # Hors RSS, les mots-clés d'une source servent de catégorie (ex. « recrutement »).
        clauses.append(
            """(a.title ILIKE %s OR COALESCE(a.insights, '') ILIKE %s
                OR (s.scraper_type <> 'rss' AND EXISTS (
                    SELECT 1 FROM jsonb_array_elements_text(s.keywords) k
                    WHERE lower(k) = lower(%s))))"""
        )
        like_kw = f"%{kw_clean}%"
        params.extend([like_kw, like_kw, kw_clean])

    if has_analysis is True:
        clauses.append("a.analysis_json IS NOT NULL")
    elif has_analysis is False:
        clauses.append("a.analysis_json IS NULL")

    if scraper_type in ("generic", "gartner", "rss", *sources_api.TYPES, emails_offres.TYPE):
        clauses.append("s.scraper_type = %s")
        params.append(scraper_type)

    if since_hours is not None and since_hours > 0:
        clauses.append("a.scraped_at >= now() - (%s * interval '1 hour')")
        params.append(since_hours)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with db_cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*)::int AS total
            FROM scraper_articles a
            JOIN scraper_sites s ON s.id = a.site_id
            {where}
            """,
            params,
        )
        total = cur.fetchone()["total"]

        cur.execute(
            f"""
            SELECT a.*, s.name AS site_name, s.scraper_type AS site_scraper_type
            FROM scraper_articles a
            JOIN scraper_sites s ON s.id = a.site_id
            {where}
            ORDER BY a.scraped_at DESC
            LIMIT %s OFFSET %s
            """,
            [*params, limit, offset],
        )
        rows = cur.fetchall()
        return [dict(row) for row in rows], total


def get_article(article_id: int) -> dict | None:
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT a.*, s.name AS site_name
            FROM scraper_articles a
            JOIN scraper_sites s ON s.id = a.site_id
            WHERE a.id = %s
            """,
            (article_id,),
        )
        row = cur.fetchone()
        return dict(row) if row else None


async def _scrape_site_listing(site: dict, fetch_insights: bool) -> list[ScrapedArticle]:
    scraper_type = site["scraper_type"]
    list_url = site["url"]
    if scraper_type == "rss" and est_offres_internes(site):
        # Flux d'offres d'une page carrières (Engie…) : « recrutement », « interne » et la catégorie sont des
        # étiquettes, pas un filtre. Seul le filtre de titre trie les offres, comme pour une page HTML.
        filtre = filtre_titre.termes(site.get("title_filter"))
        articles = await scrape_rss_feed(list_url, keywords=[], sans_filtre=True)
        return [a for a in articles if filtre_titre.titre_retenu(a.title, filtre)] if filtre else articles
    if scraper_type == "rss":
        keywords = _normalize_keywords(site.get("keywords"))
        if not keywords:
            raise ValueError("Au moins un mot-clé est obligatoire pour un flux RSS")
        return await scrape_rss_feed(
            list_url,
            keywords=keywords,
            keywords_mode=site.get("keywords_mode") or "any",
        )
    # Filtre de titre (pages carrières) : appliqué avant d'ouvrir chaque lien.
    filtre = filtre_titre.termes(site.get("title_filter"))
    if scraper_type == france_travail.TYPE:
        return await france_travail.scrape_france_travail(
            list_url, garder=lambda titre: filtre_titre.titre_retenu(titre, filtre)
        )
    if scraper_type == boamp.TYPE:
        return await boamp.scrape_boamp(
            list_url,
            garder=lambda titre: filtre_titre.titre_retenu(titre, filtre),
            jours=boamp.jours_a_lire(site.get("last_scraped_at")),
        )
    if scraper_type == "gartner" or "gartner.com" in list_url:
        articles = await scrape_gartner_listing(list_url, fetch_insights=fetch_insights)
        return [a for a in articles if filtre_titre.titre_retenu(a.title, filtre)] if filtre else articles
    if is_linkedin_post(list_url):
        return await scrape_linkedin_post(list_url)
    # Workday : API JSON, l'URL de recherche d'abord (ses filtres), sinon l'URL de la source.
    url_recherche = site.get("search_url") if est_offres_internes(site) else None
    workday = next((u for u in (url_recherche, list_url) if est_workday(u)), None)
    if workday:
        return await scrape_workday_listing(workday, garder=lambda titre: filtre_titre.titre_retenu(titre, filtre))
    return await scrape_generic_listing(
        list_url,
        fetch_insights=fetch_insights,
        garder=lambda titre: filtre_titre.titre_retenu(titre, filtre),
        offres=est_offres_internes(site),
        url_recherche=site.get("search_url") if est_offres_internes(site) else None,
    )


async def _add_linked_sources(site: dict, articles: list[ScrapedArticle]) -> int:
    """Ajoute les URL citées par une source, avec ses mots-clés. Rend le nombre d'ajouts."""
    # Liens écrits par des tiers, que le serveur ouvrira : jamais d'adresse interne.
    urls = [url for article in articles for url in article.links if await is_public_url(url)]
    if not urls:
        return 0

    added = 0
    with db_cursor() as cur:
        cur.execute("SELECT url FROM scraper_sites")
        connues = {cle_url(row["url"]) for row in cur.fetchall()}
        for url in urls:
            if cle_url(url) in connues:
                continue
            connues.add(cle_url(url))
            cur.execute(
                """
                INSERT INTO scraper_sites (name, url, scraper_type, keywords, parent_site_id)
                VALUES (%s, %s, 'generic', %s, %s)
                ON CONFLICT (url) DO NOTHING
                """,
                (nom_source(url), url, psycopg2.extras.Json(site["keywords"]), site["id"]),
            )
            added += cur.rowcount
    return added


def enregistrer_articles(site_id: int, articles: list[ScrapedArticle]) -> tuple[int, int]:
    new_count = 0
    updated_count = 0
    now = datetime.now(timezone.utc)

    with db_cursor() as cur:
        cur.execute(
            "SELECT id, title, insights, url FROM scraper_articles WHERE site_id = %s",
            (site_id,),
        )
        by_canonical: dict[str, dict] = {}
        for row in cur.fetchall():
            by_canonical[canonical_article_url(row["url"])] = dict(row)

        for article in articles:
            canon = canonical_article_url(article.url)
            article.url = canon
            existing = by_canonical.get(canon)
            if existing:
                changed = (
                    existing["title"] != article.title
                    or (article.insights and existing["insights"] != article.insights)
                )
                if changed:
                    cur.execute(
                        """
                        UPDATE scraper_articles
                        SET title = %s, url = %s, insights = COALESCE(%s, insights),
                            published_at = COALESCE(published_at, %s), scraped_at = %s
                        WHERE id = %s
                        """,
                        (article.title, canon, article.insights, article.published_at, now, existing["id"]),
                    )
                    updated_count += 1
                    by_canonical[canon] = {**existing, "title": article.title, "insights": article.insights}
            else:
                cur.execute(
                    """
                    INSERT INTO scraper_articles (site_id, title, url, insights, published_at, scraped_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        site_id,
                        article.title,
                        canon,
                        article.insights,
                        article.published_at,
                        now,
                    ),
                )
                row_id = cur.fetchone()["id"]
                new_count += 1
                by_canonical[canon] = {
                    "id": row_id,
                    "title": article.title,
                    "insights": article.insights,
                    "url": canon,
                }

        cur.execute(
            "UPDATE scraper_sites SET last_scraped_at = %s, updated_at = %s WHERE id = %s",
            (now, now, site_id),
        )

    return new_count, updated_count


def supprimer_articles(site_id: int, ids: list[int] | None) -> int:
    """Supprime des articles d'une source : ceux de `ids`, ou tous quand `ids` est None. Rend le nombre supprimé.
    Un id d'une autre source est ignoré."""
    with db_cursor() as cur:
        if ids is None:
            cur.execute("DELETE FROM scraper_articles WHERE site_id = %s", (site_id,))
        elif not ids:
            return 0
        else:
            cur.execute(
                "DELETE FROM scraper_articles WHERE site_id = %s AND id = ANY(%s)",
                (site_id, list(ids)),
            )
        return cur.rowcount


def dedupe_articles(site_id: int | None = None) -> dict:
    """Supprime les doublons (URL canonique, puis titre identique) en gardant la plus ancienne ligne."""
    removed_url = 0
    removed_title = 0

    with db_cursor() as cur:
        where = ""
        params: list = []
        if site_id is not None:
            where = "WHERE site_id = %s"
            params.append(site_id)

        cur.execute(
            f"""
            SELECT id, site_id, title, url
            FROM scraper_articles
            {where}
            ORDER BY id ASC
            """,
            params,
        )
        rows = cur.fetchall()

        seen_canon: dict[tuple[int, str], int] = {}
        delete_ids: set[int] = set()

        for row in rows:
            key = (row["site_id"], canonical_article_url(row["url"]))
            if key in seen_canon:
                delete_ids.add(row["id"])
                removed_url += 1
            else:
                seen_canon[key] = row["id"]

        remaining = [r for r in rows if r["id"] not in delete_ids]
        seen_title: dict[tuple[int, str], int] = {}
        for row in remaining:
            title_key = (row["site_id"], (row["title"] or "").strip().lower())
            if not title_key[1]:
                continue
            if title_key in seen_title:
                delete_ids.add(row["id"])
                removed_title += 1
            else:
                seen_title[title_key] = row["id"]

        for aid in delete_ids:
            cur.execute("DELETE FROM scraper_articles WHERE id = %s", (aid,))

    return {
        "removed_duplicates": len(delete_ids),
        "removed_by_url": removed_url,
        "removed_by_title": removed_title,
    }


async def scrape_site(site_id: int, fetch_insights: bool = True) -> dict:
    site = get_site(site_id)
    if not site:
        raise ValueError("Site not found")
    emails_offres.refuser_si_email(site)
    # collective.work… : bloqué depuis le serveur, la page se relit à la main.
    refuser_si_manuelle(site["url"])
    source_refusee.refuser_si_bloquee(site)

    try:
        articles = await _scrape_site_listing(site, fetch_insights=fetch_insights)
    except Exception as exc:
        # 403 : la source passe « refusée » et ne sera plus relancée tant qu'aucune URL de recherche ne la débloque.
        if source_refusee.est_un_refus(exc):
            source_refusee.noter(site_id, refusee=True)
        raise
    if site.get("refused_at"):
        source_refusee.noter(site_id, refusee=False)
    if site.get("manual_reason"):
        analyse_manuelle.lever(site_id)
    # Avant les articles : en cas d'échec ici, la source reste à traiter et peut être relancée.
    new_sources = await _add_linked_sources(site, articles)
    new_count, updated_count = enregistrer_articles(site_id, articles)
    offres = None
    if est_offres_internes(site):
        relues = await _relire_offres(site_id)
        offres = relues and {**relues, "fiches": await fiches_mission.creer_fiches(site_id)}
    return {
        "site_id": site_id,
        "new_articles": new_count,
        "updated_articles": updated_count,
        "total_found": len(articles),
        "new_sources": new_sources,
        "author": next((a.author for a in articles if a.author), None),
        "offres": offres,
    }


# Au-delà, la suite attend le scrape suivant : chaque offre coûte un chargement de page et un appel au LLM.
OFFRES_PAR_SCRAPE = 20


def est_offres_internes(site: dict) -> bool:
    """Site carrières d'une société : mots-clés « recrutement » et « interne ». Ses articles sont des offres."""
    mots = {str(m).strip().lower() for m in (site.get("keywords") or [])}
    return {"recrutement", "interne"} <= mots


async def _relire_offres(site_id: int) -> dict:
    """Relit les offres dont la page n'a jamais été chargée : le texte de la mission s'enregistre sur l'article.
    Une offre en échec n'arrête pas les suivantes ; elle sera reprise au scrape suivant."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT id, title FROM scraper_articles
            WHERE site_id = %s
              AND (analysis_json IS NULL OR COALESCE((analysis_json->>'http_status')::int, 0) = 0)
            ORDER BY scraped_at DESC, id DESC
            LIMIT %s
            """,
            (site_id, OFFRES_PAR_SCRAPE),
        )
        a_relire = [dict(row) for row in cur.fetchall()]
    bilan = {"relues": 0, "avec_texte": 0, "echecs": []}
    for offre in a_relire:
        try:
            resultat = await analyze_article(offre["id"], persist=True, refetch=True)
        except Exception as exc:
            logger.warning("Relecture de l'offre %s impossible : %s", offre["id"], exc)
            bilan["echecs"].append(f"{offre['title']} : {exc}")
            continue
        bilan["relues"] += 1
        if resultat.get("sections"):
            bilan["avec_texte"] += 1
    return bilan


def _field_aliases(key: str) -> list[str]:
    if key.startswith("auto_"):
        bare = key[5:]
        return [key, bare] if bare else [key]
    return [key, f"auto_{key}"]


def _field_value(fields: list[dict], key: str) -> str | None:
    aliases = set(_field_aliases(key))
    for row in fields:
        if row.get("key") in aliases and row.get("value") is not None:
            return str(row["value"])
    return None


def _field_confidence(fields: list[dict], key: str) -> float:
    aliases = set(_field_aliases(key))
    for row in fields:
        if row.get("key") in aliases:
            return float(row.get("confidence") or 0)
    return 0.0


def _persist_analysis(
    article_id: int,
    fields: list[dict],
    analysis_payload: dict,
    *,
    force_columns: bool = False,
) -> None:
    published_raw = _field_value(fields, "published_at")
    insights = _field_value(fields, "insights")
    title = _field_value(fields, "title")
    title_conf = _field_confidence(fields, "title")
    now = datetime.now(timezone.utc)

    published_at = None
    if published_raw:
        try:
            published_at = datetime.fromisoformat(published_raw.replace("Z", "+00:00"))
        except ValueError:
            published_at = None

    analysis_json = json.loads(
        json.dumps(analysis_payload, default=lambda o: o.isoformat() if isinstance(o, datetime) else str(o))
    )

    apply_title = title if (force_columns or title_conf >= 0.9) else None

    with db_cursor() as cur:
        if force_columns:
            cur.execute(
                """
                UPDATE scraper_articles
                SET
                  published_at = COALESCE(%s, published_at),
                  insights = COALESCE(%s, insights),
                  title = COALESCE(%s, title),
                  analysis_json = %s,
                  scraped_at = %s
                WHERE id = %s
                """,
                (
                    published_at,
                    insights,
                    apply_title,
                    psycopg2.extras.Json(analysis_json),
                    now,
                    article_id,
                ),
            )
        else:
            cur.execute(
                """
                UPDATE scraper_articles
                SET
                  published_at = COALESCE(%s, published_at),
                  insights = COALESCE(%s, insights),
                  title = CASE WHEN %s AND %s IS NOT NULL THEN %s ELSE title END,
                  analysis_json = %s,
                  scraped_at = %s
                WHERE id = %s
                """,
                (
                    published_at,
                    insights,
                    title_conf >= 0.9,
                    title,
                    title,
                    psycopg2.extras.Json(analysis_json),
                    now,
                    article_id,
                ),
            )


def _normalize_analysis_field(row: dict) -> dict:
    key = (row.get("key") or "").strip()
    if not key:
        raise ValueError("Chaque champ doit avoir une clé non vide")
    try:
        confidence = float(row.get("confidence", 1.0))
    except (TypeError, ValueError):
        confidence = 1.0
    confidence = max(0.0, min(1.0, confidence))
    value = row.get("value")
    if value == "":
        value = None
    normalized: dict = {
        "key": key,
        "label": (row.get("label") or key).strip(),
        "value": value,
        "source": (row.get("source") or "manual").strip(),
        "confidence": round(confidence, 2),
    }
    raw = row.get("raw")
    if raw:
        normalized["raw"] = str(raw).strip()
    return normalized


def update_article_analysis_fields(article_id: int, fields: list[dict]) -> dict:
    article = get_article(article_id)
    if not article:
        raise ValueError("Article not found")

    normalized = [_normalize_analysis_field(f) for f in fields]
    now = datetime.now(timezone.utc)

    base = article.get("analysis_json") or {}
    if isinstance(base, str):
        base = json.loads(base)

    result = {
        "article_id": article_id,
        "url": article["url"],
        "analyzed_at": now,
        "persisted": True,
        "http_status": base.get("http_status", 200),
        "fields": normalized,
        "dates_found": base.get("dates_found") or [],
        "sections": base.get("sections") or [],
        "tags": base.get("tags") or [],
        "warnings": base.get("warnings") or [],
        "key_points": base.get("key_points"),
    }

    _persist_analysis(article_id, normalized, result, force_columns=True)
    return result


def update_article_analysis_key_points(article_id: int, key_points: dict) -> dict:
    article = get_article(article_id)
    if not article:
        raise ValueError("Article not found")

    now = datetime.now(timezone.utc)
    base = article.get("analysis_json") or {}
    if isinstance(base, str):
        base = json.loads(base)
    if not isinstance(base, dict):
        base = {}

    normalized_kp = normalize_key_points(key_points, source="manual")
    fields = base.get("fields") or []
    if not isinstance(fields, list):
        fields = []

    result = {
        "article_id": article_id,
        "url": article["url"],
        "analyzed_at": now,
        "persisted": True,
        "http_status": base.get("http_status", 200),
        "fields": fields,
        "dates_found": base.get("dates_found") or [],
        "sections": base.get("sections") or [],
        "tags": base.get("tags") or [],
        "warnings": base.get("warnings") or [],
        "key_points": normalized_kp,
    }

    _persist_analysis(article_id, fields if fields else [], result, force_columns=True)
    return result


def _page_disparue(warnings: list) -> bool:
    """410 Gone : l'offre n'existe plus, l'article doit être retiré."""
    return any("HTTP 410" in str(w) for w in warnings)


async def analyze_article(
    article_id: int,
    persist: bool = True,
    *,
    refetch: bool = False,
) -> dict:
    """Analyse un article pour points clés LLM + métadonnées.

    Par défaut : utilise le contenu déjà en BDD (title / insights), sans re-télécharger
    la page source (évite les 403 Reddit/Gartner depuis IP datacenter).
    refetch=True tente d’enrichir via HTML live, en soft-fail si le site bloque.
    """
    article = get_article(article_id)
    if not article:
        raise ValueError("Article not found")

    analyzed_at = datetime.now(timezone.utc)
    base = article.get("analysis_json") or {}
    if isinstance(base, str):
        try:
            base = json.loads(base)
        except json.JSONDecodeError:
            base = {}
    if not isinstance(base, dict):
        base = {}

    stored_insights = (article.get("insights") or "").strip()
    stored_title = (article.get("title") or "").strip()
    warnings: list[str] = []

    fields: list = list(base.get("fields") or []) if isinstance(base.get("fields"), list) else []
    dates_found: list = list(base.get("dates_found") or []) if isinstance(base.get("dates_found"), list) else []
    sections: list = list(base.get("sections") or []) if isinstance(base.get("sections"), list) else []
    tags: list = list(base.get("tags") or []) if isinstance(base.get("tags"), list) else []
    http_status = int(base.get("http_status") or 0)

    if refetch:
        try:
            payload = await analyze_article_page(str(article["url"]))
        except Exception as exc:
            logger.warning("Analyze refetch failed for article %s: %s", article_id, exc)
            payload = {
                "http_status": 0,
                "fields": [],
                "dates_found": [],
                "sections": [],
                "tags": [],
                "warnings": [f"Impossible de recharger la page : {exc}"],
            }
        page_warnings = list(payload.get("warnings") or [])
        if _page_disparue(page_warnings):
            supprimer_articles(int(article["site_id"]), [article_id])
            return {
                "article_id": article_id,
                "url": article["url"],
                "analyzed_at": analyzed_at,
                "persisted": False,
                "http_status": 410,
                "fields": [],
                "dates_found": [],
                "sections": [],
                "tags": [],
                "warnings": page_warnings,
                "key_points": None,
                "supprime": True,
            }
        fetch_failed = any("Impossible de charger" in str(w) or "Impossible de recharger" in str(w) for w in page_warnings)
        if fetch_failed and stored_insights:
            warnings.extend(page_warnings)
            warnings.append(
                "Analyse basée sur le contenu déjà scrapé (insights en BDD) — page source inaccessible."
            )
        elif fetch_failed and not stored_insights:
            warnings.extend(page_warnings)
        else:
            fields = payload.get("fields") or fields
            dates_found = payload.get("dates_found") or dates_found
            sections = payload.get("sections") or sections
            tags = payload.get("tags") or tags
            http_status = int(payload.get("http_status") or http_status)
            warnings.extend(page_warnings)
    else:
        warnings.append(
            "Analyse sur contenu déjà en BDD (pas de re-téléchargement de la page source)."
        )

    insights_from_fields = _field_value(fields, "insights") if fields else None
    insights_text = (
        stored_insights
        or (insights_from_fields or "").strip()
        or ""
    )
    title_text = (
        stored_title
        or (_field_value(fields, "title") if fields else None)
        or ""
    )

    if not insights_text and not title_text:
        raise ValueError(
            "Aucun contenu à analyser (insights / titre vides). "
            "Relancez un scrape quand le site est accessible, ou ajoutez des insights manuellement."
        )

    key_points = await extract_key_points(
        title=str(title_text),
        url=str(article["url"]),
        insights=insights_text,
        sections=sections if isinstance(sections, list) else [],
    )

    if key_points.get("source") == "heuristic":
        warnings.append(
            "Points clés en mode heuristique — définis OPENAI_API_KEY sur site-scraper pour l’analyse LLM."
        )

    result = {
        "article_id": article_id,
        "url": article["url"],
        "analyzed_at": analyzed_at,
        "persisted": False,
        "http_status": http_status,
        "fields": fields,
        "dates_found": dates_found,
        "sections": sections,
        "tags": tags or key_points.get("tags") or [],
        "warnings": warnings,
        "key_points": key_points,
        "supprime": False,
    }

    if persist and (
        result["fields"]
        or result["dates_found"]
        or result["sections"]
        or result["key_points"]
    ):
        result["persisted"] = True
        _persist_analysis(article_id, result["fields"], result)

    return result


async def scrape_all_enabled(fetch_insights: bool = True) -> list[dict]:
    with db_cursor() as cur:
        cur.execute(f"SELECT s.* FROM scraper_sites s WHERE s.enabled AND {emails_offres.SQL_PAS_EMAIL} ORDER BY s.id")
        sites = cur.fetchall()

    results = []
    for site in sites:
        try:
            result = await scrape_site(site["id"], fetch_insights=fetch_insights)
            results.append(result)
        except Exception as exc:
            logger.exception("Scrape failed for site %s: %s", site["id"], exc)
            results.append(
                {
                    "site_id": site["id"],
                    "error": str(exc),
                    "new_articles": 0,
                    "updated_articles": 0,
                    "total_found": 0,
                }
            )
    return results
