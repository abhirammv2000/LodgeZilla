"""Reserving dates that are already taken, and the inputs that must not get through.

These run one request at a time. test_booking_concurrency.py fires them at the same moment.
"""
import pytest

from app.routes.auth import create_jwt_token

from .conftest import TEST_USER_ID, add_listing, bookings_of


@pytest.fixture
def listing():
    return add_listing(location="ConflictTown")


def _reserve(client, headers, property_id, start, end):
    return client.post(
        f"/api/bookings/reserve/{property_id}",
        json={"start_date": start, "end_date": end},
        headers=headers,
    )


def test_a_reservation_is_recorded(client, auth_headers, listing):
    response = _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-05")

    assert response.status_code == 200
    booking = response.json()["booking"]
    assert booking["property_id"] == listing
    assert booking["user_id"] == TEST_USER_ID
    assert (booking["start_date"], booking["end_date"]) == ("2030-06-01", "2030-06-05")
    assert bookings_of(listing) == [("2030-06-01", "2030-06-05")]


def test_reserving_needs_a_token(client, listing):
    response = client.post(
        f"/api/bookings/reserve/{listing}",
        json={"start_date": "2030-06-01", "end_date": "2030-06-05"},
    )
    assert response.status_code == 401


def test_the_same_dates_cannot_be_reserved_twice(client, auth_headers, listing):
    assert _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-05").status_code == 200

    second = _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-05")

    assert second.status_code == 409
    assert "already booked" in second.json()["detail"]
    assert len(bookings_of(listing)) == 1


@pytest.mark.parametrize(
    "start,end,label",
    [
        ("2030-06-03", "2030-06-08", "overlaps the end"),
        ("2030-05-28", "2030-06-02", "overlaps the start"),
        ("2030-06-02", "2030-06-04", "sits inside"),
        ("2030-05-20", "2030-06-20", "contains it"),
    ],
)
def test_every_kind_of_overlap_is_refused(client, auth_headers, listing, start, end, label):
    assert _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-05").status_code == 200

    response = _reserve(client, auth_headers, listing, start, end)

    assert response.status_code == 409, label
    assert bookings_of(listing) == [("2030-06-01", "2030-06-05")]


def test_back_to_back_stays_are_allowed(client, auth_headers, listing):
    """Checking out the day the next guest checks in is not a conflict (search agrees)."""
    assert _reserve(client, auth_headers, listing, "2030-06-05", "2030-06-08").status_code == 200
    assert _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-05").status_code == 200
    assert _reserve(client, auth_headers, listing, "2030-06-08", "2030-06-10").status_code == 200
    assert len(bookings_of(listing)) == 3


def test_the_same_dates_at_another_listing_are_fine(client, auth_headers, listing):
    other = add_listing(location="ConflictTown")
    assert _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-05").status_code == 200
    assert _reserve(client, auth_headers, other, "2030-06-01", "2030-06-05").status_code == 200


def test_search_and_reserve_agree(client, auth_headers, listing):
    params = {"destination": "ConflictTown", "from_date": "2030-06-02", "to_date": "2030-06-04"}
    assert [p["property_id"] for p in client.get("/api/bookings/search", params=params).json()] == [
        listing
    ]

    assert _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-05").status_code == 200

    assert client.get("/api/bookings/search", params=params).json() == []


def test_an_unknown_property_is_404_not_409(client, auth_headers):
    response = _reserve(client, auth_headers, 99999998, "2030-06-01", "2030-06-05")
    assert response.status_code == 404
    assert response.json()["detail"] == "Property not found"


def test_an_unknown_user_cannot_leave_a_booking_behind(client, listing):
    """A correctly signed token for an account that does not exist."""
    ghost = create_jwt_token({"sub": "424242", "userType": "tourist"})

    headers = {"Authorization": f"Bearer {ghost}"}
    response = _reserve(client, headers, listing, "2030-06-01", "2030-06-05")

    assert response.status_code == 404
    assert response.json()["detail"] == "User not found"
    assert bookings_of(listing) == []


@pytest.mark.parametrize(
    "start,end",
    [
        ("next week", "2030-06-05"),
        ("2030-06-01", "soon"),
        ("2030-6-1", "2030-06-05"),
        ("20300601", "20300605"),
        ("2030-02-30", "2030-03-02"),  # no such day
        ("2030-06-05", "2030-06-01"),  # ends before it starts
        ("2030-06-01", "2030-06-01"),  # zero nights
        ("", ""),
    ],
)
def test_bad_dates_are_422_and_change_nothing(client, auth_headers, listing, start, end):
    response = _reserve(client, auth_headers, listing, start, end)

    assert response.status_code == 422, response.text
    assert bookings_of(listing) == []


def test_one_night_is_the_shortest_stay(client, auth_headers, listing):
    assert _reserve(client, auth_headers, listing, "2030-06-01", "2030-06-02").status_code == 200
