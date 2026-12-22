# Job crawler (lite)

A small, self-contained version of the crawler for Vercel and Postgres with pgvector. It crawls company
job boards, keeps the roles you could actually take, embeds them with Voyage AI, and ranks them against your CV
with a single SQL query. There is no SQLite, no Ollama and no LLM judging.

```
Vercel Cron ─▶ /api/cron/crawl ─▶ crawl a slice of boards ─▶ upsert into Postgres
                                  └▶ embed new eligible jobs (Voyage) ─▶ jobs.embedding (pgvector)
PUT /api/profile (your CV) ─▶ CV passages embedded ─▶ profile_chunks
GET /api/jobs ─▶ rank eligible, fresh jobs by cosine similarity to your CV
```

## What it keeps from the main app

- The Greenhouse, Lever, Ashby, Workable and SmartRecruiters adapters, and the rotating board directory
  (about 9,900 company boards).
- The location and eligibility rules, including the hard US-person, clearance, "based in" and title rules.
  Eligibility is stored per job and re-judged whenever you change your country, so no re-crawl is needed.
- Keyword relevance (`jobcrawl/keywords.json`, copied from your current config), de-duplication, and expiry:
  a job its own board stops listing is closed, and one nobody has seen for `STALE_DAYS` goes stale.

## What it leaves out

LLM requirement extraction and judging, CV generation, auto-apply, the web UI, multi-user accounts, the legacy
scrapers (Playwright), the RSS/JSON job feeds, and the job-board-aggregator (it returned almost nothing new and
carries no descriptions to embed). It is single-user.

## Setup

1. **Postgres with pgvector.** Neon (via the Vercel Marketplace), Supabase, or any Postgres where
   `create extension vector` works. Use the pooled connection string.
2. **Environment.** Copy `.env.example` to `.env` and fill in `DATABASE_URL`, `VOYAGE_API_KEY`, `ADMIN_TOKEN`
   (choose a long random string) and `CRON_SECRET`. `EMBED_DIM` fixes the vector size when the tables are
   created (1024 by default, which `voyage-3.5-lite` supports); changing it later means re-embedding.
3. **Create tables and load the board directory** (from this folder):
   ```bash
   pip install -r requirements.txt
   python scripts/manage.py migrate
   python scripts/manage.py seed                       # ~9,900 boards from data/ats_directory.csv
   python scripts/manage.py pin greenhouse stripe      # optional: boards crawled on every run
   ```
4. **Deploy.** In Vercel, import the repo and set **Root Directory** to `lite`, add the same environment
   variables, and deploy. `vercel.json` rewrites every path to `api/index.py` and registers the daily cron.
5. **Upload your CV and country** (re-run after changing your CV):
   ```bash
   curl -X PUT https://YOUR-APP.vercel.app/api/profile \
     -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
     -d "$(jq -Rs '{cv_text: ., country: "ET"}' cv.txt)"
   ```
6. **First crawl** (or wait for the cron): `curl -X POST .../api/crawl -H "Authorization: Bearer $ADMIN_TOKEN"`.
   Then open the site root for the ranked list, or `GET /api/jobs?limit=50&min_similarity=0.3`.

## Email digest

After each cron crawl, the app emails you the best matches it has not told you about yet: a plain-text and HTML
message headed "3 new jobs you can apply to (22 Dec)", listing each role with its company, location, match score,
posting date and link. It says nothing when there is nothing new, so no empty emails.

- **Setup:** set `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` and `MAIL_TO` (and `APP_URL` for the "see all
  matches" link). Port 465 uses implicit TLS and 587 uses STARTTLS; `SMTP_SECURITY` overrides that. For Gmail use an
  app password. Many hosts block outbound port 25, so use 587 or 465.
- **What counts as new:** a job is remembered only after the email is accepted by your SMTP server, so a failed send is
  retried at the next run. The same role listed by two sources is mentioned once.
- **Volume:** `DIGEST_MAX_JOBS` (default 15) caps one email and `DIGEST_MIN_SIMILARITY` sets a floor. Match scores are
  cosine similarities, not percentages; look at a few real ones with `GET /api/jobs` before choosing a floor.
- **First email:** the first digest after you upload a CV lists the top matches among everything already crawled. Use
  `POST /api/digest?dry_run=true` to preview it (nothing is sent or remembered).
- A mail problem never fails the crawl; the cron response reports it under `digest`.

## Endpoints

| Method | Path | Auth | |
|---|---|---|---|
| GET | `/api/health` | none | liveness |
| GET | `/api/cron/crawl` | `CRON_SECRET` or `ADMIN_TOKEN` | what Vercel Cron calls: crawl, then embed |
| POST | `/api/crawl` | `ADMIN_TOKEN` | same, on demand |
| POST | `/api/embed?limit=500` | `ADMIN_TOKEN` | embed jobs that have no vector yet |
| PUT | `/api/profile` | `ADMIN_TOKEN` | `{cv_text, country}`: embed the CV, re-judge eligibility |
| GET | `/api/jobs` | `ADMIN_TOKEN` | ranked matches (`limit`, `min_similarity`, `max_age_days`) |
| POST | `/api/digest?dry_run=false` | `ADMIN_TOKEN` | send the digest now, or preview it with `dry_run=true` |
| GET | `/api/stats` | `ADMIN_TOKEN` | catalog, embedding and board-rotation counts |

An unset `ADMIN_TOKEN` or `CRON_SECRET` never matches, so a forgotten variable denies access instead of opening it.

## How a crawl fits in a serverless function

A function cannot crawl 9,900 boards in one call, so each invocation crawls the pinned boards and then as many of
the least recently checked directory boards as fit in `CRAWL_BUDGET_SECONDS` (default 240, about 65% for
crawling and the rest for embedding), saving after every chunk of 48 boards. A board is fetched at most once per
run, and the next run continues with whatever is oldest. In a local test the crawler checked about 4.6 boards per
second. At that rate one run covers roughly 600 boards, so a daily cron rotates through the directory in about
two weeks; a more frequent cron (needs a plan that allows it) does it faster. Keep `CRAWL_BUDGET_SECONDS` below
`maxDuration` in `vercel.json`, and check your plan's limits for function duration and cron frequency.

## Ranking

Each job is scored against the CV passages it resembles most (the mean of its three best cosine similarities),
so one strong part of your CV can carry a match. Jobs are filtered to active, eligible and within
`MAX_POSTING_AGE_DAYS`, and the same role from two sources is shown once. At this scale an exact scan takes a few
milliseconds; the HNSW index on `jobs.embedding` is there for when the catalog grows.

## Cost and size

Only eligible jobs with a real description are embedded, once, and again only when their text changes. A catalog
of 10,000 jobs is roughly 90 MB with 1024-dimension vectors (measured: 160 jobs took 4.4 MB). Check Voyage's
current pricing and free allowance; embedding 10,000 jobs is on the order of 8 million tokens.

## Tests

The tests need a Postgres with pgvector and use a deterministic fake embedder (no Voyage calls):

```bash
docker run -d --name lite-pg -e POSTGRES_PASSWORD=test -e POSTGRES_DB=lite -p 127.0.0.1:54329:5432 pgvector/pgvector:pg16
pip install -r requirements-dev.txt
pytest tests          # uses postgresql://postgres:test@127.0.0.1:54329/lite unless DATABASE_URL is set
```

The Voyage client is tested against mocked responses only, and the SMTP code against a faked `smtplib` plus one real send to a local MailHog server (plain SMTP only; TLS and login against a real provider are untested). It has not been run against the live API, and nothing has
been deployed to Vercel.

## Keeping it in step with the main app

`jobcrawl/location.py`, `filters.py`, `posted_date.py` and the adapters are copies of `src/crawler/*` with imports
rewritten (plus `location_allowed` in `filters.py`, which stores postings and judges eligibility later). Fixes made in
`src/crawler` need porting here by hand until the shared code is extracted into its own package.
