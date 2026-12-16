"""Users, listings, bookings and reviews, with double booking ruled out by the database.

Revision ID: 0001
Revises:
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import DATERANGE, ExcludeConstraint

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Lets a GiST index hold the plain bigint property_id next to the date range, which the
    # exclusion constraint below needs. It is a trusted extension, so the database owner can
    # create it without superuser rights (this works on RDS and Cloud SQL too).
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "users",
        sa.Column("user_id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("password", sa.Text, nullable=False),
        sa.Column("user_type", sa.Text),
        # login looks a user up by name, so two accounts cannot share one
        sa.UniqueConstraint("name", name="users_name_key"),
    )

    op.create_table(
        "listings",
        sa.Column("property_id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "host",
            sa.BigInteger,
            sa.ForeignKey("users.user_id", name="listings_host_fkey"),
            nullable=False,
        ),
        sa.Column("title", sa.Text),
        sa.Column("rating", sa.Float),
        sa.Column("summary", sa.Text),
        sa.Column("price", sa.Integer),
        sa.Column("location", sa.Text),
        sa.CheckConstraint("price IS NULL OR price >= 0", name="listings_price_check"),
    )
    op.create_index("listings_host_idx", "listings", ["host"])

    op.create_table(
        "bookings",
        sa.Column("booking_id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "property_id",
            sa.BigInteger,
            sa.ForeignKey(
                "listings.property_id", name="bookings_property_id_fkey", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.BigInteger,
            sa.ForeignKey("users.user_id", name="bookings_user_id_fkey"),
            nullable=False,
        ),
        # [check-in, check-out). Postgres stores every daterange in this half-open form, so a
        # stay that ends on the 5th and one that starts on the 5th do not overlap.
        sa.Column("stay", DATERANGE, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        # At least one night, and both ends set. An empty range overlaps nothing, so without
        # this a zero-night booking could be stored any number of times.
        sa.CheckConstraint(
            "NOT isempty(stay) AND NOT lower_inf(stay) AND NOT upper_inf(stay)",
            name="bookings_stay_check",
        ),
        # The rule the whole app depends on: no two bookings of one property may overlap. Postgres
        # checks it on every insert, including two inserts racing each other in different
        # transactions; the second one waits for the first and then fails with SQLSTATE 23P01.
        ExcludeConstraint(
            ("property_id", "="),
            ("stay", "&&"),
            name="bookings_no_overlap",
            using="gist",
        ),
    )
    op.create_index("bookings_user_id_idx", "bookings", ["user_id"])

    op.create_table(
        "reviews",
        sa.Column("review_id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column(
            "property_id",
            sa.BigInteger,
            sa.ForeignKey(
                "listings.property_id", name="reviews_property_id_fkey", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.BigInteger,
            sa.ForeignKey("users.user_id", name="reviews_user_id_fkey"),
            nullable=False,
        ),
        sa.Column("comment", sa.Text, nullable=False),
    )
    op.create_index("reviews_property_id_idx", "reviews", ["property_id"])


def downgrade():
    op.drop_table("reviews")
    op.drop_table("bookings")
    op.drop_table("listings")
    op.drop_table("users")
