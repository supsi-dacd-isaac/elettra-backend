-- Shared sliding windows for anonymous authentication requests and failures.
-- Identities are HMACs, not plaintext IPs, email addresses, passwords or tokens.
CREATE TABLE IF NOT EXISTS public.auth_attempt_counters (
    key_hash varchar(64) PRIMARY KEY,
    events timestamptz[] NOT NULL DEFAULT '{}'::timestamptz[],
    expires_at timestamptz NOT NULL,
    CONSTRAINT auth_attempt_counters_key_hash_check CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT auth_attempt_counters_events_check CHECK (cardinality(events) <= 1000)
);
CREATE INDEX IF NOT EXISTS auth_attempt_counters_expires_at_idx
    ON public.auth_attempt_counters (expires_at);
