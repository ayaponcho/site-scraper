"""Fréquence de mise à jour de chaque source : le planificateur scrape une source à chacun de ses créneaux.

Une fréquence se lit à l'heure de Maurice (UTC+4, comme le passage quotidien) :
- ``{"mode": "hebdomadaire", "jours": [2], "heure": "06:00"}`` : jours ISO, 1 = lundi … 7 = dimanche ;
- ``{"mode": "quotidienne", "heure": "06:00"}`` ;
- ``{"mode": "aucune"}`` : jamais de mise à jour automatique.

Colonne vide : la fréquence par défaut. Une page carrières (mots-clés « recrutement » et « interne ») est mise
à jour chaque mardi à 6 h, une recherche France Travail ou BOAMP chaque jour à 6 h ; les autres sources n'en ont pas (bouton « Scraper » ou passage quotidien).

Une source lue par une API (app/scrapers/sources_api.py) passe une seule fois par jour : pas de mise à jour automatique si elle a déjà été lue ce
jour-là (heure de Maurice), et le passage quotidien général l'ignore.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, time, timedelta

from app import cron, service
from app.db import db_cursor
from app.scrapers import sources_api
from app.scrapers.linkedin_post import is_linkedin_post
from app.analyse_manuelle import SQL_PAS_EN_MANUEL
from app.source_refusee import SQL_PAS_REFUSEE
from app.alert_email import SQL_PAS_EMAIL
from app.sources_manuelles import SQL_PAS_MANUELLE

logger = logging.getLogger(__name__)

NOM = "Veille — mises à jour planifiées des sources"
DEFAUT_PAGE_CARRIERES = {"mode": "hebdomadaire", "jours": [2], "heure": "06:00"}
DEFAUT_API = {"mode": "quotidienne", "heure": "06:00"}
MOTS_CLES_PAGE_CARRIERES = ("recrutement", "interne")
PAUSE_SECONDES = 60

TABLES_SQL = """
ALTER TABLE public.scraper_sites ADD COLUMN IF NOT EXISTS update_frequency jsonb;
CREATE TABLE IF NOT EXISTS public.scraper_frequences (
  site_id INTEGER PRIMARY KEY REFERENCES public.scraper_sites(id) ON DELETE CASCADE,
  creneau TIMESTAMPTZ NOT NULL,
  debut TIMESTAMPTZ,
  fin TIMESTAMPTZ,
  ok BOOLEAN,
  erreur TEXT,
  nouveaux INTEGER NOT NULL DEFAULT 0,
  auteur TEXT
);
"""

_HEURE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

_boucle: asyncio.Task | None = None
_passage: asyncio.Task | None = None


def ensure_tables() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(TABLES_SQL)
    except Exception:
        logger.exception("Colonne scraper_sites.update_frequency ou table scraper_frequences non créée")


def valider(brut) -> dict | None:
    """Fréquence propre, ou ValueError. None : revenir à la fréquence par défaut."""
    if brut is None:
        return None
    if not isinstance(brut, dict):
        raise ValueError("Fréquence illisible")
    mode = brut.get("mode")
    if mode == "aucune":
        return {"mode": "aucune"}
    heure = str(brut.get("heure") or "")
    if not _HEURE.match(heure):
        raise ValueError("Heure attendue au format HH:MM")
    if mode == "quotidienne":
        return {"mode": "quotidienne", "heure": heure}
    if mode == "hebdomadaire":
        jours = sorted({int(j) for j in brut.get("jours") or [] if str(j).isdigit() and 1 <= int(j) <= 7})
        if not jours:
            raise ValueError("Choisir au moins un jour de la semaine")
        return {"mode": "hebdomadaire", "jours": jours, "heure": heure}
    raise ValueError("Mode de fréquence inconnu (hebdomadaire, quotidienne ou aucune)")


def est_page_carrieres(keywords) -> bool:
    mots = {str(k).strip().lower() for k in keywords or []}
    return all(m in mots for m in MOTS_CLES_PAGE_CARRIERES)


def effective(frequence, keywords, scraper_type: str | None = None) -> dict | None:
    """Fréquence appliquée : celle de la source, sinon le défaut. None : pas de mise à jour automatique."""
    try:
        propre = valider(frequence)
    except ValueError:
        propre = None
    if propre is None and scraper_type in sources_api.TYPES:
        return dict(DEFAUT_API)
    if propre is None:
        return dict(DEFAUT_PAGE_CARRIERES) if est_page_carrieres(keywords) else None
    return None if propre["mode"] == "aucune" else propre


def _jours(frequence: dict) -> set[int]:
    return set(range(1, 8)) if frequence["mode"] == "quotidienne" else set(frequence["jours"])


def _a_l_heure(jour: date, frequence: dict) -> datetime:
    h, m = (int(x) for x in frequence["heure"].split(":"))
    return datetime.combine(jour, time(h, m), cron.MAURICE)


def dernier_creneau(frequence: dict, maintenant: datetime) -> datetime:
    """Dernier créneau passé ou en cours (au plus 7 jours en arrière)."""
    local = maintenant.astimezone(cron.MAURICE)
    for recul in range(8):
        jour = local.date() - timedelta(days=recul)
        creneau = _a_l_heure(jour, frequence)
        if jour.isoweekday() in _jours(frequence) and creneau <= local:
            return creneau
    raise ValueError("Fréquence sans jour")


def prochain_creneau(frequence: dict, maintenant: datetime) -> datetime:
    local = maintenant.astimezone(cron.MAURICE)
    for avance in range(8):
        jour = local.date() + timedelta(days=avance)
        creneau = _a_l_heure(jour, frequence)
        if jour.isoweekday() in _jours(frequence) and creneau > local:
            return creneau
    raise ValueError("Fréquence sans jour")


def _sources() -> list[dict]:
    with db_cursor() as cur:
        cur.execute(
            f"""
            SELECT s.id, s.name, s.url, s.scraper_type, s.keywords, s.update_frequency, s.created_at, s.last_scraped_at,
                   f.creneau, f.debut, f.fin, f.ok, f.erreur, f.nouveaux, f.auteur
            FROM scraper_sites s
            LEFT JOIN scraper_frequences f ON f.site_id = s.id
            WHERE s.enabled AND {SQL_PAS_MANUELLE} AND {SQL_PAS_REFUSEE} AND {SQL_PAS_EN_MANUEL} AND {SQL_PAS_EMAIL}
            ORDER BY s.name
            """
        )
        return [dict(row) for row in cur.fetchall()]


def a_scraper(source: dict, maintenant: datetime) -> datetime | None:
    """Créneau à rattraper, ou None. Une source ajoutée, ou déjà scrapée (bouton, passage quotidien) après le
    dernier créneau attend le suivant : pas de rafale de rattrapage au déploiement."""
    frequence = effective(source.get("update_frequency"), source.get("keywords"), source.get("scraper_type"))
    if not frequence:
        return None
    creneau = dernier_creneau(frequence, maintenant)
    if source.get("scraper_type") in sources_api.TYPES and _deja_lue_ce_jour(source, maintenant):
        return None
    reference = max(d for d in (source.get("creneau"), source.get("last_scraped_at"), source["created_at"]) if d)
    return creneau if creneau > reference else None


def _deja_lue_ce_jour(source: dict, maintenant: datetime) -> bool:
    """Passage automatique lancé (même en échec) ou scrape réussi le même jour, à l'heure de Maurice."""
    jour = maintenant.astimezone(cron.MAURICE).date()
    lectures = (source.get("debut"), source.get("last_scraped_at"))
    return any(d.astimezone(cron.MAURICE).date() == jour for d in lectures if d)


def _noter(site_id: int, creneau: datetime, resultat: dict | None) -> bool:
    """Au début (`resultat` None), réserve le créneau : faux si un autre processus l'a déjà pris."""
    with db_cursor() as cur:
        if resultat is None:
            cur.execute(
                """
                INSERT INTO scraper_frequences (site_id, creneau, debut, fin, ok, erreur, nouveaux, auteur)
                VALUES (%s, %s, now(), NULL, NULL, NULL, 0, NULL)
                ON CONFLICT (site_id) DO UPDATE SET creneau = EXCLUDED.creneau, debut = now(), fin = NULL,
                  ok = NULL, erreur = NULL, nouveaux = 0, auteur = NULL
                WHERE scraper_frequences.creneau < EXCLUDED.creneau
                RETURNING site_id
                """,
                (site_id, creneau),
            )
            return cur.fetchone() is not None
        else:
            cur.execute(
                """
                UPDATE scraper_frequences SET fin = now(), ok = %s, erreur = %s, nouveaux = %s, auteur = %s
                WHERE site_id = %s
                """,
                (resultat["ok"], resultat["erreur"], resultat["nouveaux"], resultat["auteur"], site_id),
            )
            return True


async def _scraper(source: dict, creneau: datetime) -> None:
    """Même traitement que le bouton « Scraper » d'une source. Le créneau est noté avant : pas de boucle sur un échec."""
    if not _noter(source["id"], creneau, None):
        return
    resultat = {"ok": False, "erreur": None, "nouveaux": 0, "auteur": None}
    try:
        r = await asyncio.wait_for(service.scrape_site(source["id"]), cron.DELAI_MAX_SOURCE)
        auteur = r["author"] if is_linkedin_post(source["url"]) else None
        resultat = {"ok": True, "erreur": None, "nouveaux": r["new_articles"], "auteur": auteur and auteur["name"]}
    except Exception as exc:
        logger.warning("Mise à jour planifiée : source %s en échec : %s", source["id"], exc)
        resultat["erreur"] = cron._texte_erreur(exc)
    _noter(source["id"], creneau, resultat)


async def _passer(dues: list[tuple[dict, datetime]]) -> None:
    for source, creneau in dues:
        await _scraper(source, creneau)


def _en_cours() -> bool:
    return _passage is not None and not _passage.done()


def lancer_si_du(maintenant: datetime | None = None) -> int:
    """Lance les sources dont le créneau est passé. Attend la fin du passage quotidien. Rend le nombre lancé."""
    global _passage
    if _en_cours() or cron._en_cours():
        return 0
    maintenant = maintenant or cron._maintenant()
    dues = [(s, c) for s in _sources() if (c := a_scraper(s, maintenant))]
    if dues:
        _passage = asyncio.create_task(_passer(dues))
        _passage.add_done_callback(cron._signaler_echec)
    return len(dues)


def etat(maintenant: datetime | None = None) -> dict:
    """Chaque source à fréquence : sa règle, son prochain créneau et le résultat de sa dernière mise à jour."""
    maintenant = maintenant or cron._maintenant()
    sources = []
    for s in _sources():
        frequence = effective(s.get("update_frequency"), s.get("keywords"), s.get("scraper_type"))
        if not frequence:
            continue
        dernier = None
        if s.get("creneau"):
            dernier = {k: s[k] for k in ("creneau", "debut", "fin", "ok", "erreur", "nouveaux", "auteur")}
        sources.append(
            {
                "site_id": s["id"],
                "nom": s["name"],
                "frequence": frequence,
                "par_defaut": s.get("update_frequency") is None,
                "prochain": prochain_creneau(frequence, maintenant),
                "dernier": dernier,
            }
        )
    sources.sort(key=lambda x: x["prochain"])
    return {
        "nom": NOM,
        "active": _boucle is not None and not _boucle.done(),
        "en_cours": _en_cours(),
        "defaut": DEFAUT_PAGE_CARRIERES,
        "sources": sources,
    }


async def _surveiller() -> None:
    while True:
        try:
            lancer_si_du()
        except Exception:
            logger.exception("Mises à jour planifiées : nouvel essai dans %s s", PAUSE_SECONDES)
        await asyncio.sleep(PAUSE_SECONDES)


def demarrer() -> None:
    global _boucle
    _boucle = asyncio.create_task(_surveiller())


async def arreter() -> None:
    taches = [t for t in (_boucle, _passage) if t and not t.done()]
    for tache in taches:
        tache.cancel()
    await asyncio.gather(*taches, return_exceptions=True)
