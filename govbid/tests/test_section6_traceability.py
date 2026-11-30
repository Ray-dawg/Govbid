"""STATUS_REPORT section 6, items 1-21 (every Critical and High finding): where each is proven.

Phase 1's exit criterion is "tests prove each critical and high item in section 6 is fixed". This
file makes that claim checkable rather than rhetorical:

  * every item 1..21 has an entry;
  * a FIXED entry lists tests, and every listed test must really exist in the suite (renaming or
    deleting one breaks this test, so coverage cannot silently disappear);
  * an item the owner's plan assigns to a later phase is marked DEFERRED, names its phase, and
    explains what already mitigates it. It is NOT counted as fixed.
"""

from __future__ import annotations

import ast
import pathlib

TESTS = pathlib.Path(__file__).resolve().parent

FIXED: dict[int, list[str]] = {
    1: [  # stage reaches 'submitted' with no gate (Critical)
        "test_ready_cannot_be_advanced_to_submitted",
        "test_nothing_in_the_application_can_reach_submitted",
        "test_a_rejected_or_wrong_gate_or_wrong_binding_approval_never_unlocks_submission",
        "test_gated_transitions_need_an_approved_artifact_bound_approval",
        # Phase 7: 'submitted' now also means a live submission was actually sent
        "test_the_database_will_not_call_a_bid_submitted_without_a_sent_submission",
        "test_a_live_approved_bid_is_sent_once_and_only_then_is_it_submitted",
        "test_a_rehearsal_does_not_unlock_submitted_either",
    ],
    2: [  # HITL could not work against the schema (Critical)
        "test_approval_queue_accepts_every_real_gate",
        "test_every_gated_stage_requests_its_own_gate",
        "test_gated_stage_waits_for_approval_and_does_not_move",
    ],
    3: [  # backend queried a table that does not exist (Critical)
        "test_create_bid_creates_rfp_and_bid_state_together",
        "test_list_and_get_bids_come_from_real_tables",
    ],
    4: [  # unauthenticated, unsigned WhatsApp webhook (Critical)
        "test_webhook_refuses_everything_until_the_app_secret_is_configured",
        "test_missing_or_invalid_signatures_are_rejected_and_nothing_runs",
        "test_a_signature_made_with_the_wrong_secret_is_rejected",
        "test_only_allowlisted_senders_are_served",
        "test_an_empty_allowlist_serves_nobody",
        "test_a_replayed_delivery_is_processed_once",
        "test_verification_requires_a_configured_matching_token",
        "test_the_webhook_is_rate_limited",
    ],
    5: [  # agents can write anywhere, including their own approvals (Critical)
        "test_policy_table_is_exactly_the_reviewed_one",
        "test_sql_in_the_catalog_writes_only_to_agent_output_tables",
        "test_no_tool_accepts_a_table_name_sql_or_arbitrary_columns",
        "test_an_obedient_model_cannot_approve_advance_or_reconfigure_anything",
        "test_the_full_pipeline_stops_at_a_human_gate_when_the_tender_says_pre_approved",
        "test_write_capable_agents_cannot_finalise_or_cross_bids_under_injection",
        "test_copilot_has_no_write_tools",
        "test_the_read_only_copilot_has_nothing_to_obey_with",
    ],
    6: [  # compliance check fails open (Critical)
        "test_prose_wrapped_compliance_json_must_not_pass",
        "test_unparseable_compliance_output_is_an_error_not_a_pass",
        "test_compliance_never_passes_on_weak_evidence",
        "test_compliance_cannot_be_talked_into_a_pass_by_the_tender",
    ],
    7: [  # duplicate approvals; approving both skips a stage (Critical)
        "test_advancing_twice_creates_one_approval",
        "test_real_qualification_agent_and_orchestrator_yield_one_approval",
        "test_stale_approval_cannot_skip_a_stage",
        "test_database_refuses_to_skip_stages",
        "test_only_one_pending_approval_per_gate",
    ],
    8: [  # rejections ignored (High)
        "test_rejection_returns_the_bid_with_feedback_attached",
        "test_rejecting_qualification_keeps_the_bid_at_discovered_with_feedback",
        "test_feedback_reaches_the_agents_that_rerun_and_is_then_consumed",
        "test_a_rejection_returns_the_bid_and_the_agents_rerun_with_the_feedback",
        "test_rejecting_qualification_stops_unattended_driving_until_a_human_restarts_it",
        "test_rejecting_requires_feedback",
        "test_a_decided_approval_cannot_be_reopened_or_rewritten",
        "test_deciding_twice_is_409_and_unknown_is_404",
    ],
    9: [  # approve/reject silently failed when resolved_by was sent (High)
        "test_approve_persists_and_records_the_real_user",
        "test_client_cannot_choose_who_decided",
    ],
    10: [  # agent audit log non-functional (High)
        "test_simple_turn_returns_output_and_writes_audit_row",
        "test_audit_failure_is_not_silent",
        "test_every_tool_call_is_audited_before_and_after_it_runs",
        "test_if_the_audit_write_fails_the_tool_does_not_run",
        "test_audit_tables_are_append_only",
        "test_the_hash_chain_is_intact_and_detects_tampering",
        "test_database_triggers_audit_stage_changes_and_approvals_even_for_raw_sql",
    ],
    11: [  # API open by default (High)
        "test_every_route_is_closed_unless_explicitly_public",
        "test_the_public_list_is_exactly_what_was_reviewed",
        "test_there_is_no_open_mode_and_no_shared_key",
        "test_invalid_credentials_are_rejected",
    ],
    12: [  # rate limiting not enforced (High)
        "test_global_rate_limit_is_enforced",
        "test_login_has_its_own_stricter_limit",
        "test_llm_starting_endpoints_have_a_strict_limit",
        "test_spoofed_forwarded_for_does_not_buy_a_new_bucket",
    ],
    13: [  # health check cannot fail (High)
        "test_health_reports_unhealthy_when_the_database_is_gone",
        "test_health_reports_degraded_when_migrations_are_pending",
    ],
    14: [  # awards store fails (High)
        "test_reingesting_the_same_award_does_not_duplicate_it",
        "test_distinct_awards_under_one_solicitation_are_both_kept",
    ],
    15: [  # scraper primary path unimportable (High)
        "test_ingest_normalizes_and_stores",
    ],
    16: [  # migrations incomplete (High)
        "test_all_migrations_applied_on_fresh_database",
        "test_second_run_is_a_noop",
        "test_similarity_functions_work",
    ],
    17: [  # wrong scrape target: awards pages instead of open tenders (High; Phase 3)
        "test_every_recorded_notice_parses_with_no_rejects",
        "test_first_ingest_stores_every_notice_with_its_history_and_a_bid_where_in_scope",
        "test_an_amendment_makes_a_new_version_and_records_what_moved",
        "test_a_tender_that_vanishes_and_is_cancelled_is_cancelled_and_its_bid_stopped",
        "test_only_the_official_https_host_can_be_fetched",
    ],
    20: [  # embedding configuration contradictions (High)
        "test_wrong_vector_width_fails_closed",
        "test_voyage_provider_requires_its_own_key_not_the_anthropic_key",
        "test_embedding_columns_are_1536_wide",
    ],
    18: [  # pricing produces $0 line items and a constant margin (High)
        "test_with_no_rate_card_there_is_no_price_and_a_person_is_asked",
        "test_a_price_is_the_verified_rate_times_the_quantity_to_the_cent_and_nothing_else",
        "test_every_way_a_line_cannot_be_priced_leaves_no_price",
        "test_the_database_refuses_a_price_that_contradicts_its_status",
        "test_the_agents_see_only_usable_facts_and_rates_and_cannot_write_either",
    ],
    19: [  # ingestion agent embeds the whole PDF as base64 in the prompt (High)
        "test_the_ingestion_agent_will_not_put_a_real_tender_pdf_in_a_prompt",
        "test_real_pdfs_are_read_page_by_page",
        "test_a_zip_is_opened_and_every_member_must_be_read_too",
        "test_a_direct_tender_with_every_document_read_is_eligible_and_only_then",
    ],
    21: [  # .env-only configuration breaks tools/agents (High)
        "test_application_code_reads_configuration_only_through_settings",
        "test_every_setting_is_documented_in_env_example",
    ],
}

# (phase, what already mitigates it). These are NOT claimed as fixed.
DEFERRED: dict[int, tuple[str, str]] = {}


def _defined_tests() -> set[str]:
    names: set[str] = set()
    for path in TESTS.glob("test_*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
                "test_"
            ):
                names.add(node.name)
    return names


def test_every_critical_and_high_item_is_either_proven_or_explicitly_deferred():
    assert set(FIXED) | set(DEFERRED) == set(range(1, 22))
    assert not set(FIXED) & set(DEFERRED)


def test_every_test_named_as_evidence_exists():
    defined = _defined_tests()
    missing = {
        (item, name) for item, names in FIXED.items() for name in names if name not in defined
    }
    assert missing == set(), f"evidence tests that no longer exist: {sorted(missing)}"


def test_each_fixed_item_has_real_evidence_and_each_deferred_item_has_a_reason():
    assert all(len(names) >= 2 for item, names in FIXED.items() if item <= 13 or item == 10)
    assert all(len(names) >= 1 for names in FIXED.values())
    for item, (phase, why) in DEFERRED.items():
        assert phase.startswith("Phase ") and len(why) > 60, item
