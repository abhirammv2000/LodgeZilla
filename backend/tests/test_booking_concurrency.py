"""Many people reserving the same dates at the same moment.

Every caller waits at a barrier and they are all released together, each with its own HTTP
client and its own database connection, so the inserts really do overlap in time.

The first test is a control. It runs the obvious implementation, check for an overlap and then
insert, through the same harness against a table without the exclusion constraint, and expects
it to double book. If it ever stops doing that, the harness is no longer racing anything and the
tests after it prove nothing.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import engine
from app.main import app

from .conftest import add_listing, bookings_of

CALLERS = 24
ROUNDS = 15


def _race(callers, work):
    """Run work(i) on `callers` threads that all start at the same moment; return the results."""
    barrier = threading.Barrier(callers)

    def run(i):
        barrier.wait()
        return work(i)

    with ThreadPoolExecutor(max_workers=callers) as pool:
        return list(pool.map(run, range(callers)))


def _reserve(property_id, start, end, headers):
    client = TestClient(app)  # one per thread, they are not meant to be shared
    response = client.post(
        f"/api/bookings/reserve/{property_id}",
        json={"start_date": start, "end_date": end},
        headers=headers,
    )
    return response.status_code


def test_control_check_then_insert_double_books():
    """The race the exclusion constraint exists to close."""
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE unguarded_bookings (property_id bigint NOT NULL, stay daterange NOT NULL)"
        )
    # Open the pool's connections first, so the first round is not serialized by connecting.
    _race(CALLERS, lambda i: engine.connect().close())
    try:
        doubled = 0
        for round_number in range(ROUNDS):

            def check_then_insert(i, property_id=round_number):
                with engine.begin() as connection:
                    taken = connection.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM unguarded_bookings WHERE property_id = :p"
                            " AND stay && daterange('2031-01-01', '2031-01-05'))"
                        ),
                        {"p": property_id},
                    ).scalar_one()
                    if not taken:
                        connection.execute(
                            text(
                                "INSERT INTO unguarded_bookings"
                                " VALUES (:p, daterange('2031-01-01', '2031-01-05'))"
                            ),
                            {"p": property_id},
                        )

            _race(CALLERS, check_then_insert)
            with engine.connect() as connection:
                stored = connection.execute(
                    text("SELECT count(*) FROM unguarded_bookings WHERE property_id = :p"),
                    {"p": round_number},
                ).scalar_one()
            if stored > 1:
                doubled += 1
        print(f"check-then-insert double booked in {doubled} of {ROUNDS} rounds")
        assert doubled >= 1
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE unguarded_bookings")


def test_exactly_one_of_many_simultaneous_reservations_wins(auth_headers):
    for round_number in range(ROUNDS):
        property_id = add_listing()

        codes = _race(
            CALLERS, lambda i: _reserve(property_id, "2031-01-01", "2031-01-05", auth_headers)
        )

        assert codes.count(200) == 1, f"round {round_number}: {sorted(codes)}"
        assert codes.count(409) == CALLERS - 1, f"round {round_number}: {sorted(codes)}"
        assert bookings_of(property_id) == [("2031-01-01", "2031-01-05")]


def test_different_overlapping_ranges_still_allow_no_overlap(auth_headers):
    property_id = add_listing()
    ranges = [
        ("2031-02-01", "2031-02-05"),
        ("2031-02-04", "2031-02-09"),
        ("2031-02-03", "2031-02-04"),
        ("2031-01-30", "2031-02-02"),
    ]

    codes = _race(CALLERS, lambda i: _reserve(property_id, *ranges[i % len(ranges)], auth_headers))

    # whichever got in first, nothing stored may overlap anything else stored
    stored = bookings_of(property_id)
    assert codes.count(200) == len(stored) >= 1
    assert codes.count(409) == CALLERS - len(stored)
    for i, (a_start, a_end) in enumerate(stored):
        for b_start, b_end in stored[i + 1 :]:
            assert not (a_start < b_end and a_end > b_start), stored


def test_non_overlapping_reservations_all_succeed_together(auth_headers):
    property_id = add_listing()

    codes = _race(
        12,
        lambda i: _reserve(
            property_id, f"2032-{i + 1:02d}-01", f"2032-{i + 1:02d}-10", auth_headers
        ),
    )

    assert codes == [200] * 12
    assert len(bookings_of(property_id)) == 12
