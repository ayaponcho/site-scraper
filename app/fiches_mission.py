"""Après le scrape d'un site carrières : le backend crée dans Presales les fiches mission des offres relues.

Sans `BACKEND_INTERNE_URL` ou sans secret, rien n'est appelé : le front crée alors les fiches après un scrape
lancé depuis /tools/veille, mais les passages planifiés n'en créent pas.
"""
import logging

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# Le backend tente au plus 20 fiches, chacune avec un appel au LLM.
DELAI_SECONDES = 300.0


async def creer_fiches(site_id: int) -> dict | None:
    """Bilan du backend, ou `{"erreur": …}`. `None` quand l'appel n'est pas configuré. Ne lève jamais :
    une fiche manquée n'annule pas le scrape, elle sera reprise au scrape suivant."""
    base = settings.backend_interne_url.strip().rstrip("/")
    secret = settings.linkedin_publish_cron_secret.strip()
    if not base or not secret:
        return None
    url = f"{base}/api/v2/tools/networking/internal/sites/{site_id}/fiches-offres"
    try:
        async with httpx.AsyncClient(timeout=DELAI_SECONDES) as client:
            reponse = await client.post(url, headers={"X-Cron-Secret": secret})
            reponse.raise_for_status()
            return reponse.json()
    except Exception as exc:
        logger.warning("Fiches mission de la source %s non créées : %s", site_id, exc)
        return {"erreur": _texte(exc)}


def _texte(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"backend HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return "backend sans réponse"
    if isinstance(exc, httpx.RequestError):
        return "backend injoignable"
    return str(exc) or "échec"
