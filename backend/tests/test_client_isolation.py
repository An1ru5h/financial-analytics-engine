"""One firm's login can hold several clients' data — verify a request scoped
to one client can't see another client's data even within the same org, and
that a bad/foreign X-Client-Id fails loud (404) rather than silently
substituting a different client. See app/core/client_scope.py."""


def test_second_client_starts_with_no_sources(make_org_owner, make_client_row, authed_client):
    owner = make_org_owner()
    client_a = make_client_row(owner.org_id, "Client A")
    client_b = make_client_row(owner.org_id, "Client B")

    api = authed_client(owner)

    # Client A: auto-provisions its own sample source on first list.
    resp_a = api.get("/api/sources", headers={"X-Client-Id": str(client_a.id)})
    assert resp_a.status_code == 200
    names_a = {s["name"] for s in resp_a.json()}
    assert "Sample Data (Built-in)" in names_a

    # Client B is a separate row under the same org — it gets its own
    # sample-source copy, not client A's.
    resp_b = api.get("/api/sources", headers={"X-Client-Id": str(client_b.id)})
    assert resp_b.status_code == 200
    ids_a = {s["id"] for s in resp_a.json()}
    ids_b = {s["id"] for s in resp_b.json()}
    assert ids_a.isdisjoint(ids_b)


def test_uploaded_dataset_is_not_visible_from_a_different_client(
    make_org_owner, make_client_row, authed_client
):
    owner = make_org_owner()
    client_a = make_client_row(owner.org_id, "Client A")
    client_b = make_client_row(owner.org_id, "Client B")
    api = authed_client(owner)

    csv = b"category,amount\nHardware,100\nSoftware,200\n"
    upload = api.post(
        "/api/ingestion/dataset",
        headers={"X-Client-Id": str(client_a.id)},
        files={"file": ("spend.csv", csv, "text/csv")},
        data={"name": "Client A Spend"},
    )
    assert upload.status_code == 200
    dataset_id = upload.json()["dataset_id"]

    # Visible to the client it was uploaded under.
    seen_a = api.get("/api/datasets", headers={"X-Client-Id": str(client_a.id)})
    assert dataset_id in {d["id"] for d in seen_a.json()}

    # Not visible to a different client in the same org.
    seen_b = api.get("/api/datasets", headers={"X-Client-Id": str(client_b.id)})
    assert dataset_id not in {d["id"] for d in seen_b.json()}

    # And not directly fetchable while scoped to client B, even by exact id.
    direct = api.get(f"/api/datasets/{dataset_id}", headers={"X-Client-Id": str(client_b.id)})
    assert direct.status_code == 404


def test_unknown_client_id_is_rejected_not_silently_substituted(
    make_org_owner, make_client_row, authed_client
):
    owner = make_org_owner()
    make_client_row(owner.org_id, "Client A")
    api = authed_client(owner)

    resp = api.get("/api/sources", headers={"X-Client-Id": "999999"})
    assert resp.status_code == 404


def test_client_id_from_a_different_org_is_rejected(
    make_org_owner, make_client_row, authed_client
):
    owner_a = make_org_owner()
    owner_b = make_org_owner()
    client_of_b = make_client_row(owner_b.org_id, "Belongs To Org B")

    api_for_a = authed_client(owner_a)
    resp = api_for_a.get("/api/sources", headers={"X-Client-Id": str(client_of_b.id)})
    assert resp.status_code == 404
