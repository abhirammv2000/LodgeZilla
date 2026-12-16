"""The database tables. The schema itself is created by the Alembic migrations in migrations/.

A booking is its own row with a date range, not an entry in a list inside the listing. That lets
Postgres enforce the one rule that matters most here, that no two bookings of a property overlap,
with an exclusion constraint (see the migration). The application code does not have to get a
check-then-write right under concurrency, because the database refuses the second write.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Identity, Integer, Text, func
from sqlalchemy.dialects.postgresql import DATERANGE, Range
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    password: Mapped[str] = mapped_column(Text)
    user_type: Mapped[Optional[str]] = mapped_column(Text)


class ListingRow(Base):
    __tablename__ = "listings"

    property_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    host: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.user_id"), index=True)
    title: Mapped[Optional[str]] = mapped_column(Text)
    rating: Mapped[Optional[float]] = mapped_column(Float)
    summary: Mapped[Optional[str]] = mapped_column(Text)
    # whole dollars per night
    price: Mapped[Optional[int]] = mapped_column(Integer)
    location: Mapped[Optional[str]] = mapped_column(Text)


class BookingRow(Base):
    __tablename__ = "bookings"

    booking_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    property_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("listings.property_id", ondelete="CASCADE")
    )
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.user_id"), index=True)
    # [check-in, check-out): the guest leaves on the last day, so it is free for the next guest
    stay: Mapped[Range] = mapped_column(DATERANGE)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReviewRow(Base):
    """Review text from the Inside Airbnb seed data. Nothing in the API reads it yet."""

    __tablename__ = "reviews"

    review_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    property_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("listings.property_id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.user_id"))
    comment: Mapped[str] = mapped_column(Text)
