"""Sites qui bloquent toujours le serveur : on ne les appelle plus, l'offre se récupère à la main.

La page s'ouvre depuis la veille dans un nouvel onglet, puis l'extension Chrome lit l'offre.
"""
import re
from urllib.parse import urlparse

from fastapi import HTTPException

DOMAINES = ("collective.work",)

# Filtre SQL sur `s.url` : la source n'est pas sur un de ces domaines (sous-domaines compris).
SQL_PAS_MANUELLE = (
    "s.url !~* '^https?://([^/]+\\.)?("
    + "|".join(re.escape(d) for d in DOMAINES)
    + ")(:[0-9]+)?(/|$)'"
)


def domaine_manuel(url: str) -> str | None:
    """Domaine bloquant de l'URL, ou None."""
    host = (urlparse(url).hostname or "").lower()
    return next((d for d in DOMAINES if host == d or host.endswith(f".{d}")), None)


def refuser_si_manuelle(url: str) -> None:
    """Lève une 409 sans appeler le site quand l'URL est sur un domaine à relire à la main."""
    domaine = domaine_manuel(url)
    if domaine:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{domaine} bloque toujours les requêtes du serveur : ouvrez la page dans un nouvel onglet "
                f"et récupérez l'offre avec l'extension Chrome. {url}"
            ),
        )
