import time

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import service
from app.auth import SECRET_PUBLIC, exiger_session
from app.config import settings
from app.main import app

SECRET = "secret-de-test-assez-long-pour-hs256"
COMPTE = "3f2504e0-4f89-41d3-9a0c-0305e82c3301"
client = TestClient(app)


def jeton(secret=SECRET, **champs):
    return jwt.encode({"sub": COMPTE, "exp": time.time() + 60, **champs}, secret, algorithm="HS256")


def lire(bearer=None, cookie=None):
    headers = {}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    if cookie:
        headers["Cookie"] = f"tgm_session={cookie}"
    return client.get("/v1/sites", headers=headers).status_code


@pytest.fixture(autouse=True)
def api(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SECRET)
    monkeypatch.setattr(service, "list_sites", lambda: [])


def test_toutes_les_routes_v1_sont_protegees():
    routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/v1")]
    assert len(routes) > 10
    ouvertes = [r.path for r in routes if exiger_session not in [d.call for d in r.dependant.dependencies]]
    assert ouvertes == ["/v1/internal/articles/{article_id}/analyze"]


def test_session_acceptee():
    assert lire(bearer=jeton()) == 200
    assert lire(cookie=jeton()) == 200
    assert lire(bearer=jeton(exp=1), cookie=jeton()) == 200


@pytest.mark.parametrize(
    "token",
    [
        None,
        "pas-un-jeton",
        jeton(secret="un-autre-secret-assez-long-pour-hs256"),
        jeton(exp=1),
        jeton(sub="camille@exemple.fr"),  # lien de désinscription
        jwt.encode({"sub": COMPTE, "exp": time.time() + 60}, "", algorithm="none"),
        jwt.encode({"sub": COMPTE}, SECRET, algorithm="HS256"),
    ],
)
def test_session_refusee(token):
    assert lire(bearer=token) == 401


@pytest.mark.parametrize("secret", ["", SECRET_PUBLIC])
def test_sans_secret_rien_ne_passe(monkeypatch, secret):
    monkeypatch.setattr(settings, "jwt_secret", secret)
    assert lire(bearer=jeton(secret=SECRET_PUBLIC)) == 503


def test_401_lisible_par_le_front():
    r = client.delete("/v1/sites/1", headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 401
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_health_reste_public():
    assert client.get("/health").status_code == 200
