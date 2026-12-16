import datetime
import re

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import exists, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_session, push_to_redis
from ..model.tables import BookingRow, ListingRow
from .auth import get_current_user

router = APIRouter()

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# SQLSTATEs Postgres reports for the constraints a booking can break
_EXCLUSION_VIOLATION = "23P01"
_FOREIGN_KEY_VIOLATION = "23503"


def _parse_dates(start: str, end: str, start_name: str, end_name: str):
    """Two YYYY-MM-DD dates, check-in before check-out. 422 for anything else.

    A stay is at least one night. Equal dates would make an empty range, which overlaps nothing,
    so it would neither block anyone nor be blocked.
    """
    parsed = []
    for name, value in ((start_name, start), (end_name, end)):
        try:
            if not _ISO_DATE.match(value):
                raise ValueError
            parsed.append(datetime.date.fromisoformat(value))
        except ValueError:
            raise HTTPException(status_code=422, detail=f"{name} must be a date like 2024-06-30")
    if parsed[1] <= parsed[0]:
        raise HTTPException(status_code=422, detail=f"{end_name} must be after {start_name}")
    return parsed


def _like_pattern(text: str) -> str:
    """A LIKE pattern matching `text` anywhere, with its own % and _ taken literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@router.get("/search")
def search_properties(
    destination: str = Query(..., title="Destination"),
    from_date: str = Query(..., title="From Date"),
    to_date: str = Query(..., title="To Date"),
    session: Session = Depends(get_session),
):
    """Listings in `destination` with no booking overlapping [from_date, to_date)."""
    start, end = _parse_dates(from_date, to_date, "from_date", "to_date")

    # The same && the exclusion constraint uses, so search can never offer dates that reserve
    # would refuse. The constraint's GiST index on (property_id, stay) answers this probe.
    booked = exists().where(
        BookingRow.property_id == ListingRow.property_id,
        BookingRow.stay.op("&&")(func.daterange(start, end)),
    )
    rows = session.execute(
        select(
            ListingRow.property_id,
            ListingRow.title,
            ListingRow.price,
            ListingRow.location,
            ListingRow.rating,
            ListingRow.summary,
        )
        .where(ListingRow.location.ilike(_like_pattern(destination), escape="\\"), ~booked)
        .order_by(ListingRow.property_id)
    ).all()

    push_to_redis(
        "Search '{}' {} to {} matched {} properties".format(destination, start, end, len(rows))
    )
    return [row._asdict() for row in rows]


@router.post("/reserve/{property_id}")
def reserve_property(
    property_id: int,
    start_date: str = Body(...),
    end_date: str = Body(...),
    current_user: str = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Book a property from check-in to check-out, or answer 409 if any night is taken.

    Two requests for overlapping dates can arrive at the same moment, on this process or another
    replica, so "is it free?" and "book it" cannot be two separate steps. Two things make them one:

    1. The listing's row is locked (FOR NO KEY UPDATE) before the insert, so reservations for one
       listing take turns while other listings are unaffected. Without this, racing inserts each
       wait on the other's uncommitted row inside the exclusion constraint check and Postgres
       has to break the deadlock by cancelling one (the tests hit this under 24 callers).
    2. The exclusion constraint bookings_no_overlap refuses an overlapping stay. With the lock this
       is what turns the loser into a 409, and it still holds for any write that skips this code.
    """
    start, end = _parse_dates(start_date, end_date, "start_date", "end_date")
    user_id = int(current_user)

    locked = session.scalar(
        select(ListingRow.property_id)
        .where(ListingRow.property_id == property_id)
        .with_for_update(key_share=True)
    )
    if locked is None:
        session.rollback()
        raise HTTPException(status_code=404, detail="Property not found")

    try:
        booking_id = session.execute(
            insert(BookingRow)
            .values(property_id=property_id, user_id=user_id, stay=func.daterange(start, end))
            .returning(BookingRow.booking_id)
        ).scalar_one()
        session.commit()
    except IntegrityError as error:
        session.rollback()
        sqlstate = getattr(error.orig, "sqlstate", None)
        constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
        if sqlstate == _EXCLUSION_VIOLATION:
            raise HTTPException(
                status_code=409, detail="Property is already booked for those dates"
            )
        if sqlstate == _FOREIGN_KEY_VIOLATION and constraint == "bookings_user_id_fkey":
            raise HTTPException(status_code=404, detail="User not found")
        raise

    push_to_redis("Reserved property {} for user {}".format(property_id, user_id))
    return {
        "message": "Reservation successful",
        "booking": {
            "booking_id": booking_id,
            "property_id": property_id,
            "user_id": user_id,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        },
    }
