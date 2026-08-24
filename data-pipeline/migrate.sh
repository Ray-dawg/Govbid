#!/usr/bin/env bash
# =============================================================================
# GovBid AI — Migration Runner (B21)
#
# Runs SQL migrations in order against a Supabase/Postgres database.
#
# Usage:
#   ./migrate.sh --up                       # Apply all pending migrations
#   ./migrate.sh --down                     # Rollback the last applied migration
#   ./migrate.sh --status                   # Show applied / pending migrations
#   ./migrate.sh --up   --db <conn_string>  # Override connection string
#
# Connection string is read from:
#   1. --db argument
#   2. SUPABASE_URL environment variable (direct Postgres URI)
# =============================================================================

set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIGRATION_DIR="${SCRIPT_DIR}/../govbid/supabase/migrations"
SEED_DIR="${SCRIPT_DIR}/../govbid/supabase/seed"

# Ordered migration files (basenames without path)
MIGRATIONS=(
    "001_core_schema.sql"
    "002_award_schema.sql"
    "003_system_schema.sql"
    "004_pgvector_setup.sql"
    "005_rls_policies.sql"
    "006_materialized_views.sql"
)

# Seed files to apply after migrations
SEEDS=(
    "company.sql"
    "templates.sql"
    "past_performance.sql"
)

# Tracking table
MIGRATION_TABLE="_migrations"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

log_info()  { echo -e "${CYAN}[INFO]${NC}  $*"; }
log_ok()    { echo -e "${GREEN}[OK]${NC}    $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $*"; }

usage() {
    cat <<'USAGE'
Usage: migrate.sh [--up|--down|--status] [--db <connection_string>]

Options:
  --up       Apply all pending migrations and seed files
  --down     Rollback the last applied migration
  --status   Show which migrations have been applied
  --db URL   Postgres connection string (overrides SUPABASE_URL env var)
  --help     Show this help message
USAGE
    exit 0
}

# ---------------------------------------------------------------------------
# Parse arguments
# ---------------------------------------------------------------------------

ACTION=""
DB_URL="${SUPABASE_URL:-}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --up)     ACTION="up";     shift ;;
        --down)   ACTION="down";   shift ;;
        --status) ACTION="status"; shift ;;
        --db)     DB_URL="$2";     shift 2 ;;
        --help)   usage ;;
        *)        log_error "Unknown argument: $1"; usage ;;
    esac
done

if [[ -z "$ACTION" ]]; then
    log_error "No action specified. Use --up, --down, or --status."
    usage
fi

if [[ -z "$DB_URL" ]]; then
    log_error "No database connection string. Set SUPABASE_URL or use --db <url>."
    exit 1
fi

# ---------------------------------------------------------------------------
# Ensure tracking table exists
# ---------------------------------------------------------------------------

ensure_tracking_table() {
    psql "$DB_URL" -q -c "
        CREATE TABLE IF NOT EXISTS ${MIGRATION_TABLE} (
            name       TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
    " 2>/dev/null || {
        log_error "Failed to create/verify ${MIGRATION_TABLE} table."
        exit 1
    }
}

# ---------------------------------------------------------------------------
# Check if a migration has been applied
# ---------------------------------------------------------------------------

is_applied() {
    local name="$1"
    local count
    count=$(psql "$DB_URL" -tAq -c "
        SELECT count(*) FROM ${MIGRATION_TABLE} WHERE name = '${name}';
    " 2>/dev/null)
    [[ "$count" -gt 0 ]]
}

# ---------------------------------------------------------------------------
# Apply a single SQL file
# ---------------------------------------------------------------------------

apply_sql() {
    local filepath="$1"
    local label="$2"

    if [[ ! -f "$filepath" ]]; then
        log_warn "File not found: ${filepath} — skipping ${label}"
        return 0
    fi

    log_info "Applying ${label}: $(basename "$filepath")"
    if psql "$DB_URL" -v ON_ERROR_STOP=1 -q -f "$filepath" 2>&1; then
        log_ok "Applied ${label}: $(basename "$filepath")"
        return 0
    else
        log_error "Failed applying ${label}: $(basename "$filepath")"
        return 1
    fi
}

# ---------------------------------------------------------------------------
# ACTION: --up
# ---------------------------------------------------------------------------

do_up() {
    ensure_tracking_table
    local applied=0
    local skipped=0

    log_info "Running pending migrations..."
    for migration in "${MIGRATIONS[@]}"; do
        if is_applied "$migration"; then
            log_info "  [skip] ${migration} (already applied)"
            ((skipped++))
            continue
        fi

        local filepath="${MIGRATION_DIR}/${migration}"
        if ! apply_sql "$filepath" "migration"; then
            log_error "Migration failed at ${migration}. Stopping."
            exit 1
        fi

        # Record in tracking table
        psql "$DB_URL" -q -c "
            INSERT INTO ${MIGRATION_TABLE} (name) VALUES ('${migration}')
            ON CONFLICT (name) DO NOTHING;
        "
        ((applied++))
    done

    log_info "Migrations complete: ${applied} applied, ${skipped} skipped."

    # Apply seed files
    log_info "Running seed files..."
    local seeded=0
    for seed in "${SEEDS[@]}"; do
        local filepath="${SEED_DIR}/${seed}"
        if [[ -f "$filepath" ]]; then
            if apply_sql "$filepath" "seed"; then
                ((seeded++))
            else
                log_warn "Seed file ${seed} failed — continuing."
            fi
        else
            log_warn "Seed file not found: ${seed} — skipping."
        fi
    done
    log_info "Seeding complete: ${seeded} seed files applied."

    echo ""
    log_ok "All done. ${applied} migrations applied, ${seeded} seeds run."
}

# ---------------------------------------------------------------------------
# ACTION: --down
# ---------------------------------------------------------------------------

do_down() {
    ensure_tracking_table

    # Find the last applied migration
    local last_migration
    last_migration=$(psql "$DB_URL" -tAq -c "
        SELECT name FROM ${MIGRATION_TABLE}
        ORDER BY applied_at DESC
        LIMIT 1;
    " 2>/dev/null)

    if [[ -z "$last_migration" ]]; then
        log_warn "No migrations to rollback."
        exit 0
    fi

    log_info "Rolling back: ${last_migration}"

    # Look for rollback SQL in a corresponding .down.sql file or embedded comment
    local down_file="${MIGRATION_DIR}/${last_migration%.sql}.down.sql"
    if [[ -f "$down_file" ]]; then
        if ! apply_sql "$down_file" "rollback"; then
            log_error "Rollback failed for ${last_migration}."
            exit 1
        fi
    else
        # Try to extract rollback SQL from the migration file itself
        # Convention: lines after "-- ROLLBACK:" comment
        local migration_file="${MIGRATION_DIR}/${last_migration}"
        if [[ -f "$migration_file" ]]; then
            local rollback_sql
            rollback_sql=$(sed -n '/^-- ROLLBACK START/,/^-- ROLLBACK END/p' "$migration_file" | grep -v '^-- ROLLBACK')
            if [[ -n "$rollback_sql" ]]; then
                log_info "Executing embedded rollback SQL..."
                if echo "$rollback_sql" | psql "$DB_URL" -v ON_ERROR_STOP=1 -q 2>&1; then
                    log_ok "Rollback SQL executed."
                else
                    log_error "Embedded rollback failed for ${last_migration}."
                    exit 1
                fi
            else
                log_warn "No rollback SQL found for ${last_migration}. Only removing tracking entry."
            fi
        fi
    fi

    # Remove from tracking table
    psql "$DB_URL" -q -c "
        DELETE FROM ${MIGRATION_TABLE} WHERE name = '${last_migration}';
    "

    log_ok "Rolled back: ${last_migration}"
}

# ---------------------------------------------------------------------------
# ACTION: --status
# ---------------------------------------------------------------------------

do_status() {
    ensure_tracking_table

    echo ""
    echo "Migration Status"
    echo "================"
    echo ""

    for migration in "${MIGRATIONS[@]}"; do
        local applied_at
        applied_at=$(psql "$DB_URL" -tAq -c "
            SELECT applied_at FROM ${MIGRATION_TABLE} WHERE name = '${migration}';
        " 2>/dev/null)

        if [[ -n "$applied_at" ]]; then
            echo -e "  ${GREEN}[applied]${NC}  ${migration}  (${applied_at})"
        else
            echo -e "  ${YELLOW}[pending]${NC}  ${migration}"
        fi
    done

    echo ""
}

# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

case "$ACTION" in
    up)     do_up     ;;
    down)   do_down   ;;
    status) do_status ;;
esac
