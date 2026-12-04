-- 021: a second sign-in factor (TOTP) with recovery codes, for business users and for platform staff.
--
-- * user_mfa / user_recovery_codes        a business user's factor. Tenant-owned: row-level security by business.
-- * platform_user_mfa / platform_recovery_codes   a staff member's factor. Platform-only.
-- * sessions.mfa_verified_at / platform_sessions.mfa_verified_at   whether THIS session showed a second factor.
--
-- The secret is stored sealed (Fernet, with CREDENTIAL_ENCRYPTION_KEY) together with the identity it belongs to; the
-- recovery codes only as salted hashes. Nothing here is ever returned by an API after it is first shown.
--
-- Whether a person MUST have a factor is not stored: it follows from who they are (an owner, or anyone who holds the
-- release permission, and every staff member), so promoting someone cannot leave them without the requirement.
-- The application enforces it on every request (see govbid.auth.service.principal_for_token).

-- ---------------------------------------------------------------------------
-- 1. a business user's factor
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_mfa (
    user_id            uuid PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
    tenant_id          uuid NOT NULL DEFAULT app_tenant() REFERENCES tenants (id),
    -- the active secret and when the person proved they hold it (both set, or neither)
    secret_enc         text,
    confirmed_at       timestamptz,
    -- a secret being set up (first time, or replacing the active one) until a code from it is shown
    pending_secret_enc text,
    -- the time step of the last code accepted: a code is single use
    last_used_step     bigint NOT NULL DEFAULT 0,
    created_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT user_mfa_confirmed_has_secret CHECK ((confirmed_at IS NULL) = (secret_enc IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_user_mfa_tenant ON user_mfa (tenant_id);

CREATE TABLE IF NOT EXISTS user_recovery_codes (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    tenant_id  uuid NOT NULL DEFAULT app_tenant() REFERENCES tenants (id),
    salt       text NOT NULL,
    code_hash  text NOT NULL,
    used_at    timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_user_recovery_codes_user ON user_recovery_codes (user_id);
CREATE INDEX IF NOT EXISTS idx_user_recovery_codes_tenant ON user_recovery_codes (tenant_id);

DROP TRIGGER IF EXISTS trg_user_mfa_refs_visible ON user_mfa;
CREATE TRIGGER trg_user_mfa_refs_visible BEFORE INSERT OR UPDATE ON user_mfa FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('user_id:users');
DROP TRIGGER IF EXISTS trg_user_recovery_codes_refs_visible ON user_recovery_codes;
CREATE TRIGGER trg_user_recovery_codes_refs_visible BEFORE INSERT OR UPDATE ON user_recovery_codes FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('user_id:users');

ALTER TABLE user_mfa ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON user_mfa USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE user_recovery_codes ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON user_recovery_codes USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());

-- ---------------------------------------------------------------------------
-- 2. a staff member's factor (platform-only, like the rest of the staff tables)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS platform_user_mfa (
    staff_id           uuid PRIMARY KEY REFERENCES platform_users (id) ON DELETE CASCADE,
    secret_enc         text,
    confirmed_at       timestamptz,
    pending_secret_enc text,
    last_used_step     bigint NOT NULL DEFAULT 0,
    created_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT platform_user_mfa_confirmed_has_secret CHECK ((confirmed_at IS NULL) = (secret_enc IS NULL))
);

CREATE TABLE IF NOT EXISTS platform_recovery_codes (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    staff_id   uuid NOT NULL REFERENCES platform_users (id) ON DELETE CASCADE,
    salt       text NOT NULL,
    code_hash  text NOT NULL,
    used_at    timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_platform_recovery_codes_staff ON platform_recovery_codes (staff_id);

ALTER TABLE platform_user_mfa ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_only ON platform_user_mfa USING (app_is_platform()) WITH CHECK (app_is_platform());
ALTER TABLE platform_recovery_codes ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_only ON platform_recovery_codes USING (app_is_platform()) WITH CHECK (app_is_platform());

GRANT SELECT, INSERT, UPDATE, DELETE ON user_mfa, user_recovery_codes, platform_user_mfa, platform_recovery_codes TO govbid_app;

-- ---------------------------------------------------------------------------
-- 3. sessions record whether a second factor was shown to make them
-- ---------------------------------------------------------------------------
-- NULL = the password alone made this session. A session of someone who is required to have a factor is refused
-- while this is NULL (an existing session of a person who is promoted to owner, or given the release permission,
-- stops working at the next request and they must sign in again, with a factor).
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS mfa_verified_at timestamptz;
ALTER TABLE platform_sessions ADD COLUMN IF NOT EXISTS mfa_verified_at timestamptz;

-- The one place a session is found before any business is known now also says what the application must check
-- before it lets the session do anything: whether the person holds the release permission and whether this
-- session showed a second factor. (A function's columns cannot be changed in place, so it is replaced.)
DROP FUNCTION IF EXISTS auth_find_session(text);
CREATE FUNCTION auth_find_session(p_token_hash text)
RETURNS TABLE (session_id uuid, user_id uuid, tenant_id uuid, email text, role text,
               tenant_status text, csrf_hash text, can_release boolean, mfa_verified_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT s.id, u.id, u.tenant_id, u.email, u.role, t.status, s.csrf_hash, u.can_release, s.mfa_verified_at
      FROM sessions s JOIN users u ON u.id = s.user_id JOIN tenants t ON t.id = u.tenant_id
     WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL AND s.expires_at > now()
       AND u.is_active
$$;
