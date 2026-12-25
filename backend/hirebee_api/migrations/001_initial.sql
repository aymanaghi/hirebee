CREATE TABLE IF NOT EXISTS accounts (
    id uuid PRIMARY KEY,
    token_hash text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS profiles (
    account_id uuid PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    facts jsonb NOT NULL CHECK (jsonb_typeof(facts) = 'array'),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS jobs (
    id text PRIMARY KEY,
    title text NOT NULL,
    company text NOT NULL,
    field text NOT NULL,
    source text NOT NULL,
    published_at bigint NOT NULL,
    expires_at bigint NOT NULL,
    payload jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_expiry_idx ON jobs(expires_at);
CREATE INDEX IF NOT EXISTS jobs_recent_idx ON jobs(published_at DESC, id);
CREATE INDEX IF NOT EXISTS jobs_field_idx ON jobs(field);
CREATE INDEX IF NOT EXISTS jobs_source_idx ON jobs(source);

CREATE TABLE IF NOT EXISTS feed_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    updated bigint NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_usage (
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    day date NOT NULL,
    attempts integer NOT NULL CHECK (attempts > 0),
    PRIMARY KEY (account_id, day)
);
CREATE TABLE IF NOT EXISTS ai_global_usage (
    day date PRIMARY KEY,
    attempts integer NOT NULL CHECK (attempts > 0)
);
