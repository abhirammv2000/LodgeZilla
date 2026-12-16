from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_session, push_to_redis
from ..model.listing import Property
from ..model.tables import ListingRow
from .auth import get_current_user

router = APIRouter()

# Fields a host may change. property_id and host are not among them: the id is the database's,
# and handing a listing to another host is not something an update should do.
_EDITABLE = ("title", "rating", "summary", "price", "location")


def _to_dict(row: ListingRow) -> dict:
    return {
        "property_id": row.property_id,
        "title": row.title,
        "rating": row.rating,
        "summary": row.summary,
        "price": row.price,
        "location": row.location,
        "host": row.host,
    }


@router.get("/list")
def get_listings(
    after: Optional[int] = Query(None, description="Last property_id of the previous page"),
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    """One page of listings, in property_id order.

    Keyset pagination: each page starts after the last id of the one before, so the database
    seeks straight to it through the primary key index. OFFSET would read and throw away every
    earlier row, which gets slower the further in you page.
    """
    query = select(ListingRow).order_by(ListingRow.property_id).limit(limit)
    if after is not None:
        query = query.where(ListingRow.property_id > after)
    rows = session.scalars(query).all()

    push_to_redis("Listed {} properties".format(len(rows)))
    # A short page is the last one. A full page may or may not be, and the next request says.
    next_after = rows[-1].property_id if len(rows) == limit else None
    return {"items": [_to_dict(row) for row in rows], "next_after": next_after}


@router.get("/list/{user_id}")
def get_listings_for_host(user_id: int, session: Session = Depends(get_session)):
    rows = session.scalars(
        select(ListingRow).where(ListingRow.host == user_id).order_by(ListingRow.property_id)
    ).all()
    push_to_redis("Listed {} properties for host {}".format(len(rows), user_id))
    return [_to_dict(row) for row in rows]


@router.post("/add", response_model=Property)
def create_item(
    listing: Property,
    current_user: str = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = ListingRow(
        host=int(current_user), **listing.model_dump(include=set(_EDITABLE))
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        # listings_host_fkey: a valid token whose account has since been deleted
        session.rollback()
        raise HTTPException(status_code=404, detail="User not found")
    push_to_redis("Inserted property id {}".format(row.property_id))
    return _to_dict(row)


def _owned_listing(session: Session, property_id: int, current_user: str) -> ListingRow:
    """The listing, if it exists and the caller is its host. 404 or 403 otherwise.

    current_user is the JWT subject, a string (create_jwt_token stringifies sub), and host is a
    bigint, so both sides are compared as strings.
    """
    row = session.get(ListingRow, property_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Property not found")
    if str(row.host) != str(current_user):
        raise HTTPException(status_code=403, detail="Not the owner of this property")
    return row


@router.put("/update/{property_id}", response_model=Property)
def update_property(
    property_id: int,
    updated_data: Property,
    current_user: str = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = _owned_listing(session, property_id, current_user)
    for field, value in updated_data.model_dump(exclude_unset=True, include=set(_EDITABLE)).items():
        setattr(row, field, value)
    session.commit()
    push_to_redis("Updated property id {}".format(property_id))
    return _to_dict(row)


@router.delete("/delete/{property_id}")
def delete_property(
    property_id: int,
    current_user: str = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    row = _owned_listing(session, property_id, current_user)
    # Its bookings and reviews go with it (ON DELETE CASCADE).
    session.delete(row)
    session.commit()
    push_to_redis("Deleted property id {}".format(property_id))
    return {"status": "success", "message": "Property deleted successfully"}
