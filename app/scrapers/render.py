"""Lecture d'une landing : rendu JavaScript si le HTML reçu est vide, puis texte complet dans l'ordre."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from bs4.element import PreformattedString, Tag
from fastapi import HTTPException

from app.config import settings
from app.sources_manuelles import refuser_si_manuelle

logger = logging.getLogger(__name__)

# En dessous, le HTML reçu est une coquille (SPA) : on exécute le JavaScript.
MIN_WORDS_STATIC = 80
# En dessous, même après rendu, il n'y a rien à auditer.
MIN_WORDS_AUDIT = 30
MAX_TEXT_CHARS = 12_000

# Ni clé OpenAI ni URL de base dans l'environnement du navigateur.
_BROWSER_ENV = ("PATH", "HOME", "LANG", "SYSTEMROOT", "TEMP", "TMP")
_BLOCKED_TYPES = {"image", "media", "font"}
# Ne pas compter l'audit comme une visite.
_TRACKERS = re.compile(
    r"(^|\.)(licdn\.com|ads\.linkedin\.com|google-analytics\.com|googletagmanager\.com"
    r"|doubleclick\.net|facebook\.net|hotjar\.com|clarity\.ms)$"
)
_INVISIBLE = ("script", "style", "noscript", "template", "svg", "head")
_LABELS = {"h1": "H1", "h2": "H2", "h3": "H3", "h4": "H4", "button": "bouton", "a": "lien", "li": "liste"}

# Un navigateur à la fois : la mémoire du serveur est partagée avec les autres conteneurs.
_browser_slot = asyncio.Semaphore(1)


async def is_public_url(url: str) -> bool:
    """Refuse les adresses internes : le service tourne à côté de la base et des autres conteneurs."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = await asyncio.get_running_loop().getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError):
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)


async def _refuse_internal(request) -> None:
    """Appelé aussi à chaque redirection."""
    if not await is_public_url(str(request.url)):
        raise ValueError("adresse interne refusée")


def _visible_soup(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(_INVISIBLE):
        tag.decompose()
    return soup


def visible_word_count(html: str) -> int:
    return len(re.findall(r"\w+", _visible_soup(html).get_text(" ", strip=True)))


def landing_text(html: str) -> str:
    """Tout le texte visible, dans l'ordre de la page, avec titres, boutons et liens repérés."""
    lines: list[str] = []
    current: Tag | None = None
    parts: list[str] = []

    def flush() -> None:
        text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        if current is None or not re.search(r"\w", text):
            return
        label = _LABELS.get(current.name, "texte")
        if current.get("role") == "button":
            label = "bouton"
        line = f"[{label}] {text}"
        if not lines or lines[-1] != line:
            lines.append(line)

    for node in _visible_soup(html).find_all(string=True):
        if isinstance(node, PreformattedString) or not node.strip():  # commentaires, doctype
            continue
        block = node.find_parent(["h1", "h2", "h3", "h4", "button", "a", "p", "li"]) or node.parent
        if block is not current:
            flush()
            current, parts = block, []
        parts.append(str(node))
    flush()
    return "\n".join(lines)[:MAX_TEXT_CHARS]


async def render_html(url: str) -> str:
    """HTML de la page après exécution de son JavaScript (Chromium sans fenêtre)."""
    refuser_si_manuelle(url)
    from playwright.async_api import async_playwright  # chargé seulement pour les pages qui en ont besoin

    hosts: dict[str, bool] = {}

    async def filter_request(route) -> None:
        request = route.request
        host = urlparse(request.url).hostname or ""
        if request.resource_type in _BLOCKED_TYPES or _TRACKERS.search(host):
            await route.abort()
            return
        if host not in hosts:
            hosts[host] = await is_public_url(request.url)
        if hosts[host]:
            await route.continue_()
        else:
            await route.abort()

    async with _browser_slot, async_playwright() as pw:
        browser = await pw.chromium.launch(
            args=["--disable-dev-shm-usage"],
            env={k: os.environ[k] for k in _BROWSER_ENV if k in os.environ},
            proxy={"server": settings.scrape_http_proxy} if settings.scrape_http_proxy else None,
        )
        try:
            context = await browser.new_context(
                user_agent=settings.user_agent, locale="fr-FR", service_workers="block"
            )
            page = await context.new_page()
            await page.route("**/*", filter_request)
            await page.goto(url, wait_until="domcontentloaded", timeout=settings.scrape_timeout_seconds * 1000)
            # Fini quand le texte ne bouge plus : « networkidle » n'arrive jamais sur certaines pages.
            previous, stable = -1, 0
            for _ in range(30):
                await page.wait_for_timeout(500)
                count = await page.evaluate("document.body ? document.body.innerText.length : 0")
                stable = stable + 1 if count == previous and count > 200 else 0
                if stable >= 3:
                    break
                previous = count
            if not await is_public_url(page.url):
                raise ValueError("redirection vers une adresse interne")
            return await page.content()
        finally:
            await browser.close()


async def load_landing_html(url: str) -> str:
    """HTML exploitable pour l'audit, ou une erreur claire plutôt qu'un audit du vide."""
    from app.scrapers.generic import fetch_html

    if not await is_public_url(url):
        raise HTTPException(status_code=400, detail="URL introuvable ou non publique.")

    html = ""
    try:
        html = await fetch_html(url, guard=_refuse_internal)
    except HTTPException as exc:
        logger.info("Landing fetch failed for %s: %s", url, exc.detail)

    if visible_word_count(html) < MIN_WORDS_STATIC:
        try:
            html = await render_html(url)
        except Exception as exc:
            logger.warning("Landing render failed for %s: %s", url, exc)

    if visible_word_count(html) < MIN_WORDS_AUDIT:
        raise HTTPException(
            status_code=422,
            detail="Impossible de lire le contenu de cette page : aucun audit n'a été fait. "
            "Réessaie, ou donne l'adresse d'une autre page du site.",
        )
    return html
