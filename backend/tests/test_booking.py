"""Search: does the overlap query separate a free listing from a booked one on every boundary."""
import pytest

from .conftest import add_booking, add_listing


def _search(client, destination="OverlapCity", from_date="2024-06-05", to_date="2024-06-10"):
    response = client.get(
        "/api/bookings/search",
        params={"destination": destination, "from_date": from_date, "to_date": to_date},
    )
    assert response.status_code == 200, response.text
    return {p["property_id"] for p in response.json()}


@pytest.fixture
def listings():
    ids = {
        "overlapping": add_listing(location="OverlapCity"),
        "adjacent_before": add_listing(location="OverlapCity"),
        "adjacent_after": add_listing(location="OverlapCity"),
        "never_booked": add_listing(location="OverlapCity"),
        "elsewhere": add_listing(location="Somewhere Else"),
    }
    add_booking(ids["overlapping"], "2024-06-07", "2024-06-08")
    # Touch the search window's edges without overlapping it: checking out the day the search
    # starts, or checking in the day it ends, is not a conflict.
    add_booking(ids["adjacent_before"], "2024-06-01", "2024-06-05")
    add_booking(ids["adjacent_after"], "2024-06-10", "2024-06-15")
    return ids


def test_overlapping_booking_is_excluded(client, listings):
    assert listings["overlapping"] not in _search(client)


def test_adjacent_non_overlapping_bookings_are_included(client, listings):
    found = _search(client)
    assert listings["adjacent_before"] in found
    assert listings["adjacent_after"] in found


def test_a_listing_with_no_bookings_is_included(client, listings):
    assert listings["never_booked"] in _search(client)


def test_other_destinations_are_not(client, listings):
    assert listings["elsewhere"] not in _search(client)


def test_destination_matches_part_of_the_location_in_any_case(client, listings):
    assert listings["never_booked"] in _search(client, destination="overlap")


@pytest.mark.parametrize("destination", ["%", "_", "Overlap%City", "\\"])
def test_like_wildcards_in_the_destination_are_literal(client, listings, destination):
    """A search for "%" must not match every location."""
    assert _search(client, destination=destination) == set()


@pytest.mark.parametrize(
    "from_date,to_date",
    [("2024-06-10", "2024-06-05"), ("2024-06-05", "2024-06-05"), ("June 5", "2024-06-10")],
)
def test_a_bad_search_range_is_422(client, from_date, to_date):
    response = client.get(
        "/api/bookings/search",
        params={"destination": "x", "from_date": from_date, "to_date": to_date},
    )
    assert response.status_code == 422
