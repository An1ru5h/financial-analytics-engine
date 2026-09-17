"""Second-seat invite flow: an owner invites a teammate by email; the
teammate accepts and joins the *inviting* org as role="member" instead of
getting a brand-new Organization of their own. See app/api/invites.py."""
from app.db import models


def test_owner_can_create_invite(make_org_owner, authed_client, db_session):
    owner = make_org_owner()
    api = authed_client(owner)

    resp = api.post("/api/invites", json={"email": "teammate@example.com"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "teammate@example.com"
    assert body["token"]
    assert body["link"].endswith(f"/invite/{body['token']}")

    row = db_session.query(models.OrganizationInvite).filter_by(token=body["token"]).first()
    assert row is not None
    assert row.org_id == owner.org_id
    assert row.accepted_at is None


def test_non_owner_cannot_create_invite(make_org_owner, authed_client):
    owner = make_org_owner()
    owner.role = "member"  # simulate a non-owner user
    api = authed_client(owner)

    resp = api.post("/api/invites", json={"email": "teammate@example.com"})
    assert resp.status_code == 403


def test_accept_invite_joins_inviting_org_as_member(
    make_org_owner, authed_client, as_new_firebase_user
):
    owner = make_org_owner()
    api = authed_client(owner)
    invite = api.post("/api/invites", json={"email": "teammate@example.com"}).json()

    accept_api = as_new_firebase_user(uid="new-teammate-uid", email="teammate@example.com")
    resp = accept_api.post("/api/invites/accept", json={"token": invite["token"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["org_id"] == owner.org_id
    assert body["role"] == "member"


def test_accept_invite_twice_fails(make_org_owner, authed_client, as_new_firebase_user):
    owner = make_org_owner()
    api = authed_client(owner)
    invite = api.post("/api/invites", json={"email": "teammate@example.com"}).json()

    accept_api = as_new_firebase_user(uid="new-teammate-uid-2", email="teammate@example.com")
    first = accept_api.post("/api/invites/accept", json={"token": invite["token"]})
    assert first.status_code == 200

    second = accept_api.post("/api/invites/accept", json={"token": invite["token"]})
    assert second.status_code == 400


def test_accept_invite_rejects_unknown_token(as_new_firebase_user):
    accept_api = as_new_firebase_user(uid="some-uid", email="x@example.com")
    resp = accept_api.post("/api/invites/accept", json={"token": "not-a-real-token"})
    assert resp.status_code == 400
