"""Adresses qui envoient les offres d'une source par email, vers tgm.deliv2@gmail.com (boîte lue par emailBackend)."""

from __future__ import annotations

import logging
import re

from fastapi import HTTPException

from app.db import db_cursor

logger = logging.getLogger(__name__)

# Source sans page à lire : ses offres n'arrivent que par email, relevées par le backend chaque jour à 9 h (Maurice).
TYPE = "email"
# Filtre SQL des passages automatiques : la source se scrape par URL.
SQL_PAS_EMAIL = f"s.scraper_type <> '{TYPE}'"
ADRESSE_REQUISE = "Au moins une adresse qui envoie les offres est obligatoire pour une source Email"


def refuser_si_email(site: dict) -> None:
    """409 sans appeler le site : l'URL d'une source Email ne sert qu'à reconnaître les liens de ses offres."""
    if site.get("scraper_type") == TYPE:
        raise HTTPException(
            status_code=409,
            detail=f"« {site['name']} » est une source Email : ses offres sont lues dans les emails reçus, pas par URL.",
        )

COLONNE_SQL = """
ALTER TABLE public.scraper_sites
  ADD COLUMN IF NOT EXISTS alert_email text;
COMMENT ON COLUMN public.scraper_sites.alert_email IS
  'Expéditeurs des alertes d''offres, reçues sur tgm.deliv2@gmail.com. Plusieurs adresses séparées par une virgule. NULL : aucune adresse.';
"""

# Assez strict pour une adresse d'expéditeur, sans prétendre valider tout le RFC.
_EMAIL = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$")


def ensure_column() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(COLONNE_SQL)
    except Exception:
        logger.exception("Colonne scraper_sites.alert_email non créée")


def valider(raw) -> str | None:
    """`None` : champ absent. `""` : adresses retirées. Sinon une ou plusieurs adresses, en minuscules, séparées par `, `."""
    if raw is None:
        return None
    texte = str(raw).strip()
    if not texte:
        return ""
    adresses: list[str] = []
    vues: set[str] = set()
    for morceau in texte.replace(";", ",").split(","):
        email = morceau.strip().lower()
        if not email:
            continue
        if len(email) > 320 or not _EMAIL.match(email):
            raise ValueError("Email des offres : une adresse email est attendue")
        if email not in vues:
            vues.add(email)
            adresses.append(email)
    if not adresses:
        return ""
    joint = ", ".join(adresses)
    if len(joint) > 4000:
        raise ValueError("Email des offres : une adresse email est attendue")
    return joint
