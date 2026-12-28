import re
from datetime import datetime
from typing import Any, Literal

from app.alert_email import ADRESSE_REQUISE as _ADRESSE_REQUISE, TYPE as _TYPE_EMAIL
from app.alert_email import valider as _valider_alert_email
from app.filtre_titre import termes as _termes_filtre
from app.frequence import valider as _valider_frequence
from app.url_recherche import valider as _valider_url_recherche
from pydantic import BaseModel, Field, HttpUrl, ValidationInfo, field_validator, model_validator


ScraperType = Literal["generic", "gartner", "rss", "francetravail", "boamp", "email"]
KeywordsMode = Literal["any", "all"]


def _clean_keywords(values: list[str] | None) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        k = str(raw).strip()
        if not k:
            continue
        key = k.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(k)
    return out


class ArticlesASupprimer(BaseModel):
    """Articles d'une source à supprimer : `article_ids`, ou tous avec `tous`."""

    article_ids: list[int] | None = Field(default=None, max_length=1000)
    tous: bool = False


class SiteCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    url: HttpUrl
    scraper_type: ScraperType = "generic"
    enabled: bool = True
    keywords: list[str] = Field(default_factory=list)
    keywords_mode: KeywordsMode = "any"
    # Sources HTML : ne garder que les liens dont le titre contient un de ces termes.
    title_filter: list[str] = Field(default_factory=list)
    # Site carrières : page de recherche des offres, en secours de `url`. Voir app/url_recherche.py.
    search_url: str | None = None
    # Expéditeurs des alertes d'offres, reçues sur tgm.deliv2@gmail.com. Plusieurs adresses séparées par une virgule. Voir app/alert_email.py.
    alert_email: str | None = None
    # Absent ou null : fréquence par défaut. Voir app/frequence.py.
    update_frequency: dict | None = None

    @field_validator("title_filter", mode="before")
    @classmethod
    def coerce_title_filter(cls, v: Any) -> list[str]:
        return _termes_filtre(v)

    @field_validator("search_url", mode="before")
    @classmethod
    def coerce_search_url(cls, v: Any) -> str | None:
        return _valider_url_recherche(v) or None

    @field_validator("alert_email", mode="before")
    @classmethod
    def coerce_alert_email(cls, v: Any) -> str | None:
        return _valider_alert_email(v) or None

    @field_validator("update_frequency", mode="before")
    @classmethod
    def coerce_update_frequency(cls, v: Any) -> dict | None:
        return _valider_frequence(v)

    @field_validator("keywords", mode="before")
    @classmethod
    def coerce_keywords(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            parts = re_split_keywords(v)
            return parts
        if isinstance(v, list):
            return [str(x) for x in v]
        return []

    @model_validator(mode="after")
    def validate_rss_keywords(self) -> "SiteCreate":
        self.keywords = _clean_keywords(self.keywords)
        if self.scraper_type == "rss" and not self.keywords:
            raise ValueError("Au moins un mot-clé est obligatoire pour un flux RSS")
        if self.scraper_type == _TYPE_EMAIL and not self.alert_email:
            raise ValueError(_ADRESSE_REQUISE)
        return self


class ExtensionUrlCreate(BaseModel):
    url: HttpUrl
    site_id: int | None = None


_BALISE = re.compile(r"</?[a-zA-Z][^<>]*>|\x00")


class OffreLue(BaseModel):
    """Offre lue par l'extension. Texte venu d'une page tierce : sans balise et coupé."""

    title: str = Field(min_length=1)
    company: str = ""
    location: str = ""
    workplace: str = ""
    rate: str = ""
    contract: str = ""
    skills: str = ""
    need: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def nettoyer(cls, v: Any, info: ValidationInfo) -> str:
        limite = 20000 if info.field_name == "need" else 300
        return _BALISE.sub("", str(v or ""))[:limite].strip()


class ExtensionUrlRead(BaseModel):
    url: HttpUrl
    # Source ouverte depuis /tools/veille : sûre même si le site a redirigé.
    site_id: int | None = None
    # Absente pour une liste d'offres ou une page entreprise.
    offer: OffreLue | None = None
    # La page dit que l'offre n'est plus disponible : la source passe à « Terminée ».
    expired: bool = False


class SiteUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    url: HttpUrl | None = None
    scraper_type: ScraperType | None = None
    enabled: bool | None = None
    keywords: list[str] | None = None
    keywords_mode: KeywordsMode | None = None
    title_filter: list[str] | None = None
    # Site carrières : page de recherche des offres, en secours de `url`. "" : retirée. Voir app/url_recherche.py.
    search_url: str | None = None
    # Expéditeurs des alertes d'offres. "" : retirées. Plusieurs adresses séparées par une virgule. Voir app/alert_email.py.
    alert_email: str | None = None
    # null : fréquence par défaut. Voir app/frequence.py.
    update_frequency: dict | None = None

    @field_validator("title_filter", mode="before")
    @classmethod
    def coerce_title_filter(cls, v: Any) -> list[str] | None:
        return None if v is None else _termes_filtre(v)

    @field_validator("search_url", mode="before")
    @classmethod
    def coerce_search_url(cls, v: Any) -> str | None:
        return _valider_url_recherche(v)

    @field_validator("alert_email", mode="before")
    @classmethod
    def coerce_alert_email(cls, v: Any) -> str | None:
        return _valider_alert_email(v)

    @field_validator("update_frequency", mode="before")
    @classmethod
    def coerce_update_frequency(cls, v: Any) -> dict | None:
        return _valider_frequence(v)

    @field_validator("keywords", mode="before")
    @classmethod
    def coerce_keywords(cls, v: Any) -> list[str] | None:
        if v is None:
            return None
        if isinstance(v, str):
            return re_split_keywords(v)
        if isinstance(v, list):
            return [str(x) for x in v]
        return None

    @model_validator(mode="after")
    def validate_rss_keywords(self) -> "SiteUpdate":
        if self.keywords is not None:
            self.keywords = _clean_keywords(self.keywords)
        if self.scraper_type == "rss" and self.keywords is not None and not self.keywords:
            raise ValueError("Au moins un mot-clé est obligatoire pour un flux RSS")
        return self


def re_split_keywords(raw: str) -> list[str]:
    parts: list[str] = []
    for chunk in raw.replace(";", ",").replace("\n", ",").split(","):
        k = chunk.strip()
        if k:
            parts.append(k)
    return parts


class SiteOut(BaseModel):
    id: int
    name: str
    url: str
    scraper_type: ScraperType
    enabled: bool
    last_scraped_at: datetime | None
    created_at: datetime
    article_count: int = 0
    parent_site_id: int | None = None
    keywords: list[str] = Field(default_factory=list)
    keywords_mode: KeywordsMode = "any"
    title_filter: list[str] = Field(default_factory=list)
    search_url: str | None = None
    alert_email: str | None = None
    update_frequency: dict | None = None
    # Le site a répondu 403 : plus de relance tant que l'URL de recherche n'est pas renseignée.
    refused_at: datetime | None = None
    # L'offre n'est plus disponible (app/offre_terminee.py).
    closed_at: datetime | None = None
    # Analyse « manuel » : à relire à la main (lien sans texte, post sans offre…). Plus de passage automatique.
    manual_reason: str | None = None
    manual_since: datetime | None = None


class ArticleOut(BaseModel):
    id: int
    site_id: int
    site_name: str | None = None
    title: str
    url: str
    insights: str | None
    published_at: datetime | None
    scraped_at: datetime
    analysis_json: dict[str, Any] | None = None


class AuthorOut(BaseModel):
    name: str
    url: str


class FichesOffres(BaseModel):
    """Bilan du backend : fiches mission Presales des offres relues. `erreur` : le backend n'a pas répondu."""

    avecTexte: int = 0
    creees: int = 0
    existantes: int = 0
    pasUneOffre: list[str] = []
    echecs: list[str] = []
    reportees: int = 0
    erreur: str | None = None


class OffresRelues(BaseModel):
    relues: int
    # Offres dont la page a donné le texte de la mission.
    avec_texte: int
    echecs: list[str] = []
    # Null : appel au backend non configuré, le front crée alors les fiches.
    fiches: FichesOffres | None = None


class ScrapeResult(BaseModel):
    site_id: int
    new_articles: int
    updated_articles: int
    total_found: int
    new_sources: int = 0
    # Auteur du post LinkedIn lu, non enregistré ici.
    author: AuthorOut | None = None
    # Site carrières (« recrutement » + « interne ») : offres relues pendant ce scrape. Null pour les autres.
    offres: OffresRelues | None = None


class AnalysisFieldOut(BaseModel):
    key: str
    label: str
    value: str | int | float | None = None
    raw: str | None = None
    source: str
    confidence: float


class AnalysisFieldUpdate(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    label: str | None = Field(default=None, max_length=200)
    value: str | int | float | None = None
    raw: str | None = None
    source: str | None = Field(default="manual", max_length=200)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class AnalysisFieldsUpdateBody(BaseModel):
    fields: list[AnalysisFieldUpdate] = Field(min_length=1)


class AnalysisKeyPointsUpdateBody(BaseModel):
    key_points: dict[str, Any]


class AnalysisDateOut(BaseModel):
    kind: str
    raw: str
    parsed: str | None = None
    source: str
    confidence: float


class AnalysisSectionOut(BaseModel):
    type: str
    text: str
    level: int | None = None
    index: int | None = None


class ArticleAnalysisOut(BaseModel):
    article_id: int
    url: str
    analyzed_at: datetime
    persisted: bool
    http_status: int
    fields: list[AnalysisFieldOut]
    dates_found: list[AnalysisDateOut]
    sections: list[AnalysisSectionOut]
    tags: list[str]
    warnings: list[str]
    key_points: dict[str, Any] | None = None
    supprime: bool = False
