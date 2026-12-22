-- Idempotent. __DIM__ is replaced with EMBED_DIM at migration time.
create extension if not exists vector;

create table if not exists boards (
    vendor        text not null,
    slug          text not null,
    company       text not null default '',
    pinned        boolean not null default false,   -- crawled on every run, before the rotating directory
    last_checked  timestamptz,
    fails         integer not null default 0,
    last_jobs     integer,
    primary key (vendor, slug)
);
create index if not exists boards_rotation on boards (last_checked nulls first) where not pinned;

create table if not exists jobs (
    id                  bigserial primary key,
    url_hash            text not null unique,
    url                 text not null,
    source              text not null default '',
    source_id           text not null default '',
    ats_type            text not null default '',
    company_slug        text not null default '',
    title               text not null,
    company             text not null default '',
    location            text not null default '',
    salary              text not null default '',
    tags                text not null default '',
    description         text not null default '',
    fingerprint         text not null default '',
    posted_at           timestamptz,
    first_seen          timestamptz not null default now(),
    last_seen           timestamptz not null default now(),
    status              text not null default 'active',   -- active | closed | stale
    eligible            boolean not null default false,
    eligibility_reason  text not null default '',
    embed_hash          text not null default '',
    embedding           vector(__DIM__),
    embedded_at         timestamptz
);
create index if not exists jobs_live on jobs (status, eligible);
create index if not exists jobs_board on jobs (ats_type, company_slug) where status = 'active';
create index if not exists jobs_pending_embed on jobs (id) where embedding is null and eligible and status = 'active';
create index if not exists jobs_embedding_hnsw on jobs using hnsw (embedding vector_cosine_ops);

create table if not exists profile (
    id          integer primary key default 1 check (id = 1),
    country     text not null default '',
    cv_text     text not null default '',
    updated_at  timestamptz not null default now()
);

create table if not exists profile_chunks (
    id         serial primary key,
    label      text not null default '',
    text       text not null,
    embedding  vector(__DIM__) not null
);

-- Jobs already put in a digest, keyed so the same role from two sources is only mentioned once.
create table if not exists job_notifications (
    key      text primary key,
    job_id   bigint,
    sent_at  timestamptz not null default now()
);

create table if not exists crawl_runs (
    id           bigserial primary key,
    started_at   timestamptz not null default now(),
    finished_at  timestamptz,
    stats        jsonb not null default '{}'::jsonb,
    error        text
);
