from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class ScrapedArticle:
    title: str
    url: str
    insights: str | None = None
    published_at: datetime | None = None
    # URL citées dans le contenu, à ajouter comme nouvelles sources.
    links: list[str] = field(default_factory=list)
    # Personne qui a publié : {"name", "url"}. None si inconnue ou si c'est une entreprise.
    author: dict[str, str] | None = None
