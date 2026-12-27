"""Passage quotidien de la veille, à 9 h 30 (Maurice) : scrape les derniers ajouts encore « À traiter »."""
import asyncio
import logging
from datetime import date, datetime, time, timedelta, timezone

import psycopg2.extras
from fastapi import HTTPException

from app import service
from app.db import db_cursor
from app.scrape_errors import rethrow_as_http
from app.alert_email import SQL_PAS_EMAIL
from app.scrapers.france_travail import SQL_PAS_FRANCE_TRAVAIL
from app.scrapers.linkedin_post import is_linkedin_post
from app.analyse_manuelle import SQL_PAS_EN_MANUEL
from app.source_refusee import SQL_PAS_REFUSEE
from app.sources_manuelles import SQL_PAS_MANUELLE

logger = logging.getLogger(__name__)

# UTC+4 toute l'année : pas de base de fuseaux à installer dans l'image.
MAURICE = timezone(timedelta(hours=4), "Indian/Mauritius")
HEURE = time(9, 30)
EXPRESSION = f"{HEURE.minute} {HEURE.hour} * * *"
NOM = "Veille — scraper les sources à traiter"
QUANTITE_MAX = 50
PAUSE_SECONDES = 30
# Une source qui ne répond plus ne doit pas bloquer les suivantes.
DELAI_MAX_SOURCE = 600

# Copie de backend/migrations/20261217_scraper_cron.sql, sans effet si les tables existent.
TABLES_SQL = """
CREATE TABLE IF NOT EXISTS public.scraper_cron (
  id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  quantite INTEGER NOT NULL DEFAULT 2 CHECK (quantite BETWEEN 1 AND 50),
  dernier_jour DATE NOT NULL,
  origine TEXT,
  debut TIMESTAMPTZ,
  fin TIMESTAMPTZ,
  resultats JSONB NOT NULL DEFAULT '[]'::jsonb
);
CREATE TABLE IF NOT EXISTS public.scraper_cron_essais (
  site_id INTEGER PRIMARY KEY REFERENCES public.scraper_sites(id) ON DELETE CASCADE,
  essaye_le TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

# Rotation : une page carrières déjà scrapée repasse après ce délai. Les autres sources ne repassent pas.
MOT_CLE_ROTATION = "recrutement"
JOURS_ROTATION = 7
_A_REPRENDRE = (
    "(s.last_scraped_at < now() - make_interval(days => %(jours_rotation)s)"
    " AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(s.keywords) k"
    " WHERE lower(k) = %(mot_cle_rotation)s))"
)
_PARAMS_REPRISE = {"jours_rotation": JOURS_ROTATION, "mot_cle_rotation": MOT_CLE_ROTATION}

_boucle: asyncio.Task | None = None
_passage: asyncio.Task | None = None


def _maintenant() -> datetime:
    return datetime.now(MAURICE)


def dernier_jour_du(maintenant: datetime) -> date:
    """Jour du dernier passage qui aurait dû avoir lieu."""
    local = maintenant.astimezone(MAURICE)
    return local.date() if local.time() >= HEURE else local.date() - timedelta(days=1)


def prochain_passage(maintenant: datetime) -> datetime:
    jour = dernier_jour_du(maintenant) + timedelta(days=1)
    return datetime.combine(jour, HEURE, MAURICE)


def preparer() -> None:
    """Au démarrage. L'installation n'est pas un passage manqué : le premier a lieu au prochain 9 h 30."""
    with db_cursor() as cur:
        cur.execute(TABLES_SQL)
        cur.execute(
            "INSERT INTO scraper_cron (id, dernier_jour) VALUES (1, %s) ON CONFLICT (id) DO NOTHING",
            (dernier_jour_du(_maintenant()),),
        )
        # Un passage sans fin à ce stade a été coupé par le redémarrage.
        cur.execute("UPDATE scraper_cron SET fin = now() WHERE debut IS NOT NULL AND fin IS NULL")


def _en_cours() -> bool:
    # En mémoire : le service tourne dans un seul processus, et une panne de base ne peut pas le bloquer.
    return _passage is not None and not _passage.done()


def etat() -> dict:
    with db_cursor() as cur:
        cur.execute(
            f"""
            SELECT quantite, origine, debut, fin, resultats,
                   (SELECT count(*)::int FROM scraper_sites s
                    WHERE s.enabled AND s.last_scraped_at IS NULL AND {SQL_PAS_MANUELLE} AND {SQL_PAS_REFUSEE} AND {SQL_PAS_EN_MANUEL} AND {SQL_PAS_FRANCE_TRAVAIL} AND {SQL_PAS_EMAIL}) AS a_traiter,
                   (SELECT count(*)::int FROM scraper_sites s
                    WHERE s.enabled AND {_A_REPRENDRE} AND {SQL_PAS_MANUELLE} AND {SQL_PAS_REFUSEE} AND {SQL_PAS_EN_MANUEL} AND {SQL_PAS_FRANCE_TRAVAIL} AND {SQL_PAS_EMAIL}) AS a_reprendre
            FROM scraper_cron WHERE id = 1
            """,
            _PARAMS_REPRISE,
        )
        row = dict(cur.fetchone())
    return {
        **row,
        "nom": NOM,
        "cron": EXPRESSION,
        "en_cours": _en_cours(),
        "active": _boucle is not None and not _boucle.done(),
        "prochain": prochain_passage(_maintenant()),
    }


def regler(quantite: int) -> None:
    with db_cursor() as cur:
        cur.execute("UPDATE scraper_cron SET quantite = %s WHERE id = 1", (quantite,))


def _reserver(origine: str, jour: date | None = None) -> bool:
    """Note le début du passage. Faux pour le cron si le jour est déjà fait."""
    with db_cursor() as cur:
        cur.execute(
            """
            UPDATE scraper_cron
            SET origine = %(origine)s, debut = now(), fin = NULL, resultats = '[]'::jsonb,
                dernier_jour = COALESCE(%(jour)s::date, dernier_jour)
            WHERE id = 1 AND (%(jour)s::date IS NULL OR dernier_jour < %(jour)s::date)
            RETURNING id
            """,
            {"origine": origine, "jour": jour},
        )
        return cur.fetchone() is not None


def _choisir() -> list[dict]:
    """Derniers ajouts jamais essayés d'abord. Ensuite, du plus ancien au plus récent : les ajouts en
    échec et les pages carrières (mot-clé « recrutement ») à reprendre, pour faire tourner la liste."""
    with db_cursor() as cur:
        cur.execute(
            f"""
            SELECT s.id, s.name, s.url
            FROM scraper_sites s
            LEFT JOIN scraper_cron_essais e ON e.site_id = s.id
            WHERE s.enabled AND (s.last_scraped_at IS NULL OR {_A_REPRENDRE}) AND {SQL_PAS_MANUELLE} AND {SQL_PAS_REFUSEE} AND {SQL_PAS_EN_MANUEL} AND {SQL_PAS_FRANCE_TRAVAIL} AND {SQL_PAS_EMAIL}
            ORDER BY (s.last_scraped_at IS NOT NULL OR e.essaye_le IS NOT NULL),
                     COALESCE(e.essaye_le, s.last_scraped_at) ASC,
                     s.created_at DESC, s.id DESC
            LIMIT (SELECT quantite FROM scraper_cron WHERE id = 1)
            """,
            _PARAMS_REPRISE,
        )
        return [dict(row) for row in cur.fetchall()]


def _noter_essai(site_id: int) -> None:
    with db_cursor() as cur:
        cur.execute(
            """
            INSERT INTO scraper_cron_essais (site_id) SELECT id FROM scraper_sites WHERE id = %s
            ON CONFLICT (site_id) DO UPDATE SET essaye_le = now()
            """,
            (site_id,),
        )


def _enregistrer(resultats: list[dict], *, termine: bool) -> None:
    with db_cursor() as cur:
        cur.execute(
            """
            UPDATE scraper_cron
            SET resultats = %s, fin = CASE WHEN %s THEN now() END
            WHERE id = 1
            """,
            (psycopg2.extras.Json(resultats), termine),
        )


def _texte_erreur(exc: Exception) -> str:
    if isinstance(exc, asyncio.TimeoutError):
        return f"Abandon après {DELAI_MAX_SOURCE // 60} minutes"
    try:
        rethrow_as_http(exc)
    except HTTPException as http_exc:
        return str(http_exc.detail)
    return str(exc)


async def _scraper(site: dict) -> dict:
    """Même traitement que le bouton « Scraper » d'une source."""
    resultat = {
        "site_id": site["id"],
        "nom": site["name"],
        "url": site["url"],
        "ok": False,
        "erreur": None,
        "nouveaux": 0,
        "auteur": None,
    }
    try:
        _noter_essai(site["id"])
        r = await asyncio.wait_for(service.scrape_site(site["id"]), DELAI_MAX_SOURCE)
    except Exception as exc:
        logger.warning("Cron veille : source %s en échec : %s", site["id"], exc)
        return {**resultat, "erreur": _texte_erreur(exc)}
    auteur = r["author"] if is_linkedin_post(site["url"]) else None
    return {**resultat, "ok": True, "nouveaux": r["new_articles"], "auteur": auteur and auteur["name"]}


async def _passer() -> None:
    resultats: list[dict] = []
    try:
        for site in _choisir():
            resultats.append(await _scraper(site))
            _enregistrer(resultats, termine=False)
    finally:
        _enregistrer(resultats, termine=True)


def _lancer(origine: str, jour: date | None = None) -> bool:
    global _passage
    if _en_cours() or not _reserver(origine, jour):
        return False
    _passage = asyncio.create_task(_passer())
    _passage.add_done_callback(_signaler_echec)
    return True


def _signaler_echec(tache: asyncio.Task) -> None:
    if not tache.cancelled() and tache.exception():
        logger.error("Passage de la veille interrompu", exc_info=tache.exception())


def forcer() -> bool:
    """Faux si un passage est déjà en cours. Ne remplace pas le passage de 9 h 30."""
    return _lancer("manuel")


async def _surveiller() -> None:
    """Passe à 9 h 30, ou au retour du service s'il était arrêté à ce moment-là."""
    pret = False
    while True:
        try:
            if not pret:
                preparer()
                pret = True
            _lancer("cron", dernier_jour_du(_maintenant()))
        except Exception:
            logger.exception("Cron veille : nouvel essai dans %s s", PAUSE_SECONDES)
        await asyncio.sleep(PAUSE_SECONDES)


def demarrer() -> None:
    global _boucle
    _boucle = asyncio.create_task(_surveiller())


async def arreter() -> None:
    taches = [t for t in (_boucle, _passage) if t and not t.done()]
    for tache in taches:
        tache.cancel()
    await asyncio.gather(*taches, return_exceptions=True)
