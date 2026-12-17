"""URL citées dans un post LinkedIn, à suivre comme nouvelles sources."""
import re
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlparse

from bs4 import BeautifulSoup

# Carte d'aperçu, puis lien dans le texte du post. Le reste de la page (menus, commentaires) est ignoré.
LIENS_DU_POST = ("public_post_feed-article-content", "public_post-text")
# Contenu écrit par des tiers : un post ne doit pas noyer la liste des sources.
MAX_LIENS = 10
MAX_LONGUEUR = 2000

_SUIVI = re.compile(
    r"^(?:utm_.*|trk|trkinfo|trackingid|refid|lipi|midtoken|midsig|ref|src|source"
    r"|gclid|fbclid|msclkid|mc_cid|mc_eid|_hsenc|_hsmi)$",
    re.IGNORECASE,
)


def cle_url(url: str) -> str:
    """Même comparaison que `cleUrl` du backend Nest (urls-veille-email.ts) : sans protocole, www ni / final."""
    return re.sub(r"^https?://(?:www\.)?", "", url.strip(), flags=re.IGNORECASE).rstrip("/").lower()


def nom_source(url: str) -> str:
    """Même format que les sources ajoutées par les mails : `site · page`."""
    parsed = urlparse(url)
    hote = (parsed.hostname or "").removeprefix("www.")
    page = unquote(parsed.path).strip("/")
    return (f"{hote} · {page}" if page else hote)[:120]


def _est_linkedin(hote: str) -> bool:
    return hote == "linkedin.com" or hote.endswith(".linkedin.com")


def _a_garder(brut: str) -> str | None:
    try:
        parsed = urlparse(brut.strip())
        hote = (parsed.hostname or "").lower()
        if _est_linkedin(hote) and parsed.path.rstrip("/") == "/redir/redirect":
            parsed = urlparse(parse_qs(parsed.query).get("url", [""])[0].strip())
            hote = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or "." not in hote:
        return None
    if port or parsed.username or parsed.password:
        return None
    if hote == "lnkd.in":  # lien court : la destination n'est pas connue ici
        return None
    if _est_linkedin(hote) and not re.match(r"^/jobs/view/.", parsed.path):
        return None
    params = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if not _SUIVI.match(k)]
    propre = parsed._replace(netloc=hote, query=urlencode(params), fragment="").geturl()
    return propre if len(propre) <= MAX_LONGUEUR else None


def extract_post_links(html: str) -> list[str]:
    """Adresses réelles citées par l'auteur, sans doublon. Aucun lien n'est ouvert."""
    soup = BeautifulSoup(html, "lxml")
    liens: dict[str, str] = {}
    for nom in LIENS_DU_POST:
        for a in soup.select(f'a[data-tracking-control-name="{nom}"][href]'):
            url = _a_garder(a["href"])
            if url:
                liens.setdefault(cle_url(url), url)
    return list(liens.values())[:MAX_LIENS]
