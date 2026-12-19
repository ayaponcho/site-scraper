"""Filtre de titre d'une source HTML : ne garder que les liens dont le titre contient un des termes.

Les mots-clés d'une source HTML sont des catégories (cac40, recrutement…) : ils ne filtrent que les flux RSS.
Le filtre de titre est une liste à part, pensée pour les pages carrières (« développeur, data, cloud, IT… »).
"""

from __future__ import annotations

import logging
import re
import unicodedata

from app.db import db_cursor

logger = logging.getLogger(__name__)

COLONNE_SQL = """
ALTER TABLE public.scraper_sites
  ADD COLUMN IF NOT EXISTS title_filter jsonb NOT NULL DEFAULT '[]'::jsonb;
"""

# Un sigle court écrit en majuscules (IT, SI, QA) n'est cherché qu'en majuscules : sinon « it » trouverait
# « Make it happen ».
_SIGLE = re.compile(r"^[A-Z0-9]{1,3}$")


def ensure_column() -> None:
    """Au démarrage. Un échec ne doit pas empêcher le reste de l'API de répondre."""
    try:
        with db_cursor() as cur:
            cur.execute(COLONNE_SQL)
    except Exception:
        logger.exception("Colonne scraper_sites.title_filter non créée")


def _sans_accent(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte) if unicodedata.category(c) != "Mn")


def termes(raw) -> list[str]:
    """Termes du filtre, dédoublonnés, dans l'ordre. Accepte une liste ou un texte séparé par des virgules."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = re.split(r"[,;\n]", raw)
    out: list[str] = []
    vus: set[str] = set()
    for item in raw if isinstance(raw, (list, tuple)) else []:
        terme = re.sub(r"\s+", " ", str(item)).strip()[:60]
        cle = terme if _SIGLE.match(terme) else _sans_accent(terme).lower()
        if terme and cle not in vus:
            vus.add(cle)
            out.append(terme)
    return out[:50]


def _motif(terme: str) -> re.Pattern[str]:
    # Mot entier, pluriel compris : « data » trouve « Data Engineer » et « IT&DATA », pas « update » ;
    # « développeur » trouve « Développeurs ».
    if _SIGLE.match(terme):
        return re.compile(rf"(?<![A-Za-z0-9]){re.escape(terme)}(?![A-Za-z0-9])")
    return re.compile(rf"(?<![a-z0-9]){re.escape(_sans_accent(terme).lower())}[sx]?(?![a-z0-9])")


def titre_retenu(titre: str, filtre: list[str]) -> bool:
    """Sans filtre, tout est gardé."""
    if not filtre:
        return True
    normalise = _sans_accent(titre).lower()
    for terme in filtre:
        cible = titre if _SIGLE.match(terme) else normalise
        if _motif(terme).search(cible):
            return True
    return False
