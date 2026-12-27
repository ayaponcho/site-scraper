"""File de collecte de l'extension Chrome : pages refusées au scraper (403)."""
from fastapi import APIRouter, HTTPException

from app import extension_urls
from app.db_errors import raise_if_db_error
from app.schemas import ExtensionUrlCreate, ExtensionUrlRead

router = APIRouter(prefix="/extension-urls", tags=["extension"])


@router.get("")
def get_urls():
    try:
        return {"urls": extension_urls.list_pending()}
    except Exception as exc:
        raise_if_db_error(exc)


@router.post("", status_code=201)
def post_url(body: ExtensionUrlCreate):
    try:
        return {"url": extension_urls.add(str(body.url), body.site_id)}
    except Exception as exc:
        raise_if_db_error(exc)


@router.post("/read")
def post_read(body: ExtensionUrlRead):
    try:
        return extension_urls.mark_read(str(body.url), body.site_id, body.offer, body.expired)
    except Exception as exc:
        raise_if_db_error(exc)


@router.post("/{url_id}/done")
def post_done(url_id: int):
    try:
        done = extension_urls.mark_done(url_id)
    except Exception as exc:
        raise_if_db_error(exc)
    if not done:
        raise HTTPException(status_code=404, detail="URL introuvable")
    return {"ok": True}
