import re
from urllib.parse import unquote, urlparse


def canonical_article_url(url: str) -> str:
    """URL normalisée pour éviter les doublons (www, slash, encodage +, etc.)."""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme or "https"
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = unquote(parsed.path.rstrip("/"))
    return f"{scheme}://{host}{path}"


def page_key(url: str) -> str:
    """Même page malgré le sous-domaine, les paramètres de suivi ou le slash final.

    Même règle que `clePageCollecte` dans l'extension Chrome (presalesOverlayWidget.js).
    """
    parsed = urlparse(url.strip())
    host = re.sub(r"^www\.", "", (parsed.hostname or "").lower())
    host = re.sub(r"^.+\.(?=linkedin\.com$)", "", host)
    path = unquote(parsed.path)
    offre = re.search(r"/jobs/view/(?:[^/]*-)?(\d+)", path)
    if host == "linkedin.com" and offre:
        return f"{host}/jobs/view/{offre[1]}"
    # Même post LinkedIn : `/posts/…-activity-123` et `/feed/update/urn:li:activity:123`.
    if host == "linkedin.com" and re.match(r"^/(posts|feed/update)/.", path):
        ident = re.search(r"(?:activity|ugcPost|share)[-:](\d{10,})", path, re.IGNORECASE)
        return f"{host}/post/{ident.group(1) if ident else path.rstrip('/').lower()}"
    # Cadremploi : toutes les offres ont le même chemin, seul `offreId` les distingue.
    if re.search(r"(^|\.)cadremploi\.fr$", host) and re.search(r"/detail_offre/?$", path, re.IGNORECASE):
        offre_id = re.search(r"(?:^|&)offreId=(\d+)(?:&|$)", parsed.query, re.IGNORECASE)
        if offre_id:
            return f"{host}/emploi/detail_offre?offreId={offre_id[1]}"
    # Une liste ou une recherche n'est la même page qu'avec les mêmes paramètres.
    liste = re.search(r"/(search|search-results|matches|liste_offres)\b", path)
    return host + path.rstrip("/") + (f"?{parsed.query}" if liste and parsed.query else "")
