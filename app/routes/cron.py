"""Passage quotidien de la veille : état, réglage et lancement à la demande."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app import cron, frequence
from app.db_errors import raise_if_db_error

router = APIRouter(prefix="/cron", tags=["cron"])


class CronReglage(BaseModel):
    quantite: int = Field(ge=1, le=cron.QUANTITE_MAX)


@router.get("")
def get_cron():
    try:
        return cron.etat()
    except Exception as exc:
        raise_if_db_error(exc)


@router.patch("")
def patch_cron(body: CronReglage):
    try:
        cron.regler(body.quantite)
        return cron.etat()
    except Exception as exc:
        raise_if_db_error(exc)


@router.get("/frequences")
def get_frequences():
    """Sources à fréquence de mise à jour : règle, prochain créneau, résultat de la dernière mise à jour."""
    try:
        return frequence.etat()
    except Exception as exc:
        raise_if_db_error(exc)


# `async` : le passage démarre dans la boucle du serveur.
@router.post("/run", status_code=202)
async def post_run():
    try:
        lance = cron.forcer()
    except Exception as exc:
        raise_if_db_error(exc)
    if not lance:
        raise HTTPException(status_code=409, detail="Un passage est déjà en cours.")
    return cron.etat()
