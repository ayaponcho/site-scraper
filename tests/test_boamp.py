"""BOAMP : URL de recherche → requête de l'API, lecture des trois formats d'avis, passage quotidien."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException

from app import frequence, service, source_refusee
from app.cron import MAURICE
from app.scrapers import boamp, sources_api

BASE = "https://www.boamp.fr/pages/recherche/?"
URL = BASE + "refine.type_avis=1&refine.dc=163&refine.dc=186&motsCles=CRM,relation+client"


def test_url_traduite():
    assert boamp.filtre_api(URL) == (
        'type_avis in ("1") and (dc in ("163", "186") or objet like "CRM" or objet like "relation client")'
    )
    # URL telle que boamp.fr l'écrit : tri, facettes disjonctives, dates de parution et champ calculé sans effet.
    site = BASE + "disjunctive.dc=true&sort=dateparution&q.timerange.dateparution=x&objet_search=site+web&q.objet=objet:site"
    assert boamp.filtre_api(site) == 'search(objet, "site web")'
    assert boamp.filtre_api(BASE + "refine.code_departement=75&refine.code_departement=69") == 'code_departement in ("75", "69")'


def test_valeur_ne_sort_pas_de_la_chaine():
    assert boamp.filtre_api(BASE + "motsCles=CRM%22)+or+(%221%22=%221%5C") == '(objet like "CRM ) or ( 1 = 1")'


@pytest.mark.parametrize("url", [
    "https://exemple.fr/pages/recherche/?refine.dc=163",
    "https://www.boamp.fr/pages/avis/?q=idweb:26-125041",
    BASE,
    BASE + "refine.type_avis=1",
    BASE + "refine.type_avis=1&motsCles=,",
    BASE + "refine.dc=163&inconnu=1",
    BASE + "refine.dc=163&q.timerange.datelimitereponse=x",
])
def test_url_refusee(url):
    with pytest.raises(ValueError):
        sources_api.valider_url("boamp", url)


def test_periode_lue():
    maintenant = datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc)
    lire = lambda jours: boamp.jours_a_lire(maintenant - timedelta(days=jours), maintenant)
    assert boamp.jours_a_lire(None, maintenant) == 30
    assert [lire(1), lire(10), lire(90)] == [3, 12, 30]


def _avis(ident="26-100", donnees=None, **champs):
    return {
        "idweb": ident, "objet": "Refonte du site internet", "nomacheteur": "Ville d'Exemple",
        "dateparution": "2026-12-27", "datelimitereponse": None, "code_departement": ["75"],
        "famille_libelle": "Marchés européens", "nature": "APPEL_OFFRE", "procedure_libelle": "Procédure Ouverte",
        "type_marche_facette": ["Services"], "titulaire": None, "annonce_lie": None, "etat": "INITIAL",
        "donnees": json.dumps(donnees or {}), **champs,
    }


def _document(url):
    return {"cac:Attachment": {"cac:ExternalReference": {"cbc:URI": url}}}


def test_avis_europeen():
    lot = lambda jour, url: {
        "cac:TenderingProcess": {"cac:TenderSubmissionDeadlinePeriod": {
            "cbc:EndDate": f"{jour}+01:00", "cbc:EndTime": "12:00:00+01:00"}},
        "cac:TenderingTerms": {"cac:CallForTendersDocumentReference": _document(url)},
    }
    article = boamp._article(_avis(donnees={"EFORMS": {"ContractNotice": {
        "cac:ProcurementProject": {
            "cbc:Description": {"#text": "Le site est refait."},
            "cac:RequestedTenderTotal": {"cbc:EstimatedOverallContractAmount": {"@currencyID": "EUR", "#text": "308333.33"}},
        },
        "cac:ProcurementProjectLot": [
            lot("2027-02-15", "https://autre.example/dce"),
            lot("2027-01-25", "https://www.marches-publics.gouv.fr/?page=x&amp;id=3"),
        ],
    }}}))
    assert article.title == "Refonte du site internet · Ville d'Exemple"
    assert article.url == "https://www.boamp.fr/avis/detail/26-100"
    assert article.published_at == datetime(2026, 12, 27, tzinfo=timezone.utc)
    assert "Réponse avant le : 25/01/2027 à 12:00\n" in article.insights
    assert "Montant estimé : 308 333,33 EUR\n" in article.insights
    assert "Dossier sur PLACE : https://www.marches-publics.gouv.fr/?page=x&id=3" in article.insights
    assert article.insights.endswith("\n\nLe site est refait.")


def test_avis_national_heure_locale():
    texte = boamp._article(_avis(datelimitereponse="2027-01-29T12:00:00+00:00", donnees={"FNSimple": {"initial": {
        "communication": {"urlProfilAch": "https://marches.example"},
        "procedure": {"dateReceptionOffres": "2027-01-29T12:00:00"},
        "natureMarche": {"description": "Billetterie.", "valeurEstimee": {"@devise": "EUR", "fourchette": {"valeurHaute": "200000"}}},
    }}})).insights
    assert "Réponse avant le : 29/01/2027 à 12:00\n" in texte
    assert "Montant maximum : 200 000 EUR\n" in texte
    assert "Dossier : https://marches.example" in texte and "PLACE" not in texte


def test_donnees_illisibles_ou_vides():
    texte = boamp._article({**_avis(datelimitereponse="2027-01-29T12:00:00+00:00"), "donnees": "{"}).insights
    assert "Réponse avant le : 29/01/2027\n" in texte
    assert "Réponse avant le : non indiqué" in boamp._article({**_avis(), "donnees": None}).insights
    assert boamp._article(_avis("../x")) is None
    assert boamp._article(_avis(objet=None)) is None


def test_attribution():
    donnees = {"MAPA": {"organisme": {"urlProfilAcheteur": "https://www.marches-publics.info"}, "attribution": {
        "attribution": {"resultat": {"attribue": {
            "titulaire": {"PersonneMorale": "AATLANTIDE", "adr": {"ville": "MEYLAN"}},
            "montant": {"@devise": "EUR", "valeur": "101863.68"}}}}}}}
    texte = boamp._article(_avis(nature="ATTRIBUTION", titulaire=["AATLANTIDE"], donnees=donnees)).insights
    assert "Titulaire : AATLANTIDE (Meylan)\nMontant attribué : 101 863,68 EUR\n" in texte
    assert "Réponse avant" not in texte
    vide = {"EFORMS": {"ContractAwardNotice": {"efac:LotResult": {"cbc:TenderResultCode": {"#text": "clos-nw"}}}}}
    assert "Titulaire : aucun" in boamp._article(_avis(nature="ATTRIBUTION", donnees=vide)).insights
    national = {"FNSimple": {"attribution": {"attributionMarche": "Titulaire : Exemple SAS"}}}
    texte = boamp._article(_avis(nature="ATTRIBUTION", donnees=national)).insights
    assert "voir le texte de l'avis" in texte and texte.endswith("Titulaire : Exemple SAS")


@pytest.fixture
def api(monkeypatch):
    vrai_client = httpx.AsyncClient

    async def sans_pause(_s):
        return None

    monkeypatch.setattr(boamp.asyncio, "sleep", sans_pause)

    def brancher(repondre):
        requetes = []

        def handler(request):
            requetes.append(request.url.params)
            return repondre(len(requetes), request.url.params)

        monkeypatch.setattr(boamp.httpx, "AsyncClient", lambda **k: vrai_client(transport=httpx.MockTransport(handler)))
        return requetes

    return brancher


def test_pages_et_filtre_de_titre(api):
    def repondre(_n, params):
        debut = int(params["offset"])
        avis = [_avis(f"26-{i}", objet=f"{'Site' if i % 2 else 'Voirie'} {i}") for i in range(debut, min(debut + 100, 150))]
        return httpx.Response(200, json={"total_count": 150, "results": avis})

    requetes = api(repondre)
    articles = asyncio.run(boamp.scrape_boamp(URL, garder=lambda t: "Site" in t, jours=3, aujourdhui=date(2026, 12, 28)))
    assert [r["offset"] for r in requetes] == ["0", "100"]
    assert requetes[0]["where"].startswith("dateparution >= date'2026-12-25' and type_avis")
    assert len(articles) == 75


def test_avis_corrige_remplace_l_ancien(api):
    corrige = _avis("26-200", etat="RECTIFICATIF", annonce_lie=["26-100"])
    api(lambda n, p: httpx.Response(200, json={"total_count": 2, "results": [corrige, _avis("26-100")]}))
    (article,) = asyncio.run(boamp.scrape_boamp(URL))
    assert article.title.endswith("· avis corrigé") and "Remplace l'avis : 26-100" in article.insights


def test_erreurs_de_l_api(api):
    requetes = api(lambda n, p: httpx.Response(429) if n == 1 else httpx.Response(200, json={"total_count": 0, "results": []}))
    assert asyncio.run(boamp.scrape_boamp(URL)) == [] and len(requetes) == 2
    for reponse in (httpx.Response(403, json={"message": "Quota"}), httpx.Response(200, text="<html>")):
        api(lambda n, p, r=reponse: r)
        with pytest.raises(HTTPException) as exc:
            asyncio.run(boamp.scrape_boamp(URL))
        assert exc.value.status_code == 502 and not source_refusee.est_un_refus(exc.value)


def test_service_passe_par_l_api(monkeypatch):
    appels = []

    async def lister(url, garder=None, *, jours):
        appels.append((url, garder("Site internet"), garder("Voirie"), jours))
        return []

    monkeypatch.setattr(boamp, "scrape_boamp", lister)
    site = {"scraper_type": "boamp", "url": URL, "title_filter": ["site"], "keywords": [], "last_scraped_at": None}
    asyncio.run(service._scrape_site_listing(site, False))
    assert appels == [(URL, True, False, 30)]


def test_un_passage_par_jour_a_6_h():
    source = {"scraper_type": "boamp", "keywords": [], "update_frequency": None,
              "created_at": datetime(2026, 12, 1, tzinfo=MAURICE),
              "last_scraped_at": datetime(2026, 12, 27, 6, 1, tzinfo=MAURICE), "creneau": None, "debut": None}
    six_h = datetime(2026, 12, 28, 6, 0, tzinfo=MAURICE)
    assert frequence.a_scraper(source, six_h) == six_h
    assert frequence.a_scraper({**source, "last_scraped_at": six_h}, six_h + timedelta(hours=9)) is None
