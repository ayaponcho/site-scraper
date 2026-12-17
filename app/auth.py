"""Session TargetMania exigée : même jeton que le backend Nest (session-jwt-auth.guard.ts)."""
from uuid import UUID

import jwt
from fastapi import HTTPException, Request

from app.config import settings

# Valeur par défaut du backend, publique : jamais acceptée ici.
SECRET_PUBLIC = "dev-only-change-JWT_SECRET"


def _session_valide(token: str, secret: str) -> bool:
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
        # Les liens de désinscription portent le même secret, avec un email dans `sub`.
        UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return False
    return True


async def exiger_session(request: Request) -> None:
    """Bearer puis cookie : un Bearer périmé ne masque pas un cookie valide."""
    secret = settings.jwt_secret.strip()
    if not secret or secret == SECRET_PUBLIC:
        raise HTTPException(status_code=503, detail="JWT_SECRET absent : sessions non vérifiables.")

    schema, _, bearer = request.headers.get("authorization", "").partition(" ")
    tokens = [
        bearer.strip() if schema.lower() == "bearer" else "",
        request.cookies.get(settings.linkedin_session_cookie_name, ""),
    ]
    if not any(_session_valide(token, secret) for token in tokens if token):
        raise HTTPException(status_code=401, detail="Connecte-toi pour accéder à la veille et aux analyses.")
