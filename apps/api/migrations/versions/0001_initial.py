"""Initial schema with Row Level Security per tenant.

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TENANT_TABLES = ["users", "conversations", "messages", "agent_runs", "approvals", "audit_events"]

SCHEMA = """
CREATE TABLE tenants (
    id uuid PRIMARY KEY,
    slug varchar(64) NOT NULL UNIQUE,
    name varchar(200) NOT NULL,
    config jsonb NOT NULL,
    channel_key_hash varchar(64) NOT NULL,
    created_at timestamp NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    email varchar(320) NOT NULL UNIQUE,
    name varchar(200) NOT NULL,
    password_hash text NOT NULL,
    role varchar(20) NOT NULL CHECK (role IN ('admin', 'operator')),
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX ix_users_tenant_id ON users (tenant_id);

CREATE TABLE conversations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    channel varchar(20) NOT NULL,
    contact varchar(320) NOT NULL,
    contact_name varchar(200),
    erp_customer_id varchar(64),
    status varchar(20) NOT NULL DEFAULT 'open',
    created_at timestamp NOT NULL DEFAULT now(),
    updated_at timestamp NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, channel, contact)
);
CREATE INDEX ix_conversations_tenant_id ON conversations (tenant_id);

CREATE TABLE messages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    sender varchar(20) NOT NULL CHECK (sender IN ('customer', 'agent', 'staff')),
    body text NOT NULL,
    attachments jsonb NOT NULL DEFAULT '[]',
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX ix_messages_tenant_id ON messages (tenant_id);
CREATE INDEX ix_messages_conversation_id ON messages (conversation_id);

CREATE TABLE agent_runs (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id uuid NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    agent varchar(30) NOT NULL,
    intent varchar(30),
    outcome varchar(30) NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    input_tokens integer NOT NULL DEFAULT 0,
    output_tokens integer NOT NULL DEFAULT 0,
    cost_usd numeric(12, 6) NOT NULL DEFAULT 0,
    latency_ms integer NOT NULL DEFAULT 0,
    trace_id varchar(64),
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX ix_agent_runs_tenant_id ON agent_runs (tenant_id);
CREATE INDEX ix_agent_runs_conversation_id ON agent_runs (conversation_id);

CREATE TABLE approvals (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    kind varchar(30) NOT NULL,
    payload jsonb NOT NULL,
    reasons jsonb NOT NULL DEFAULT '[]',
    status varchar(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'failed')),
    decided_by uuid REFERENCES users(id),
    decided_at timestamp,
    result jsonb,
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX ix_approvals_tenant_id ON approvals (tenant_id);
CREATE INDEX ix_approvals_status ON approvals (status);

CREATE TABLE audit_events (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    actor varchar(100) NOT NULL,
    action varchar(60) NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    created_at timestamp NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_events_tenant_id ON audit_events (tenant_id);
"""

# The restricted role the app switches to for tenant work. NOLOGIN: nobody can
# connect as it directly; the owner role assumes it with SET LOCAL ROLE.
ROLE = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trastienda_app') THEN
        CREATE ROLE trastienda_app NOLOGIN;
    END IF;
END
$$;
GRANT trastienda_app TO CURRENT_USER;
GRANT USAGE ON SCHEMA public TO trastienda_app;
GRANT SELECT ON tenants TO trastienda_app;
"""

# Fails closed: if app.tenant_id is unset (NULL) or reset ('' on a reused pooled connection),
# NULLIF makes it NULL, the comparison is never true and no row is visible or writable.
POLICY = """
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON {table}
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO trastienda_app;
"""


def upgrade() -> None:
    op.execute(SCHEMA)
    op.execute(ROLE)
    for table in TENANT_TABLES:
        op.execute(POLICY.format(table=table))
    # The app role may read tenants, but only its own row.
    op.execute(
        """
        ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_self ON tenants
            USING (id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
        """
    )


def downgrade() -> None:
    for table in ["audit_events", "approvals", "agent_runs", "messages", "conversations", "users"]:
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP TABLE IF EXISTS tenants CASCADE")
