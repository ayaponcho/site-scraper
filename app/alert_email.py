"""Adresse qui envoie les offres d'une source par email, vers tgm.deliv2@gmail.com (boîte lue par emailBackend)."""

from __future__ import annotations

import logging
import re

from app.db import db_cursor

logger = logging.getLogger(__name__)

COLONNE_SQL = """
ALTER TABLE public.scraper_sites
  ADD COLUMN IF NOT EXISTS alert_email text;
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
    """`None` : champ absent. `""` : adresse retirée. Sinon une adresse email, en minuscules."""
    if raw is None:
        return None
    texte = str(raw).strip().lower()
    if not texte:
        return ""
    if len(texte) > 320 or not _EMAIL.match(texte):
        raise ValueError("Email des offres : une adresse email est attendue")
    return texte
