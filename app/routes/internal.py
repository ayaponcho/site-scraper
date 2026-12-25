"""Appels du backend, sans session navigateur : la relecture continue si l'onglet est fermé."""
from fastapi import APIRouter, HTTPException, Query, Request

from app import service
from app.config import settings
from app.db_errors import raise_if_db_error
from app.schemas import ArticleAnalysisOut

router = APIRouter(prefix="/internal", tags=["internal"])


def _exiger_secret(request: Request) -> None:
    attendu = settings.linkedin_publish_cron_secret.strip()
    if not attendu:
        raise HTTPException(status_code=404, detail="Not Found")
    recu = (request.headers.get("x-cron-secret") or "").strip()
    if recu != attendu:
        raise HTTPException(status_code=401, detail="Secret interne refusé.")


@router.post("/articles/{article_id}/analyze")
async def analyze_article_interne(
    article_id: int,
    request: Request,
    persist: bool = Query(default=True),
    refetch: bool = Query(default=True),
):
    _exiger_secret(request)
    try:
        result = await service.analyze_article(article_id, persist=persist, refetch=refetch)
    except ValueError as exc:
        if str(exc) == "Article not found":
            raise HTTPException(status_code=404, detail="Article introuvable") from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise_if_db_error(exc)
    return {"analysis": ArticleAnalysisOut(**result)}
