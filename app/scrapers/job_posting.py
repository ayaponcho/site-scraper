"""Offre d'emploi décrite en JSON-LD schema.org `JobPosting` : description complète, lieu, contrat, date.

Présent sur les pages d'offres de beaucoup de sites carrières (Accor, Sanofi, Vinci, Kering…), absent d'autres
(Danone, TotalEnergies, EssilorLuxottica) : sans lui, l'extraction habituelle s'applique.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from bs4 import BeautifulSoup
from dateutil import parser as date_parser

# La mission entière, mais sans noyer la base : une offre dépasse rarement 1 500 mots.
DESCRIPTION_MAX = 12_000


@dataclass
class OffreJobPosting:
    description: str
    lieu: str | None
    contrat: str | None
    publiee_le: datetime | None

    def texte(self) -> str:
        """Ce qui est gardé comme extrait de l'article : lieu et contrat en tête, puis la description."""
        entete = " · ".join(
            f"{libelle} : {valeur}" for libelle, valeur in (("Lieu", self.lieu), ("Contrat", self.contrat)) if valeur
        )
        return f"{entete}\n\n{self.description}" if entete else self.description


def _objets(soup: BeautifulSoup) -> list[dict[str, Any]]:
    # Import tardif : analyze importe generic, qui importe ce module.
    from app.scrapers.analyze import _json_ld_objects

    return _json_ld_objects(soup)


def _texte_de_html(brut: str) -> str:
    """Description HTML → texte : un paragraphe par ligne, les puces préfixées de « - »."""
    soup = BeautifulSoup(html.unescape(brut), "lxml")
    for li in soup.find_all("li"):
        li.insert_before("\n- ")
        li.insert_after("\n")
    for tag in soup.find_all(["p", "br", "div", "h1", "h2", "h3", "h4", "ul", "ol"]):
        tag.insert_after("\n")
    lignes = (re.sub(r"[ \t\xa0]+", " ", ligne).strip() for ligne in soup.get_text().splitlines())
    texte = "\n".join(ligne for ligne in lignes if ligne and ligne != "-")
    return texte[:DESCRIPTION_MAX]


def _lieu(brut: Any) -> str | None:
    lieux = brut if isinstance(brut, list) else [brut]
    noms: list[str] = []
    for lieu in lieux:
        if not isinstance(lieu, dict):
            continue
        adresse = lieu.get("address")
        if isinstance(adresse, dict):
            parties = [adresse.get(cle) for cle in ("addressLocality", "addressRegion", "addressCountry")]
            pays = parties[2].get("name") if isinstance(parties[2], dict) else parties[2]
            texte = ", ".join(str(p).strip() for p in (parties[0], parties[1], pays) if p and str(p).strip())
        else:
            texte = str(adresse or lieu.get("name") or "").strip()
        if texte and texte not in noms:
            noms.append(texte)
    return " ; ".join(noms[:3]) or None


def _contrat(brut: Any) -> str | None:
    valeurs = brut if isinstance(brut, list) else [brut]
    texte = ", ".join(str(v).strip() for v in valeurs if v and str(v).strip())
    return texte or None


def _date(brut: Any) -> datetime | None:
    if not brut:
        return None
    try:
        date = date_parser.parse(str(brut))
    except (ValueError, OverflowError, TypeError):
        return None
    return date if date.tzinfo else date.replace(tzinfo=timezone.utc)


def lire_job_posting(soup: BeautifulSoup) -> OffreJobPosting | None:
    """None : pas de JobPosting, ou sans description."""
    for objet in _objets(soup):
        types = objet.get("@type")
        types = types if isinstance(types, list) else [types]
        if not any("jobposting" in str(t).lower() for t in types):
            continue
        description = _texte_de_html(str(objet.get("description") or ""))
        if not description:
            continue
        return OffreJobPosting(
            description=description,
            lieu=_lieu(objet.get("jobLocation")),
            contrat=_contrat(objet.get("employmentType")),
            publiee_le=_date(objet.get("datePosted")),
        )
    return None
