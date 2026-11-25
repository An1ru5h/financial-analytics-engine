"""Firm SSO over OIDC: token verification, roles and entity scope from groups."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core import config, oidc
from app.core.auth import get_current_user, get_optional_current_user
from app.db import models
from app.main import app

ISS = "https://login.firm.internal/realms/sidwell"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(sub="u1", groups=(), key=KEY, aud="sidwell", iss=ISS, exp_in=600, **extra):
    now = int(time.time())
    claims = {"sub": sub, "iss": iss, "aud": aud, "iat": now, "exp": now + exp_in,
              "email": f"{sub}@firm.com", "name": sub.title(), "groups": list(groups), **extra}
    return jwt.encode(claims, key, algorithm="RS256")


@pytest.fixture
def sso(monkeypatch):
    for k, v in dict(AUTH_PROVIDER="oidc", OIDC_ISSUER=ISS, OIDC_CLIENT_ID="sidwell", AUTH_OPTIONAL=False,
                     OIDC_ADMIN_GROUPS=["sidwell-admins"], OIDC_ENTITY_GROUP_PREFIX="sidwell-entity-",
                     OIDC_ORG_NAME=f"Firm {time.time_ns()}").items():
        monkeypatch.setattr(config.settings, k, v)
    real_verify = oidc.verify
    monkeypatch.setattr(oidc, "verify", lambda t, key=None: real_verify(t, key=KEY.public_key()))
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_optional_current_user, None)
    return TestClient(app)


def me(client, tok):
    return client.get("/api/me", headers={"Authorization": f"Bearer {tok}"})


def test_tokens_are_verified(sso):
    assert me(sso, token()).status_code == 200
    assert me(sso, token(key=OTHER)).status_code == 401         # wrong signature
    assert me(sso, token(aud="someone-else")).status_code == 401
    assert me(sso, token(iss="https://evil.example")).status_code == 401
    assert me(sso, token(exp_in=-120)).status_code == 401


def test_roles_and_entity_scope_follow_directory_groups(sso, db_session):
    admin = token("cfo", groups=["sidwell-admins"])
    assert me(sso, admin).status_code == 200
    india = token("priya", groups=["sidwell-users", "sidwell-entity-IN01", "sidwell-entity-in02"])
    assert me(sso, india).status_code == 200

    cfo = db_session.query(models.User).filter_by(firebase_uid="oidc|cfo").one()
    priya = db_session.query(models.User).filter_by(firebase_uid="oidc|priya").one()
    assert cfo.role == "owner" and priya.role == "member" and cfo.org_id == priya.org_id
    codes = lambda u: sorted(r.entity_code for r in db_session.query(models.EntityAccess).filter_by(user_id=u.id))
    assert codes(cfo) == [] and codes(priya) == ["IN01", "IN02"]

    # Moved out of the India group in the directory: scope follows at next sign-in.
    me(sso, token("priya", groups=["sidwell-users", "sidwell-entity-IN01"]))
    db_session.expire_all()
    assert codes(priya) == ["IN01"]

    # An owner's manual grant survives SSO sync; SSO rows don't need touching by hand.
    r = sso.put(f"/api/consolidation/access/{priya.id}", json={"entity_codes": ["AE01"]},
                headers={"Authorization": f"Bearer {admin}"})
    assert r.status_code == 200 and r.json()["entity_codes"] == ["AE01", "IN01"]
    assert sso.get("/api/consolidation/access", headers={"Authorization": f"Bearer {india}"}).status_code == 403


def test_public_auth_config(sso):
    cfg = sso.get("/api/auth/config").json()
    assert cfg == {"provider": "oidc", "issuer": ISS, "client_id": "sidwell", "scopes": "openid profile email",
                   "label": "Sign in with your company account"}


def test_group_claim_helpers(monkeypatch):
    monkeypatch.setattr(config.settings, "OIDC_GROUPS_CLAIM", "roles")
    assert oidc.groups_from({"roles": "Sidwell.Admin"}) == ["Sidwell.Admin"]
    monkeypatch.setattr(config.settings, "OIDC_ENTITY_GROUP_PREFIX", "sidwell-entity-")
    assert oidc.entity_codes_for(["sidwell-entity-nz01", "sidwell-entity-", "other"]) == ["NZ01"]
    monkeypatch.setattr(config.settings, "OIDC_ADMIN_GROUPS", [])
    assert oidc.role_for(["anything"]) is None
