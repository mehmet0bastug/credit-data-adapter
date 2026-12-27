-- Answers of the LLM: cache and audit trail in one table, so a cached mapping always has its record.
-- Per tenant on purpose: a shared cache would show one bank's values to another.
CREATE TABLE ops.category_mappings (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id      text NOT NULL REFERENCES ops.tenants,
    field          text NOT NULL,
    folded_value   text NOT NULL,
    raw_value      text NOT NULL,
    code           text NOT NULL,  -- a code of the contract, or UNKNOWN when the model could not decide
    model          text NOT NULL,
    prompt_version integer NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, field, folded_value, model, prompt_version)
);
ALTER TABLE ops.category_mappings ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON ops.category_mappings
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
GRANT SELECT ON ops.category_mappings TO api_user;
