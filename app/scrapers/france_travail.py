"""France Travail : offres lues par l'API « Offres d'emploi v2 » (francetravail.io), pas par la page HTML.

L'URL de la source est celle d'une recherche sur candidat.francetravail.fr, copiée depuis le navigateur : ses
filtres sont traduits en paramètres de l'API. Les noms de l'API (`departement`, `codeROME`…) sont aussi acceptés.
Il faut une application francetravail.io abonnée à l'API : `FRANCE_TRAVAIL_CLIENT_ID` et
`FRANCE_TRAVAIL_CLIENT_SECRET`.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import datetime
from urllib.parse import parse_qsl, urlparse

import httpx
from fastapi import HTTPException

from app.config import settings
from app.scrapers.base import ScrapedArticle

logger = logging.getLogger(__name__)

TYPE = "francetravail"
# Filtre SQL du passage quotidien général : ces sources ont leur propre passage, un seul par jour (app/frequence.py).
SQL_PAS_FRANCE_TRAVAIL = f"s.scraper_type <> '{TYPE}'"

URL_TOKEN = "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
URL_RECHERCHE = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
URL_OFFRE = "https://candidat.francetravail.fr/offres/recherche/detail/{id}"
SCOPE = "api_offresdemploiv2 o2dsoffre"

PAR_PAGE = 150  # maximum accepté par l'API
MAX_OFFRES = 1050  # 7 pages, sous la limite de pagination de l'API
PAUSE_ENTRE_PAGES = 0.5
ESSAIS = 3
ATTENTE_MAX = 20.0
# Un passage par jour : trois jours couvrent un passage manqué. Les offres déjà connues ne sont pas recréées.
PUBLIEE_DEPUIS_DEFAUT = "3"

_HOTE = "candidat.francetravail.fr"
_DEPARTEMENT = re.compile(r"^(\d{2,3}|2[AB])D$")
_REGION = re.compile(r"^(\d{2,3})R$")
_COMMUNE = re.compile(r"^(\d{5}|2[AB]\d{3})$")
_FRANCE = "01P"

# Paramètre de la page de recherche → paramètre de l'API. `lieux` et `offresPartenaires` sont traités à part.
_TRADUITS = {"emission": "publieeDepuis", "rayon": "distance"}
_TELS_QUELS = {
    "motsCles", "commune", "departement", "region", "distance", "typeContrat", "natureContrat", "codeROME",
    "domaine", "grandDomaine", "experience", "qualification", "tempsPlein", "publieeDepuis", "minCreationDate",
    "maxCreationDate", "origineOffre", "secteurActivite", "codeNAF", "appellation", "theme",
}
# Affichage seulement.
_SANS_EFFET = {"tri", "range", "sort"}
# Ne suffisent pas à limiter une recherche.
_PAS_UN_CRITERE = {"publieeDepuis", "distance", "origineOffre", "minCreationDate", "maxCreationDate"}


def _lieux(valeur: str) -> dict[str, str]:
    """`75D,92D` → départements, `11R` → région, `69123` → commune. L'API ne mélange pas ces niveaux."""
    trouves: dict[str, list[str]] = {}
    for code in (c.strip().upper() for c in valeur.split(",")):
        if not code or code == _FRANCE:
            continue
        if m := _DEPARTEMENT.match(code):
            trouves.setdefault("departement", []).append(m[1])
        elif m := _REGION.match(code):
            trouves.setdefault("region", []).append(m[1])
        elif _COMMUNE.match(code):
            trouves.setdefault("commune", []).append(code)
        else:
            raise ValueError(f"France Travail : lieu « {code} » non géré")
    if len(trouves) > 1:
        raise ValueError(
            "France Travail : une recherche porte sur des communes, des départements ou une région, pas un mélange. "
            "Créez une source par niveau."
        )
    if len(trouves.get("region", [])) > 1:
        raise ValueError("France Travail : une seule région par source")
    return {cle: ",".join(codes) for cle, codes in trouves.items()}


def parametres_api(url: str) -> dict[str, str]:
    """Paramètres de l'API pour l'URL d'une source. ValueError si un filtre n'est pas connu : l'ignorer en silence
    élargirait la recherche."""
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() != _HOTE or parsed.path.rstrip("/") != "/offres/recherche":
        raise ValueError(f"France Travail : une URL de recherche https://{_HOTE}/offres/recherche?motsCles=… est attendue")
    params: dict[str, str] = {}
    inconnus = []
    for cle, valeur in parse_qsl(parsed.query):
        valeur = valeur.strip()
        if not valeur or cle in _SANS_EFFET:
            continue
        if cle == "lieux":
            params.update(_lieux(valeur))
        elif cle == "offresPartenaires":
            if valeur.lower() == "false":
                params["origineOffre"] = "1"
        elif cle in _TRADUITS:
            params[_TRADUITS[cle]] = valeur
        elif cle in _TELS_QUELS:
            params[cle] = valeur
        else:
            inconnus.append(cle)
    if inconnus:
        raise ValueError(f"France Travail : filtre non géré ({', '.join(inconnus)}). Retirez-le de l'URL.")
    if not set(params) - _PAS_UN_CRITERE:
        raise ValueError("France Travail : ajoutez au moins un critère à l'URL (motsCles, lieux, codeROME…)")
    if "commune" not in params:
        # Le rayon n'a de sens qu'autour d'une commune ; la page le laisse dans l'URL.
        params.pop("distance", None)
    if not {"publieeDepuis", "minCreationDate"} & set(params):
        params["publieeDepuis"] = PUBLIEE_DEPUIS_DEFAUT
    params["sort"] = "1"  # plus récentes d'abord
    return params


def _erreur(texte: str) -> HTTPException:
    # Pas de HTTPStatusError : un 403 de l'API ne doit pas classer la source « refusée » (app/source_refusee.py).
    return HTTPException(status_code=502, detail=f"API France Travail : {texte}")


def _message(reponse: httpx.Response) -> str:
    try:
        corps = reponse.json()
    except ValueError:
        return ""
    if not isinstance(corps, dict):
        return ""
    return str(corps.get("message") or corps.get("error_description") or corps.get("error") or "")[:300]


async def _token(client: httpx.AsyncClient) -> str:
    identifiant = settings.france_travail_client_id.strip()
    secret = settings.france_travail_client_secret.strip()
    if not identifiant or not secret:
        raise HTTPException(
            status_code=503,
            detail=(
                "API France Travail non configurée : renseignez FRANCE_TRAVAIL_CLIENT_ID et "
                "FRANCE_TRAVAIL_CLIENT_SECRET (application créée sur francetravail.io)."
            ),
        )
    reponse = await client.post(
        URL_TOKEN,
        params={"realm": "/partenaire"},
        data={
            "grant_type": "client_credentials",
            "client_id": identifiant,
            "client_secret": secret,
            "scope": SCOPE,
        },
    )
    if reponse.status_code != 200:
        raise _erreur(f"connexion refusée (HTTP {reponse.status_code}). {_message(reponse)}".strip())
    try:
        return str(reponse.json()["access_token"])
    except (ValueError, KeyError, TypeError):
        raise _erreur("réponse de connexion illisible") from None


def _attente(reponse: httpx.Response, essai: int) -> float:
    try:
        demandee = float(reponse.headers.get("Retry-After", ""))
    except ValueError:
        demandee = 2.0 * 2**essai
    return min(max(demandee, 1.0), ATTENTE_MAX)


async def _page(client: httpx.AsyncClient, token: str, params: dict[str, str], debut: int) -> tuple[list[dict], int | None]:
    """Offres à partir de `debut`, et total annoncé (Content-Range : `offres 0-149/1234`)."""
    for essai in range(ESSAIS):
        reponse = await client.get(
            URL_RECHERCHE,
            params={**params, "range": f"{debut}-{debut + PAR_PAGE - 1}"},
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        if reponse.status_code in (429, 502, 503) and essai < ESSAIS - 1:
            await asyncio.sleep(_attente(reponse, essai))
            continue
        break
    if reponse.status_code == 204:
        return [], 0
    if reponse.status_code not in (200, 206):
        aide = " Vérifiez que l'application est abonnée à l'API Offres d'emploi." if reponse.status_code in (401, 403) else ""
        raise _erreur(f"HTTP {reponse.status_code}. {_message(reponse)}{aide}".strip())
    try:
        offres = reponse.json().get("resultats") or []
    except (ValueError, AttributeError):
        raise _erreur("réponse illisible") from None
    total = re.search(r"/(\d+)\s*$", reponse.headers.get("Content-Range", ""))
    return offres, int(total[1]) if total else None


def _date(brut) -> datetime | None:
    try:
        return datetime.fromisoformat(str(brut).replace("Z", "+00:00"))
    except ValueError:
        return None


def _texte(offre: dict) -> str | None:
    """Résumé enregistré : société, lieu, contrat, salaire… puis la description complète."""
    entreprise = offre.get("entreprise") or {}
    lieu = offre.get("lieuTravail") or {}
    salaire = offre.get("salaire") or {}
    lignes = [
        ("Société", entreprise.get("nom")),
        ("Lieu", lieu.get("libelle")),
        ("Contrat", offre.get("typeContratLibelle") or offre.get("typeContrat")),
        ("Durée", offre.get("dureeTravailLibelle")),
        ("Salaire", salaire.get("libelle") or salaire.get("commentaire")),
        ("Expérience", offre.get("experienceLibelle")),
        ("Compétences", ", ".join(str(c.get("libelle")) for c in offre.get("competences") or [] if c.get("libelle"))),
    ]
    entete = "\n".join(f"{nom} : {' '.join(str(valeur).split())}" for nom, valeur in lignes if valeur)
    description = str(offre.get("description") or "").strip()
    return "\n\n".join(p for p in (entete, description) if p) or None


def _article(offre: dict) -> ScrapedArticle | None:
    ident = str(offre.get("id") or "").strip()
    titre = str(offre.get("intitule") or "").strip()
    if not titre or not re.fullmatch(r"[A-Za-z0-9]+", ident):
        return None
    return ScrapedArticle(
        title=titre[:500],
        url=URL_OFFRE.format(id=ident),
        insights=_texte(offre),
        published_at=_date(offre.get("dateCreation")),
    )


async def scrape_france_travail(url: str, garder: Callable[[str], bool] | None = None) -> list[ScrapedArticle]:
    """Offres de la recherche `url`, des plus récentes aux plus anciennes. `garder` : filtre de titre de la source."""
    params = parametres_api(url)
    articles: dict[str, ScrapedArticle] = {}
    # Pas de SCRAPE_HTTP_PROXY ici : les identifiants ne passent pas par un tiers.
    async with httpx.AsyncClient(timeout=settings.scrape_timeout_seconds) as client:
        token = await _token(client)
        for debut in range(0, MAX_OFFRES, PAR_PAGE):
            if debut:
                await asyncio.sleep(PAUSE_ENTRE_PAGES)
            offres, total = await _page(client, token, params, debut)
            for offre in offres:
                article = _article(offre)
                if article and (garder is None or garder(article.title)):
                    articles.setdefault(article.url, article)
            fin = debut + PAR_PAGE
            if len(offres) < PAR_PAGE or (total is not None and fin >= total):
                break
        else:
            logger.warning("France Travail : recherche coupée à %s offres sur %s (%s)", MAX_OFFRES, total, url)
    return list(articles.values())
