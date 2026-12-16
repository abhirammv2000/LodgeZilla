"""One-off loader: cleans the Inside Airbnb CSV exports and seeds Postgres.

Run from the `backend/` directory, after `alembic upgrade head`:  python clean_and_ingest_data.py

Files are matched by prefix: listings-{city}.csv and reviews-{city}.csv. Every reviewer becomes an
account with a random password that is printed nowhere, so create your own account through the
UI's sign-up form to log in. Each account is randomly a host or a tourist, and every listing gets
a random host.
"""
import os
import random
import time

import emoji
import pandas as pd
from bs4 import BeautifulSoup
from sqlalchemy import insert, text

from app.db import engine
from app.model.tables import ListingRow, ReviewRow, UserRow
from app.util.utils import generate_password

DATA_DIR = "app/data"
BATCH = 5_000


def _csvs(prefix):
    for name in sorted(os.listdir(DATA_DIR)):
        if name.lower().startswith(prefix):
            yield name, os.path.join(DATA_DIR, name)


def _squash(text_value):
    return " ".join(str(text_value).split())


def _price(value):
    """'$1,234.00' -> 1234 whole dollars."""
    value = str(value)
    if "$" in value:
        value = value.split("$")[1].replace(",", "")
    try:
        return int(round(float(value)))
    except ValueError:
        return 0


def read_listings():
    frames = []
    for name, path in _csvs("listings"):
        # ids as strings first: some are 18 digits, which a float64 column would round
        df = pd.read_csv(path, dtype={"id": "string"})
        df = df[df["id"].notna() & df["name"].notna()].copy()
        for column in ("description", "neighborhood_overview", "neighbourhood_cleansed"):
            df[column] = df[column].fillna("")
        city = os.path.splitext(name)[0].split("-")[1]
        frames.append(
            pd.DataFrame(
                {
                    "property_id": df["id"].astype("int64"),
                    "title": df["name"]
                    .str.replace("★[0-9.]+", "", regex=True)
                    .apply(lambda x: _squash(" ".join(x.split("·")))),
                    "rating": df["name"].str.extract("★([0-9.]+)")[0].fillna(0).astype(float),
                    "summary": (
                        df["description"].apply(_squash)
                        + " "
                        + df["neighborhood_overview"].apply(_squash)
                    ).apply(lambda x: BeautifulSoup(x, "html.parser").text),
                    "price": df["price"].fillna(0).apply(_price),
                    "location": city + ", " + df["neighbourhood_cleansed"],
                }
            )
        )
    listings = pd.concat(frames).drop_duplicates("property_id")
    return listings.to_dict(orient="records")


def read_reviews(listing_ids):
    """(users, reviews). Reviews of listings that were not loaded are dropped."""
    users, reviews = {}, []
    for _, path in _csvs("reviews"):
        df = pd.read_csv(path, dtype={"listing_id": "string", "reviewer_id": "string"})
        df = df[df["listing_id"].notna() & df["reviewer_id"].notna()]
        df = df.fillna({"comments": "", "reviewer_name": "guest"})
        for listing_id, reviewer_id, reviewer_name, comment in zip(
            df["listing_id"].astype("int64"),
            df["reviewer_id"].astype("int64"),
            df["reviewer_name"],
            df["comments"],
        ):
            if listing_id not in listing_ids:
                continue
            if reviewer_id not in users:
                users[reviewer_id] = {
                    "user_id": reviewer_id,
                    # names are unique (login is by name) and reviewer names repeat
                    "name": f"{reviewer_name} ({reviewer_id})",
                    "password": generate_password(),
                    "user_type": random.choice(["host", "tourist"]),
                }
            comment = BeautifulSoup(comment, "html.parser").text
            reviews.append(
                {
                    "property_id": listing_id,
                    "user_id": reviewer_id,
                    "comment": emoji.demojize(comment.strip()),
                }
            )
    return list(users.values()), reviews


def _insert(connection, table, rows):
    for i in range(0, len(rows), BATCH):
        connection.execute(insert(table), rows[i : i + BATCH])


def main():
    started = time.time()
    listings = read_listings()
    users, reviews = read_reviews({row["property_id"] for row in listings})
    hosts = [user["user_id"] for user in users if user["user_type"] == "host"]
    if not hosts:
        raise SystemExit("No reviewers to make hosts of; is app/data empty?")
    for row in listings:
        row["host"] = random.choice(hosts)

    with engine.begin() as connection:
        _insert(connection, UserRow, users)
        _insert(connection, ListingRow, listings)
        _insert(connection, ReviewRow, reviews)
        # The seed rows carry their own ids, so move each id sequence past them; otherwise the
        # next sign-up or new listing would be handed an id that is already taken.
        for table, column in (("users", "user_id"), ("listings", "property_id")):
            connection.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'),"
                    f" (SELECT max({column}) FROM {table}))"
                )
            )

    print(
        f"{len(users):,} users, {len(listings):,} listings, {len(reviews):,} reviews"
        f" in {time.time() - started:.1f}s"
    )


if __name__ == "__main__":
    main()
