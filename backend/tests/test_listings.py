from .conftest import TEST_USER_ID, add_booking, add_listing, add_user, bookings_of

NEW_LISTING = {
    "title": "Test Property",
    "location": "Test Location",
    "price": 100,
    "rating": 4.5,
    "summary": "Test Summary",
}


def _add(client, auth_headers, **overrides):
    response = client.post(
        "/api/listings/add", json={**NEW_LISTING, **overrides}, headers=auth_headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_add_listing_belongs_to_the_caller(client, auth_headers):
    """The host is whoever is logged in, whatever the body says; The id comes from the database."""
    other = add_user("someone_else")
    body = _add(client, auth_headers, host=other, property_id=777)

    assert body["host"] == TEST_USER_ID
    assert body["property_id"] != 777
    assert body["price"] == 100


def test_adding_a_listing_needs_a_token(client):
    assert client.post("/api/listings/add", json=NEW_LISTING).status_code == 401


def test_a_negative_price_is_refused(client, auth_headers):
    response = client.post(
        "/api/listings/add", json={**NEW_LISTING, "price": -5}, headers=auth_headers
    )
    assert response.status_code == 422


def test_get_listings_by_host(client, auth_headers):
    mine = _add(client, auth_headers)["property_id"]
    add_listing(host=add_user("other_host"))

    response = client.get(f"/api/listings/list/{TEST_USER_ID}", headers=auth_headers)

    assert response.status_code == 200
    assert [item["property_id"] for item in response.json()] == [mine]


def test_list_pages_through_every_listing_once(client):
    ids = [add_listing(title=f"L{i}") for i in range(7)]

    seen, after, pages = [], None, 0
    while True:
        params = {"limit": 3} if after is None else {"limit": 3, "after": after}
        body = client.get("/api/listings/list", params=params).json()
        seen += [item["property_id"] for item in body["items"]]
        pages += 1
        after = body["next_after"]
        if after is None:
            break

    assert seen == ids
    assert pages == 3  # 3 + 3 + 1


def test_a_full_last_page_is_followed_by_an_empty_one(client):
    ids = [add_listing() for _ in range(4)]

    first = client.get("/api/listings/list", params={"limit": 4}).json()
    assert [item["property_id"] for item in first["items"]] == ids
    assert first["next_after"] == ids[-1]

    second = client.get("/api/listings/list", params={"limit": 4, "after": ids[-1]}).json()
    assert second == {"items": [], "next_after": None}


def test_page_size_is_capped(client):
    assert client.get("/api/listings/list", params={"limit": 201}).status_code == 422
    assert client.get("/api/listings/list", params={"limit": 0}).status_code == 422


def test_update_listing(client, auth_headers):
    property_id = _add(client, auth_headers)["property_id"]

    response = client.put(
        f"/api/listings/update/{property_id}", json={"price": 150}, headers=auth_headers
    )

    assert response.status_code == 200
    body = response.json()
    assert body["price"] == 150
    assert body["title"] == NEW_LISTING["title"]  # fields not sent are left alone


def test_update_cannot_move_a_listing_to_another_host(client, auth_headers):
    property_id = _add(client, auth_headers)["property_id"]
    other = add_user("would_be_owner")

    response = client.put(
        f"/api/listings/update/{property_id}",
        json={"host": other, "property_id": 5, "title": "renamed"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["host"] == TEST_USER_ID
    assert response.json()["property_id"] == property_id
    assert response.json()["title"] == "renamed"


def test_delete_listing(client, auth_headers):
    property_id = _add(client, auth_headers)["property_id"]
    add_booking(property_id, "2030-01-01", "2030-01-03")

    response = client.delete(f"/api/listings/delete/{property_id}", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert bookings_of(property_id) == []  # its bookings went with it

    # Deleting again must report the listing as gone.
    response = client.delete(f"/api/listings/delete/{property_id}", headers=auth_headers)
    assert response.status_code == 404


def test_cannot_update_someone_elses_listing(client, auth_headers):
    property_id = add_listing(host=add_user("owner"), price=90)

    response = client.put(
        f"/api/listings/update/{property_id}", json={"price": 1}, headers=auth_headers
    )

    assert response.status_code == 403
    listing = client.get("/api/listings/list").json()["items"][0]
    assert listing["price"] == 90


def test_cannot_delete_someone_elses_listing(client, auth_headers):
    property_id = add_listing(host=add_user("owner"))

    response = client.delete(f"/api/listings/delete/{property_id}", headers=auth_headers)

    assert response.status_code == 403
    assert [item["property_id"] for item in client.get("/api/listings/list").json()["items"]] == [
        property_id
    ]
