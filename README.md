# LodgeZilla

A short-term lodging marketplace. Hosts list properties, tourists search them by
destination and date range and reserve the ones that are free.

The stack is a FastAPI backend over PostgreSQL, a Create React App frontend, and a
Redis queue that carries an activity log to a worker. Kubernetes manifests for
the whole thing live in [deployments/](deployments/).

**Live demo:** https://lodgezilla.vercel.app

Sign up as a tourist with any name, search Dallas for any dates, and book a
stay. To see the double-booking guard, open the same listing in two tabs and
reserve it in both: the second is refused by the database and the page says
so. The frontend runs on Vercel, the API on Cloud Run and Postgres on Neon,
loaded with 5,604 Dallas listings and 199,896 reviews. The API scales to
zero, so the first search after a quiet spell takes a few seconds.

---

## Architecture

```
  React UI  ──HTTP/JWT──▶  FastAPI  ──▶  PostgreSQL (users, listings, bookings, reviews)
 (port 3000)                (8000)   │
                                     └──▶  Redis   ──▶  consume_redis worker
                                          (queue)        (activity log)
```

- **Auth**: `POST /api/auth/token` returns a 30-minute HS256 JWT. The token's
  `sub` is the user id and its `userType` claim (`host` or `tourist`) decides
  which page the UI routes to after login.
- **Listings**: CRUD over the `listings` table. Every write is authenticated,
  a new listing belongs to whoever is logged in, and only its host can change or
  delete it.
- **Bookings**: one row per stay, with the dates as a Postgres `daterange`.
  Search returns listings with no booking overlapping the requested dates, and
  an exclusion constraint makes it impossible to store two overlapping bookings
  of one listing (see [Double booking](#double-booking)).
- **Schema**: Alembic migrations in [backend/migrations/](backend/migrations/).
- **Redis**: every request pushes a one-line activity message onto a list that
  [backend/app/util/consume_redis.py](backend/app/util/consume_redis.py) drains.
  It is a side channel: if Redis is unreachable the request still succeeds and a
  warning is logged.

---

## Prerequisites

- Python 3.11
- Node 20
- PostgreSQL 13 or newer (the `btree_gist` extension ships with it)
- Redis (optional, the API runs without it)

---

## Running it locally

### Backend

```bash
cd backend
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env        # then edit it, see Configuration below
alembic upgrade head        # create or update the schema
python run.py               # http://localhost:8000
```

Interactive API docs are served at <http://localhost:8000/docs>.

Or run everything at once (Postgres, Redis, API, UI) with `docker-compose up --build`.
The API container applies the migrations before it starts.

### Frontend

```bash
cd frontend
npm install
cp .env.example .env        # only needed if the API is not on 127.0.0.1:8000
npm start                   # http://localhost:3000
```

### Activity-log worker

```bash
cd backend
python -m app.util.consume_redis
```

---

## Configuration

Both halves read configuration from the environment; neither carries a usable
secret in source. See `backend/.env.example` and `frontend/.env.example`.

### Backend

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://postgres:postgres@localhost:5432/lodgezilla` | Postgres connection string. A plain `postgresql://` URL, as Neon or Cloud SQL give it, is read as psycopg 3 |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `5` / `10` | Connections each API process keeps, and how many more it may open |
| `JWT_SECRET_KEY` | `dev-only-insecure-secret` | Token signing key, **must** be overridden outside development |
| `JWT_ALGORITHM` | `HS256` | Token signing algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Token lifetime |
| `REDIS_HOST` / `REDIS_PORT` | `localhost` / `6379` | Activity queue |
| `REDIS_KEY` | `toWorkers` | Queue name |
| `CORS_ORIGINS` | `http://localhost,http://localhost:3000,http://lodgezilla.com` | Comma-separated allowed browser origins |
| `LOG_LEVEL` | `INFO` | `DEBUG` … `CRITICAL` |
| `LOG_FILE` | unset (stdout) | Log destination |
| `PORT` | `8000` | Port uvicorn binds |

### Frontend

| Variable | Default | Purpose |
| --- | --- | --- |
| `REACT_APP_API_BASE_URL` | `http://127.0.0.1:8000/api` | Backend base URL |

Create React App inlines this at build time, so rebuild after changing it.

---

## Seeding the database

The app is seeded from [Inside Airbnb](http://insideairbnb.com/get-the-data/)
city exports, already checked in under `backend/app/data/`:

```bash
cd backend
alembic upgrade head
python clean_and_ingest_data.py
```

This cleans the CSVs (strips HTML from descriptions, pulls the star rating out
of the listing name, demojizes review text), makes every reviewer an account
with a random `host`/`tourist` role, gives every listing a random host, and
loads users, listings and reviews. The Dallas files make 171,881 users, 5,604
listings and 199,896 reviews, in about 3.5 minutes on a laptop, most of it
HTML cleaning. Airbnb ids are up to 18 digits, so they are read as text and
kept exact, and the id sequences are moved past them so new sign-ups and
listings do not collide with seeded ids.

Two details worth knowing:

- Files are matched by prefix: `listings-{city}.csv` and `reviews-{city}.csv`.
  The Denver files are prefixed with `!`, so they are **skipped**; rename them to
  load Denver too.
- Reviewer accounts get randomly generated passwords that are printed nowhere.
  Create your own account through the UI's Sign Up form to log in. Their names
  carry the reviewer id (`Jamie (3451801)`) because names are unique: login
  looks an account up by name.

---

## Tests

The tests run against a real Postgres, because the rule that stops double
booking lives in the database and an in-memory stand-in would not have it.
Point `LODGEZILLA_TEST_DATABASE_URL` at an empty database whose name contains
`test` (the suite refuses any other name, since it drops the schema):

```bash
docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=lodgezilla_test postgres:17
cd backend
LODGEZILLA_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/lodgezilla_test pytest
```

57 tests. The schema is built by the real migrations at the start of each run,
so the tests also prove the migrations work, and every table is emptied before
every test. If the variable is not set the suite fails instead of skipping, so
a missing database can never look green. Redis is still faked (`fakeredis`).
CI runs the same suite against a Postgres service container.

### Double booking

A booking is a row with a `daterange`, `[check-in, check-out)`, so a stay that
ends on the 5th and one that starts on the 5th do not overlap. The table has
an exclusion constraint:

```sql
EXCLUDE USING gist (property_id WITH =, stay WITH &&)
```

Postgres refuses to store a booking that overlaps another booking of the same
listing, whichever code path writes it. `POST /bookings/reserve/{id}` does no
availability check of its own; it inserts, and an overlap comes back from the
database as SQLSTATE `23P01`, which the API answers with 409. A stay must be at
least one night (a `CHECK` on the range): an empty range overlaps nothing, so a
zero-night booking would block nobody and could be stored any number of times.

The first version of this hit deadlocks. When many overlapping inserts race,
each one waits inside the constraint check for another's uncommitted row, and
Postgres has to cancel one (`40P01`). A retry did not fix it: under 24
simultaneous callers all three attempts could deadlock again. So reserve now
locks the listing's row first (`SELECT ... FOR NO KEY UPDATE`). Reservations
for one listing take turns, other listings are not affected, and the exclusion
constraint is still what turns the loser into a 409.

`tests/test_booking_concurrency.py` releases 24 requests at the same moment,
each with its own HTTP client and database connection:

- One winner and 23 409s, in each of 15 rounds.
- Overlapping ranges racing each other never leave two overlapping bookings.
- 12 non-overlapping stays racing each other all succeed.
- A control runs the obvious alternative, check for an overlap and then
  insert, against a table without the constraint. It double booked in 450 of
  450 rounds (30 runs of 15). If it ever stops, the harness is not racing
  anything and the other results mean nothing, so the test fails.

With the row lock, the whole file passed 30 runs in a row on a laptop. Before
it, the overlapping-ranges test failed with a deadlock roughly one run in ten.

Load testing:

```bash
cd backend
locust -f tests/locust_scripts.py --host http://localhost:8000
```

---

## API reference

All routes are prefixed `/api`. Locked routes require an
`Authorization: Bearer <token>` header.

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/` | no | Health/landing string |
| `POST` | `/auth/token` | no | Log in (JSON body: `name`, `password`), returns a JWT |
| `POST` | `/auth/create` | no | Create a user (409 if the name is taken) |
| `GET` | `/listings/list?after=&limit=` | no | One page of properties (keyset pagination, see below) |
| `GET` | `/listings/list/{user_id}` | no | Properties owned by one host |
| `POST` | `/listings/add` | yes | Create a property |
| `PUT` | `/listings/update/{property_id}` | yes | Update a property |
| `DELETE` | `/listings/delete/{property_id}` | yes | Delete a property |
| `GET` | `/bookings/search?destination=&from_date=&to_date=` | no | Properties free over the range |
| `POST` | `/bookings/reserve/{property_id}` | yes | Reserve a property (409 if any night is taken) |

`/listings/list` returns `{"items": [...], "next_after": <id or null>}`, at
most `limit` items (default 50, at most 200) in `property_id` order. Pass
`next_after` back as `after` for the next page. Each page starts at a primary
key lookup, unlike `OFFSET`, which reads and discards every earlier row.

---

## Deployment

Images are built from `backend/Dockerfile` and `frontend/Dockerfile`:

```bash
docker build -t <registry>/backend_image:<tag> backend
docker build -t <registry>/frontend_image:<tag> frontend
```

Then, against a cluster with an nginx ingress controller and metrics-server:

```bash
# Create the secret the backend Deployment expects (see secrets.example.yaml)
kubectl create secret generic lodgezilla-secrets \
  --from-literal=database-url='postgresql+psycopg://USER:PASSWORD@HOST:5432/lodgezilla' \
  --from-literal=jwt-secret-key="$(openssl rand -hex 32)"

kubectl apply -f deployments/
```

| Manifest | Contents |
| --- | --- |
| `deploy_app.yaml` / `deploy_service.yaml` | Frontend Deployment + Service |
| `deploy_backend.yaml` / `deploy_service_backend.yaml` | Backend Deployment (an init container runs the migrations) + Service |
| `deploy_redis.yaml` | Redis Deployment + ClusterIP Service |
| `ingress.yml` / `ingress_backend.yml` | Routes `/` to the UI and `/api` to the API |
| `frontend-hpa.yaml` / `backend-hpa.yaml` | Autoscale 1 to 5 pods at 50% CPU |
| `secrets.example.yaml` | Template for the secret above, do not commit real values |

Update the `image:` fields in the two Deployments to your own registry, and
build the frontend image with `REACT_APP_API_BASE_URL` pointed at the API's
public address.

### The live demo

The demo above runs without Kubernetes, on free tiers:

- **Database:** a Neon Postgres project. `alembic upgrade head` and
  `clean_and_ingest_data.py` ran against it from a laptop, which took about
  2.5 minutes and left a 96 MB database.
- **API:** the same `backend/Dockerfile` image on Cloud Run, with 0 to 2
  instances. `DATABASE_URL` and `JWT_SECRET_KEY` come from Secret Manager,
  and `CORS_ORIGINS` is the Vercel address only. Redis is not deployed; the
  activity log is a side channel, so requests carry on without it.
- **Frontend:** `frontend/` on Vercel, built with `REACT_APP_API_BASE_URL`
  set to the Cloud Run URL. `frontend/vercel.json` sends every path to
  `index.html`, so reloading `/tourist` does not 404.

---

## Project layout

```
backend/
  app/
    config/         settings.py (env-driven)
    data/           Inside Airbnb CSV exports
    db.py           Postgres engine and per-request session, Redis activity queue
    main.py         FastAPI app, CORS, logging
    model/          tables.py (SQLAlchemy) and the Pydantic request models
    routes/         auth, listings, bookings, home
    util/           helpers and the queue-draining worker
  migrations/       Alembic migrations
  tests/            pytest integration tests + locust script
  clean_and_ingest_data.py
  run.py
frontend/
  src/
    components/     LogoutButton, SignUp
    pages/          Login, HostPage, TouristPage
    services/       config.js (API base URL), AuthContext, per-domain API clients
deployments/        Kubernetes manifests
```

---

## Known limitations

This began as a course project, and a few things are demo-grade:

- **The JWT lives in React state only**, so a page refresh logs you out. There is
  no refresh-token flow, and no server-side revocation before a token's own
  30-minute expiry.
- **Search is not paginated** and matches the destination with `ILIKE
  '%...%'`, which no ordinary index can serve. A `pg_trgm` index would. A
  Dallas search returns every free listing, about 6 MB of JSON, which gzip
  brings to 1.7 MB.
- **Reservations for one listing are serialized** by the row lock. That is
  fine for a lodging site, where one listing gets few bookings a minute, and
  it is the price of having no deadlocks.
- **Frontend test coverage is minimal.** `HostPage.test.js` is the only
  frontend test. It covers that one page's data flow, not the rest of the UI.
- **No rate limiting** on the login or signup routes.
- **No load-test results are recorded.** `tests/locust_scripts.py` is there to
  run, and the HPAs scale 1 to 5 pods at 50% CPU, but no throughput or uptime
  numbers have been measured.
- **Dependency pins are still 2023-era** (fastapi 0.104.1, pydantic 2.5.2).
  CI runs on Python 3.12 specifically because that's the newest interpreter
  they still have prebuilt wheels for, not because they've been reviewed for
  a newer major version.

## Security

- Passwords are hashed with Argon2id. An account that still has a plaintext
  password from the seed data is upgraded to a hash the next time it logs in.
- Login sends the name and password in a JSON body, not in the URL.
- `PUT` and `DELETE` on a listing return 403 unless the caller is the host who
  created it. Both cases have tests.
- Destination search escapes `%`, `_` and `\`, so a search string is matched
  as text, never as a pattern. All queries are parameterized.
- A new listing's host is taken from the token, not the request body, and an
  update cannot change a listing's host or id.
- The JWT secret, database URI and CORS origins come from the environment. The
  default secret is for local development only.

---

## Credits

Built by [Anirudh Maiya](https://github.com/AnirudhMaiya),
[Kushal Nagarajan](https://github.com/Kush2104), and
[Abhiram MV](https://github.com/ABHIRAM1234).
Listing data from [Inside Airbnb](http://insideairbnb.com/).

After the course ended, Abhiram added the password hashing, the ownership
checks, the test suite, CI, the nginx frontend image, the docker-compose setup,
the double-booking fix and the move from MongoDB to PostgreSQL.
