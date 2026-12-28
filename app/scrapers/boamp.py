"""BOAMP : avis de marchés publics lus par l'API ouverte de la DILA, sans clé.

L'URL de la source est celle d'une recherche sur boamp.fr, copiée depuis le navigateur : ses filtres sont traduits en
requête de l'API. `motsCles` est un ajout à nous (boamp.fr l'ignore) : un avis dont l'objet contient un de ces termes
est gardé même hors des descripteurs `refine.dc`.

Type d'avis (`refine.type_avis`) : 1 = avis de marché (y répondre), 6 = résultat de marché (qui l'a gagné).
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlparse

import httpx
from fastapi import HTTPException

from app.config import settings
from app.scrapers.base import ScrapedArticle

logger = logging.getLogger(__name__)

TYPE = "boamp"

URL_API = "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"
# Pas l'adresse `/pages/avis/?q=idweb:…` : l'enregistrement retire la query, tous les avis n'en feraient qu'un.
URL_AVIS = "https://www.boamp.fr/avis/detail/{id}"
PLACE = "marches-publics.gouv.fr"

PAR_PAGE = 100  # maximum accepté par l'API
MAX_AVIS = 1000
ESSAIS = 3
ATTENTE_MAX = 20.0
# Un passage par jour : trois jours couvrent un passage manqué. Les avis déjà connus ne sont pas recréés.
JOURS_MIN = 3
# Premier passage, ou service longtemps arrêté : le délai de réponse médian est de 36 jours.
JOURS_MAX = 30
TEXTE_MAX = 6000

_HOTES = {"www.boamp.fr", "boamp.fr"}
_CHAMPS = (
    "idweb,objet,nomacheteur,dateparution,datelimitereponse,code_departement,famille_libelle,nature,"
    "procedure_libelle,type_marche_facette,titulaire,annonce_lie,etat,donnees"
)
# Facettes de boamp.fr : plusieurs valeurs = l'une ou l'autre, comme sur le site.
_FACETTES = {
    f"refine.{champ}": champ
    for champ in (
        "dc", "descripteur_code", "descripteur_libelle", "type_avis", "code_departement", "famille",
        "famille_libelle", "type_marche", "type_marche_facette", "etat", "marche_public_simplifie",
    )
}
_TEXTES = {"q": None, "objet_search": "objet", "nomacheteur_search": "nomacheteur", "titulaire_search": "titulaire"}
# Forme calculée par boamp.fr à partir du champ de saisie, présent lui aussi dans l'URL.
_DOUBLES = {"q.objet": "objet_search", "q.nomacheteur": "nomacheteur_search", "q.titulaire": "titulaire_search"}
# Affichage, ou dates de parution : la période lue est fixée par le passage (`jours_a_lire`).
_SANS_EFFET = re.compile(r"^(sort|disjunctive\..+|recherche_\w+|q\.(timerange|from_date|to_date)\.dateparution)$")
# Ne suffisent pas à limiter une recherche.
_PAS_UN_CRITERE = {"type_avis", "etat", "type_marche", "type_marche_facette", "famille", "famille_libelle",
                   "marche_public_simplifie"}


def _texte_odsql(valeur: str) -> str:
    """Chaîne entre guillemets. Guillemet et antislash retirés : la valeur ne peut pas sortir de la chaîne."""
    return '"' + " ".join(re.sub(r'["\\\x00-\x1f]', " ", valeur).split()) + '"'


def filtre_api(url: str) -> str:
    """Clause `where` de l'API pour l'URL d'une source, sans la période. ValueError si un filtre n'est pas connu :
    l'ignorer en silence élargirait la recherche."""
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() not in _HOTES or parsed.path.rstrip("/") != "/pages/recherche":
        raise ValueError("BOAMP : une URL de recherche https://www.boamp.fr/pages/recherche/?refine.dc=… est attendue")
    paires = [(c, v.strip()) for c, v in parse_qsl(parsed.query) if v.strip()]
    presentes = {c for c, _ in paires}
    facettes: dict[str, list[str]] = {}
    clauses: list[str] = []
    mots: list[str] = []
    inconnus: list[str] = []
    critere = False
    for cle, valeur in paires:
        if _SANS_EFFET.match(cle) or _DOUBLES.get(cle) in presentes:
            continue
        if cle in _FACETTES:
            facettes.setdefault(_FACETTES[cle], []).append(valeur)
        elif cle in _TEXTES:
            champ = _TEXTES[cle]
            clauses.append(f"search({champ + ', ' if champ else ''}{_texte_odsql(valeur)})")
            critere = True
        elif cle == "motsCles":
            mots += [m.strip() for m in valeur.split(",") if re.search(r"\w", m)]
        else:
            inconnus.append(cle)
    if inconnus:
        raise ValueError(f"BOAMP : filtre non géré ({', '.join(inconnus)}). Retirez-le de l'URL.")

    par_facette = {c: f"{c} in ({', '.join(_texte_odsql(v) for v in vs)})" for c, vs in facettes.items()}
    # Les mots-clés s'ajoutent aux descripteurs, ils ne les restreignent pas.
    sujets = [par_facette.pop(c) for c in ("dc", "descripteur_code", "descripteur_libelle") if c in par_facette]
    sujets += [f"objet like {_texte_odsql(m)}" for m in mots]
    if not (critere or sujets or set(par_facette) - _PAS_UN_CRITERE):
        raise ValueError("BOAMP : ajoutez au moins un critère à l'URL (refine.dc, motsCles, refine.code_departement…)")
    if sujets:
        clauses.append(f"({' or '.join(sujets)})")
    return " and ".join([*par_facette.values(), *clauses])


def jours_a_lire(derniere_lecture: datetime | None, maintenant: datetime | None = None) -> int:
    """Nombre de jours de parution à relire : 30 au premier passage, sinon depuis la dernière lecture (3 au moins)."""
    if derniere_lecture is None:
        return JOURS_MAX
    ecart = ((maintenant or datetime.now(timezone.utc)) - derniere_lecture).days
    return min(max(ecart + 2, JOURS_MIN), JOURS_MAX)


def _erreur(texte: str) -> HTTPException:
    # Pas de HTTPStatusError : un 403 de l'API ne doit pas classer la source « refusée » (app/source_refusee.py).
    return HTTPException(status_code=502, detail=f"API BOAMP : {texte}")


def _attente(reponse: httpx.Response, essai: int) -> float:
    try:
        demandee = float(reponse.headers.get("Retry-After", ""))
    except ValueError:
        demandee = 2.0 * 2**essai
    return min(max(demandee, 1.0), ATTENTE_MAX)


async def _page(client: httpx.AsyncClient, where: str, debut: int) -> tuple[list[dict], int]:
    params = {"where": where, "select": _CHAMPS, "order_by": "dateparution desc, idweb desc",
              "limit": PAR_PAGE, "offset": debut}
    for essai in range(ESSAIS):
        reponse = await client.get(URL_API, params=params, headers={"Accept": "application/json"})
        if reponse.status_code in (429, 502, 503) and essai < ESSAIS - 1:
            await asyncio.sleep(_attente(reponse, essai))
            continue
        break
    try:
        corps = reponse.json()
    except ValueError:
        corps = None
    if reponse.status_code != 200:
        message = str(corps.get("message") or "")[:300] if isinstance(corps, dict) else ""
        raise _erreur(f"HTTP {reponse.status_code}. {message}".strip())
    if not isinstance(corps, dict) or not isinstance(corps.get("results"), list):
        raise _erreur("réponse illisible")
    return corps["results"], int(corps.get("total_count") or 0)


# --- Contenu de l'avis (`donnees`) : eForms (JOUE), FNSimple ou MAPA, trois structures différentes ---


def _valeurs(noeud, cle: str) -> Iterator:
    """Toutes les valeurs de `cle`, à n'importe quelle profondeur."""
    if isinstance(noeud, dict):
        for nom, valeur in noeud.items():
            if nom == cle:
                yield from valeur if isinstance(valeur, list) else [valeur]
            yield from _valeurs(valeur, cle)
    elif isinstance(noeud, list):
        for element in noeud:
            yield from _valeurs(element, cle)


def _brut(valeur) -> str:
    if isinstance(valeur, dict):
        valeur = valeur.get("#text")
    # `&amp;` reste écrit tel quel dans les adresses de l'API.
    return html.unescape(str(valeur)).strip() if isinstance(valeur, (str, int, float)) else ""


def _premier(noeud, *cles: str) -> str:
    return next((t for cle in cles for v in _valeurs(noeud, cle) if (t := _brut(v))), "")


def _sous(noeud, *chemin: str):
    """Valeur au bout d'un chemin exact, ou {}."""
    for cle in chemin:
        noeud = noeud.get(cle) if isinstance(noeud, dict) else None
    return noeud if noeud is not None else {}


def _corps(avis: dict) -> dict:
    try:
        donnees = json.loads(avis.get("donnees") or "{}")
    except (TypeError, ValueError):
        return {}
    return donnees if isinstance(donnees, dict) else {}


def _date_limite(avis: dict, corps: dict) -> str:
    """« 25/01/2027 à 12:00 », à l'heure écrite dans l'avis.

    `datelimitereponse` n'est qu'un secours, sans l'heure : pour un avis national, l'API y note l'heure locale
    comme de l'UTC, et le champ est vide pour certains avis européens.
    """
    for cle in ("cac:TenderSubmissionDeadlinePeriod", "cac:ParticipationRequestReceptionPeriod"):
        fins = [
            (jour[:10], _brut(p.get("cbc:EndTime"))[:5])
            for p in _valeurs(corps, cle)
            if isinstance(p, dict) and re.match(r"\d{4}-\d\d-\d\d", jour := _brut(p.get("cbc:EndDate")))
        ]
        if fins:
            return _date_lisible(*min(fins))  # un délai par lot : le plus proche
    locale = _premier(corps, "dateReceptionOffres", "receptionOffres")
    if re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d", locale):
        return _date_lisible(locale[:10], locale[11:16])
    secours = str(avis.get("datelimitereponse") or "")
    return _date_lisible(secours[:10]) if re.match(r"\d{4}-\d\d-\d\d", secours) else ""


def _date_lisible(jour: str, heure: str = "") -> str:
    annee, mois, quantieme = jour.split("-")
    return f"{quantieme}/{mois}/{annee}" + (f" à {heure}" if heure else "")


def _somme(valeur) -> str:
    """« 308 333,33 EUR ». Vide si ce n'est pas un nombre positif (0 et 1 sont des valeurs de remplissage)."""
    devise = "EUR"
    if isinstance(valeur, dict):
        devise = str(valeur.get("@currencyID") or valeur.get("@devise") or devise)
        valeur = valeur.get("#text") or valeur.get("valeur")
    try:
        nombre = float(str(valeur).replace(" ", "").replace(",", "."))
    except ValueError:
        return ""
    if not 1 < nombre < 1e12:
        return ""
    texte = f"{nombre:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00")
    return f"{texte} {devise}"


def _montant(corps: dict, attribution: bool) -> tuple[str, str]:
    """(libellé, montant). Un maximum d'accord-cadre n'est pas une dépense prévue : il est nommé comme tel."""
    if attribution:
        resultat = next(_valeurs(corps, "efac:NoticeResult"), {})
        choix = [
            ("Montant attribué", _sous(resultat, "cbc:TotalAmount")),
            ("Montant attribué", next(_valeurs(_sous(corps, "MAPA", "attribution"), "montant"), None)),
            ("Montant maximum de l'accord-cadre", _sous(resultat, "efbc:OverallMaximumFrameworkContractsAmount")),
        ]
    else:
        projet = next((_sous(a, "cac:ProcurementProject") for a in _sous(corps, "EFORMS").values()), {})
        total = _sous(projet, "cac:RequestedTenderTotal")
        fns = _sous(corps, "FNSimple", "initial", "natureMarche", "valeurEstimee")
        haute = _sous(fns, "fourchette", "valeurHaute")
        choix = [
            ("Montant estimé", _sous(total, "cbc:EstimatedOverallContractAmount")),
            ("Montant estimé", fns),
            ("Montant maximum", haute),
            ("Montant maximum de l'accord-cadre", next(_valeurs(total, "efbc:FrameworkMaximumAmount"), None)),
        ]
    return next(((nom, somme) for nom, valeur in choix if (somme := _somme(valeur))), ("Montant", ""))


def _est_place(url: str) -> bool:
    hote = (urlparse(url).hostname or "").lower()
    return hote == PLACE or hote.endswith("." + PLACE)


def _dossier(corps: dict) -> str:
    """Adresse du dossier de consultation (DCE), sinon du profil d'acheteur. PLACE d'abord."""
    documents = [_premier(d, "cbc:URI") for d in _valeurs(corps, "cac:CallForTendersDocumentReference")]
    documents += [_brut(v) for v in _valeurs(corps, "urlDocConsul")]
    profils = [_brut(v) for cle in ("cbc:BuyerProfileURI", "urlProfilAch", "urlProfilAcheteur") for v in _valeurs(corps, cle)]
    liens = [u for u in documents + profils if re.match(r"https?://[^\s<>\"']+$", u)]
    return next((u for u in liens if _est_place(u)), liens[0] if liens else "")


def _titulaires(avis: dict, corps: dict) -> str:
    """Gagnants, avec leur ville quand l'avis la donne : « STUDIO STORTI S.R.L. (Tours) »."""
    noms = list(dict.fromkeys(str(n).strip() for n in avis.get("titulaire") or [] if str(n).strip()))
    villes: dict[str, str] = {}
    for societe in _valeurs(corps, "efac:Company"):
        villes[_premier(_sous(societe, "cac:PartyName"), "cbc:Name").lower()] = _premier(societe, "cbc:CityName")
    for titulaire in _valeurs(corps, "titulaire"):
        villes[_premier(titulaire, "PersonneMorale").lower()] = _premier(titulaire, "ville")
    if noms:
        return ", ".join(f"{n} ({v.title()})" if (v := villes.get(n.lower())) else n for n in noms)
    resultats = {_brut(c) for c in _valeurs(corps, "cbc:TenderResultCode")}
    return "aucun, marché non attribué" if resultats and resultats <= {"clos-nw"} else ""


def _description(corps: dict) -> str:
    projet = next((_sous(a, "cac:ProcurementProject") for a in _sous(corps, "EFORMS").values()), {})
    morceaux = [_brut(_sous(projet, "cbc:Description"))]
    for partie in ("initial", "attribution"):
        morceaux += [
            _brut(_sous(corps, "FNSimple", partie, "natureMarche", "description")),
            _brut(_sous(corps, "MAPA", partie, "caracteristiques", "principales")),
            _brut(_sous(corps, "MAPA", partie, "caracteristiques", "quantites")),
        ]
    # Avis national d'attribution : le titulaire et le montant ne sont écrits que dans ce texte.
    morceaux.append(_brut(_sous(corps, "FNSimple", "attribution", "attributionMarche")))
    return "\n\n".join(dict.fromkeys(m for m in morceaux if m))


def _texte(avis: dict, corps: dict, attribution: bool) -> str:
    """Résumé enregistré : acheteur, date limite ou titulaire, montant, dossier… puis la description."""
    dossier = _dossier(corps)
    nom_montant, montant = _montant(corps, attribution)
    lies = ", ".join(str(i) for i in avis.get("annonce_lie") or [])
    lignes = [
        ("Acheteur", avis.get("nomacheteur")),
        ("Titulaire", _titulaires(avis, corps) or "voir le texte de l'avis") if attribution
        else ("Réponse avant le", _date_limite(avis, corps) or "non indiqué, voir l'avis"),
        (nom_montant, montant),
        ("Département", ", ".join(avis.get("code_departement") or [])),
        ("Type", ", ".join(avis.get("type_marche_facette") or [])),
        ("Procédure", " · ".join(p for p in (avis.get("procedure_libelle"), avis.get("famille_libelle")) if p)),
        ("Dossier sur PLACE" if dossier and _est_place(dossier) else "Dossier", dossier),
        ("Remplace l'avis" if _corrige(avis) else "Avis lié", lies),
    ]
    entete = "\n".join(f"{nom} : {' '.join(str(valeur).split())}" for nom, valeur in lignes if valeur)
    description = _description(corps)
    if len(description) > TEXTE_MAX:
        description = description[:TEXTE_MAX].rsplit(" ", 1)[0] + "…"
    return "\n\n".join(p for p in (entete, description) if p)


def _corrige(avis: dict) -> bool:
    """Nouvelle version d'un avis déjà paru, publiée sous un autre numéro."""
    return avis.get("etat") == "RECTIFICATIF"


def _article(avis: dict) -> ScrapedArticle | None:
    ident = str(avis.get("idweb") or "").strip()
    objet = " ".join(str(avis.get("objet") or "").split())
    if not objet or not re.fullmatch(r"\d{2}-\d+", ident):
        return None
    attribution = avis.get("nature") == "ATTRIBUTION"
    # L'acheteur dans le titre : deux avis au même objet (« Maintenance informatique ») ne sont pas des doublons.
    acheteur = " ".join(str(avis.get("nomacheteur") or "").split())[:120]
    try:
        parution = datetime.fromisoformat(str(avis.get("dateparution"))).replace(tzinfo=timezone.utc)
    except ValueError:
        parution = None
    return ScrapedArticle(
        title=" · ".join(p for p in (objet[:350], acheteur, "avis corrigé" if _corrige(avis) else "") if p),
        url=URL_AVIS.format(id=ident),
        insights=_texte(avis, _corps(avis), attribution),
        published_at=parution,
    )


async def scrape_boamp(
    url: str, garder: Callable[[str], bool] | None = None, *, jours: int = JOURS_MIN, aujourdhui: date | None = None
) -> list[ScrapedArticle]:
    """Avis de la recherche `url` parus depuis `jours` jours, les plus récents d'abord. `garder` : filtre de titre."""
    depuis = (aujourdhui or datetime.now(timezone.utc).date()) - timedelta(days=jours)
    where = f"dateparution >= date'{depuis.isoformat()}' and {filtre_api(url)}"
    articles: dict[str, ScrapedArticle] = {}
    remplaces: set[str] = set()
    async with httpx.AsyncClient(timeout=settings.scrape_timeout_seconds) as client:
        for debut in range(0, MAX_AVIS, PAR_PAGE):
            avis, total = await _page(client, where, debut)
            for un in avis:
                article = _article(un)
                if _corrige(un):
                    remplaces |= {URL_AVIS.format(id=i) for i in un.get("annonce_lie") or []}
                if article and (garder is None or garder(str(un.get("objet") or ""))):
                    articles.setdefault(article.url, article)
            if len(avis) < PAR_PAGE or debut + PAR_PAGE >= total:
                break
        else:
            logger.warning("BOAMP : recherche coupée à %s avis sur %s (%s)", MAX_AVIS, total, url)
    return [a for a in articles.values() if a.url not in remplaces]
