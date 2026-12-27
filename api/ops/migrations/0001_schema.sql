-- Runs as role "loader", which owns both schemas. Roles are created by docker/db/10-roles.sh.

---------------------------------------------------------------- ops: tenants, keys, sync state

CREATE TABLE ops.tenants (
    tenant_id text PRIMARY KEY,
    name      text NOT NULL
);
INSERT INTO ops.tenants VALUES ('BANK001', 'Bank 001'), ('BANK002', 'Bank 002'), ('BANK003', 'Bank 003');

CREATE TABLE ops.api_keys (
    key_hash   text PRIMARY KEY CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    tenant_id  text NOT NULL REFERENCES ops.tenants,
    label      text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    revoked_at timestamptz
);

-- The tenant is unknown before the key is resolved, so api_keys cannot be under RLS.
-- api_user has no grant on the table and can only turn one hash into one tenant.
CREATE FUNCTION ops.resolve_api_key(hash text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$ SELECT tenant_id FROM ops.api_keys WHERE key_hash = hash AND revoked_at IS NULL $$;
REVOKE ALL ON FUNCTION ops.resolve_api_key(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.resolve_api_key(text) TO api_user;

CREATE TABLE ops.sync_runs (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     text NOT NULL REFERENCES ops.tenants,
    loan_type     text NOT NULL CHECK (loan_type IN ('RETAIL', 'COMMERCIAL')),
    trigger       text NOT NULL CHECK (trigger IN ('manual', 'poll')),
    status        text NOT NULL DEFAULT 'queued' CHECK (status IN
        ('queued', 'fetching', 'validating', 'loading', 'succeeded', 'no_change', 'rejected', 'failed')),
    attempt       integer NOT NULL DEFAULT 0,
    bank_version  bigint,
    bank_checksum text,
    credit_rows   bigint,
    payment_rows  bigint,
    error_count   bigint NOT NULL DEFAULT 0,
    warning_count bigint NOT NULL DEFAULT 0,
    failure_code    text,
    failure_message text,
    queued_at     timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz
);
-- At most one active job per dataset; a second POST /api/sync returns the existing one.
CREATE UNIQUE INDEX sync_runs_one_active ON ops.sync_runs (tenant_id, loan_type)
    WHERE status IN ('queued', 'fetching', 'validating', 'loading');
CREATE INDEX sync_runs_history ON ops.sync_runs (tenant_id, loan_type, queued_at DESC);

-- Exact totals per code; details in sync_issues are capped per version.
CREATE TABLE ops.sync_issue_counts (
    sync_id   uuid NOT NULL REFERENCES ops.sync_runs ON DELETE CASCADE,
    tenant_id text NOT NULL,
    dataset   text NOT NULL CHECK (dataset IN ('credits', 'payments')),
    severity  text NOT NULL CHECK (severity IN ('ERROR', 'WARNING')),
    code      text NOT NULL,
    total     bigint NOT NULL,
    PRIMARY KEY (sync_id, dataset, code)
);

CREATE TABLE ops.sync_issues (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sync_id     uuid NOT NULL REFERENCES ops.sync_runs ON DELETE CASCADE,
    tenant_id   text NOT NULL,
    dataset     text NOT NULL CHECK (dataset IN ('credits', 'payments')),
    severity    text NOT NULL CHECK (severity IN ('ERROR', 'WARNING')),
    code        text NOT NULL,
    line        bigint,
    column_name text,
    raw_value   text,
    message     text NOT NULL
);
CREATE INDEX sync_issues_by_run ON ops.sync_issues (sync_id, id);

---------------------------------------------------------------- warehouse: current data only

-- Both loan types share one table; type-specific columns are nullable here and
-- their "required" rule is enforced by contracts/*.toml before loading.
CREATE TABLE warehouse.credits (
    tenant_id                      text NOT NULL,
    loan_type                      text NOT NULL,
    snapshot_version               bigint NOT NULL,
    loan_account_number            text NOT NULL,
    customer_type                  text NOT NULL,
    customer_id                    text NOT NULL,
    loan_status_code               text NOT NULL,
    days_past_due                  integer NOT NULL,
    final_maturity_date            date NOT NULL,
    total_installment_count        integer NOT NULL,
    outstanding_installment_count  integer NOT NULL,
    paid_installment_count         integer NOT NULL,
    first_payment_date             date NOT NULL,
    original_loan_amount           numeric NOT NULL,
    outstanding_principal_balance  numeric NOT NULL,
    nominal_interest_rate          numeric NOT NULL,
    total_interest_amount          numeric NOT NULL,
    kkdf_rate                      numeric NOT NULL,
    kkdf_amount                    numeric NOT NULL,
    bsmv_rate                      numeric NOT NULL,
    bsmv_amount                    numeric NOT NULL,
    grace_period_months            integer NOT NULL,
    installment_frequency          integer NOT NULL,
    loan_start_date                date NOT NULL,
    loan_closing_date              date,
    internal_rating                text,
    external_rating                text,
    -- COMMERCIAL only
    loan_product_type              text,
    loan_status_flag               text,
    customer_region_code           text,
    sector_code                    text,
    internal_credit_rating         text,
    default_probability            numeric,
    risk_class                     text,
    customer_segment               text,
    -- RETAIL only
    insurance_included             boolean,
    customer_district_code         text,
    customer_province_code         text,
    PRIMARY KEY (tenant_id, loan_type, loan_account_number)
) PARTITION BY LIST (tenant_id);

-- No foreign key to credits: it would block the partition swap. ORPHAN_PAYMENT covers it.
CREATE TABLE warehouse.payments (
    tenant_id                      text NOT NULL,
    loan_type                      text NOT NULL,
    snapshot_version               bigint NOT NULL,
    loan_account_number            text NOT NULL,
    installment_number             integer NOT NULL,
    actual_payment_date            date,
    scheduled_payment_date         date NOT NULL,
    installment_amount             numeric NOT NULL,
    principal_component            numeric NOT NULL,
    interest_component             numeric NOT NULL,
    kkdf_component                 numeric NOT NULL,
    bsmv_component                 numeric NOT NULL,
    installment_status             text NOT NULL,
    remaining_principal            numeric NOT NULL,
    remaining_interest             numeric NOT NULL,
    remaining_kkdf                 numeric NOT NULL,
    remaining_bsmv                 numeric NOT NULL,
    PRIMARY KEY (tenant_id, loan_type, loan_account_number, installment_number)
) PARTITION BY LIST (tenant_id);

-- credits -> credits_bank001 -> credits_bank001_retail; a sync replaces one leaf.
DO $$
DECLARE parent text; tenant text; kind text; branch text; leaf text;
BEGIN
    FOREACH parent IN ARRAY ARRAY['credits', 'payments'] LOOP
        FOR tenant IN SELECT tenant_id FROM ops.tenants ORDER BY 1 LOOP
            branch := parent || '_' || lower(tenant);
            EXECUTE format('CREATE TABLE warehouse.%I PARTITION OF warehouse.%I FOR VALUES IN (%L)
                            PARTITION BY LIST (loan_type)', branch, parent, tenant);
            EXECUTE format('ALTER TABLE warehouse.%I ENABLE ROW LEVEL SECURITY', branch);
            EXECUTE format('ALTER TABLE warehouse.%I FORCE ROW LEVEL SECURITY', branch);
            FOREACH kind IN ARRAY ARRAY['RETAIL', 'COMMERCIAL'] LOOP
                leaf := branch || '_' || lower(kind);
                EXECUTE format('CREATE TABLE warehouse.%I PARTITION OF warehouse.%I FOR VALUES IN (%L)',
                               leaf, branch, kind);
                EXECUTE format('ALTER TABLE warehouse.%I ENABLE ROW LEVEL SECURITY', leaf);
                EXECUTE format('ALTER TABLE warehouse.%I FORCE ROW LEVEL SECURITY', leaf);
            END LOOP;
        END LOOP;
    END LOOP;
END $$;

-- The active version. Written in the same transaction as the partition swap.
CREATE TABLE warehouse.snapshots (
    tenant_id     text NOT NULL,
    loan_type     text NOT NULL,
    version       bigint NOT NULL,
    checksum      text NOT NULL,
    sync_id       uuid NOT NULL,
    credit_rows   bigint NOT NULL,
    payment_rows  bigint NOT NULL,
    loaded_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, loan_type)
);

CREATE TABLE warehouse.profiles (
    tenant_id      text NOT NULL,
    loan_type      text NOT NULL,
    dataset        text NOT NULL CHECK (dataset IN ('credits', 'payments')),
    position       integer NOT NULL,
    column_name    text NOT NULL,
    role           text NOT NULL CHECK (role IN ('numeric', 'date', 'categorical', 'identifier')),
    row_count      bigint NOT NULL,
    null_count     bigint NOT NULL,
    distinct_count bigint,
    min_value      text,
    max_value      text,
    avg_value      numeric,
    stddev_value   numeric,
    top_value      text,
    top_count      bigint,
    PRIMARY KEY (tenant_id, loan_type, dataset, column_name)
);

---------------------------------------------------------------- isolation

-- FORCE makes the policy apply to loader (the owner) too. Without app.tenant_id nothing is visible.
DO $$
DECLARE target text;
BEGIN
    FOREACH target IN ARRAY ARRAY[
        'ops.sync_runs', 'ops.sync_issue_counts', 'ops.sync_issues',
        'warehouse.credits', 'warehouse.payments', 'warehouse.snapshots', 'warehouse.profiles'
    ] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', target);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', target);
        EXECUTE format('CREATE POLICY tenant_isolation ON %s
                        USING (tenant_id = current_setting(''app.tenant_id'', true))
                        WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', target);
    END LOOP;
END $$;

-- Parents only: api_user never gets a grant on a partition.
GRANT SELECT ON warehouse.credits, warehouse.payments, warehouse.snapshots, warehouse.profiles TO api_user;
GRANT SELECT ON ops.sync_runs, ops.sync_issue_counts, ops.sync_issues TO api_user;
GRANT INSERT (tenant_id, loan_type, trigger) ON ops.sync_runs TO api_user;
