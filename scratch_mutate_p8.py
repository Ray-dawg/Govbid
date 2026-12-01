"""Phase 8 mutation checks (not committed): break one protection at a time; the aimed-at tests must FAIL.

Usage: python scratch_mutate_p8.py [first_index] [last_index]
Every file is restored from a byte-for-byte backup after each mutation, and again at the end.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = ROOT / ".venv" / "Scripts" / "python.exe"
G = ROOT / "govbid"

T = "govbid/tests/test_tracking_"

# (name, file, old, new, test file, -k expression)
MUTATIONS = [
    (
        "dry-run ignored",
        "tracking/deliver.py",
        "        if c.dry_run:\n            await conn.execute(\n                \"UPDATE notification_deliveries SET status = 'would_send'",
        "        if False:\n            await conn.execute(\n                \"UPDATE notification_deliveries SET status = 'would_send'",
        "delivery.py",
        "dry_run",
    ),
    (
        "kill switch ignored in the loop",
        "tracking/deliver.py",
        "        if c.kill_switch:\n            report.held = True\n            break",
        "        if False:\n            report.held = True\n            break",
        "delivery.py",
        "kill_switch",
    ),
    (
        "kill switch ignored inside the claim",
        "tracking/deliver.py",
        "        if c.kill_switch:  # it came on since the loop looked: leave the row exactly as it is\n            return None\n",
        "",
        "review.py",
        "claim_itself_rereads",
    ),
    (
        "no last-moment check",
        "tracking/deliver.py",
        "    if c.kill_switch or c.dry_run:\n        await _finish(",
        "    if False:\n        await _finish(",
        "delivery.py",
        "last_moment",
    ),
    (
        "unknown outcome retried like a refusal",
        "tracking/deliver.py",
        "    except Exception as exc:  # noqa: BLE001 - Uncertain, or anything we cannot account for",
        "    except Uncertain as exc:\n        await _finish(db, did, 'pending', error=str(exc)[:500], not_before=now)\n        return 'retry_later'\n    except Exception as exc:  # noqa: BLE001 - Uncertain, or anything we cannot account for",
        "delivery.py",
        "unknown_outcome or dropping_the_connection or no_message_id",
    ),
    (
        "daily cap never applies",
        "tracking/deliver.py",
        '    return int((await cur.fetchone())["n"]) >= limit',
        "    return False",
        "delivery.py",
        "daily_cap",
    ),
    (
        "urgent alerts lose their separate treatment (ceiling = ordinary cap)",
        "tracking/deliver.py",
        '        urgent = row["severity"] == "urgent"\n',
        "        urgent = False\n",
        "delivery.py",
        "daily_cap",
    ),
    (
        "audit failure swallowed (message still sent)",
        "tracking/deliver.py",
        '        attempts = row["attempts"] + 1\n',
        '        attempts = row["attempts"] + 1\n'
        '        audit = __import__("types").SimpleNamespace('
        'record=lambda *a, **k: __import__("asyncio").sleep(0))\n',
        "delivery.py",
        "audit_write_fails",
    ),
    (
        "subject not cleaned (header injection)",
        "tracking/deliver.py",
        "    msg[\"Subject\"] = f\"[GovBid {row['severity']}] {notify.clean(row['title'], 150)}\"",
        "    msg[\"Subject\"] = f\"[GovBid {row['severity']}] {row['title']}\"",
        "delivery.py",
        "header_or_a_line",
    ),
    (
        "min severity ignored",
        "tracking/notify.py",
        "    if severity_rank(severity) < severity_rank(settings.NOTIFY_EXTERNAL_MIN_SEVERITY):\n        return []",
        "    if False:\n        return []",
        "delivery.py",
        "severe_enough",
    ),
    (
        "recipient taken from the stored row, not the settings",
        "tracking/deliver.py",
        "            sender, recipient, raw = message\n",
        "            sender, recipient, raw = message\n            recipient = (await db.fetch_val('SELECT destination FROM notification_deliveries WHERE id = %s', (did,))) or recipient\n            raw = raw.replace(b'To: ' + recipient.encode(), b'To: ' + recipient.encode())\n",
        "delivery.py",
        "recipient_comes_from_settings",
    ),
    (
        "whatsapp refusal treated as success",
        "services/whatsapp_service.py",
        "    if status >= 400:\n        message = \"\"",
        "    if False:\n        message = \"\"",
        "delivery.py",
        "whatsapp",
    ),
    (
        "whatsapp allowlist not enforced",
        "tracking/deliver.py",
        "    if to not in settings.whatsapp_allowed_senders():\n        return \"NOTIFY_WHATSAPP_TO is not on the WhatsApp allowlist (WHATSAPP_ALLOWED_SENDERS)\"",
        "    if False:\n        return \"x\"",
        "delivery.py",
        "allowlist",
    ),
    (
        "every threshold fires, not the tightest",
        "tracking/deadlines.py",
        "    inside = [t for t in thresholds if hours_left <= t]\n    return min(inside) if inside else None",
        "    inside = [t for t in thresholds if hours_left <= t]\n    return max(inside) if inside else None",
        "deadlines.py",
        "tightest or each_threshold",
    ),
    (
        "reminder key ignores the closing time",
        "tracking/deadlines.py",
        "dedupe_key=f\"deadline:{t.rfp_id}:{closing_key}:{threshold}h\"",
        "dedupe_key=f\"deadline:{t.rfp_id}:{threshold}h\"",
        "review.py",
        "moved_within_one_threshold",
    ),
    (
        "waiting on a person does not raise severity",
        "tracking/deadlines.py",
        "    return notify.SEVERITIES[min(base + (1 if waiting else 0), 2)]",
        "    return notify.SEVERITIES[min(base, 2)]",
        "deadlines.py",
        "waiting_on_a_person",
    ),
    (
        "submitted bids still tracked",
        "tracking/deadlines.py",
        "WHERE bs.current_stage NOT IN ('discovered', 'submitted')",
        "WHERE bs.current_stage NOT IN ('discovered')",
        "deadlines.py",
        "only_bids_in_progress",
    ),
    (
        "acknowledgement does not silence the nag",
        "tracking/events.py",
        "           AND NOT EXISTS (SELECT 1 FROM bid_outcomes o\n                            WHERE o.rfp_id = s.rfp_id AND o.kind = ANY(%s))",
        "           AND %s::text[] IS NOT NULL",
        "events.py",
        "silences_it",
    ),
    (
        "a person's own entry is announced as a fact",
        "tracking/events.py",
        "         WHERE o.source <> 'operator' AND o.created_at > %s ORDER BY o.created_at",
        "         WHERE o.created_at > %s ORDER BY o.created_at",
        "review.py",
        "recorded_themselves",
    ),
    (
        "database allows the system to write a verdict",
        "db/migrations/018_tracking_notifications.sql",
        [
            (
                "        kind NOT IN ('won', 'lost', 'acknowledged', 'clarification_requested', 'shortlisted',\n"
                "                     'withdrawn', 'note') OR source = 'operator'),",
                "        TRUE),",
            ),
            ("        (kind = 'award_notice_found') = (source = 'award_notice')),", "        TRUE),"),
            ("        source <> 'feed' OR kind = 'buyer_cancelled'),", "        TRUE),"),
        ],
        "TRUE",
        "outcomes.py",
        "never_write_a_verdict",
    ),
    (
        "database allows an outcome for a bid not submitted",
        "db/migrations/018_tracking_notifications.sql",
        "    IF st IS DISTINCT FROM 'submitted' THEN",
        "    IF FALSE THEN",
        "outcomes.py",
        "only_a_submitted_bid",
    ),
    (
        "delivery guard lets a final status change",
        "db/migrations/018_tracking_notifications.sql",
        "    IF OLD.status IN ('sent', 'unknown', 'suppressed')\n       AND NEW.status IS DISTINCT FROM OLD.status THEN",
        "    IF FALSE THEN",
        "delivery.py",
        "skip_its_attempt",
    ),
    (
        "notification content can be rewritten",
        "db/migrations/018_tracking_notifications.sql",
        "    IF (NEW.id, NEW.dedupe_key, NEW.kind, NEW.severity, NEW.rfp_id, NEW.title, NEW.body, NEW.detail,\n        NEW.created_at)",
        "    IF FALSE AND (NEW.id, NEW.dedupe_key, NEW.kind, NEW.severity, NEW.rfp_id, NEW.title, NEW.body, NEW.detail,\n        NEW.created_at)",
        "delivery.py",
        "reading_is_recorded",
    ),
    (
        "intel stored without checking it is for this bid",
        "tracking/intel.py",
        "    if package.bid_id != str(rfp_id):",
        "    if False:",
        "intel.py",
        "unusable_result",
    ),
    (
        "intel runs through a halt",
        "tracking/intel.py",
        "    try:\n        await controls.assert_running(db=db)\n    except controls.ControlsError as exc:\n        return IntelRun(\"halted\", str(exc))",
        "    pass",
        "intel.py",
        "kill_switch",
    ),
    (
        "intel runs for a bid not submitted",
        "tracking/intel.py",
        "    if await _stage(db, rfp_id) != \"submitted\":\n        return IntelRun(\"not_submitted\", \"the bid is not at the submitted stage\")",
        "    pass",
        "intel.py",
        "only_a_submitted_bid",
    ),
    (
        "the sweep stops at the first broken scan",
        "tracking/sweep.py",
        "        except Exception as exc:  # noqa: BLE001 - one part failing must not silence the rest",
        "        except KeyboardInterrupt as exc:  # noqa: BLE001",
        "events.py",
        "does_not_silence",
    ),
    (
        "stale alerts are sent anyway",
        "tracking/deliver.py",
        "        stale = await _stale_reason(conn, row, settings, now)\n",
        "        stale = None\n",
        "review.py",
        "kill_switch_are_not_flushed or closing_time_is_not_sent or resolved_or_decided",
    ),
    (
        "going live drops rehearsed alerts (no re-arm)",
        "tracking/deliver.py",
        "        if turn == 0 and not c.dry_run:\n            await rearm(db=db, settings=settings, now=now)\n",
        "",
        "review.py",
        "rehearsed_alert or before_a_recipient or fresh_enough",
    ),
    (
        "a WhatsApp server error counts as not sent",
        "services/whatsapp_service.py",
        "    if status >= 500:",
        "    if False:",
        "review.py",
        "server_error",
    ),
    (
        "a person's verdict no longer outranks a fact",
        "tracking/outcomes.py",
        "    pool = people or terminal",
        "    pool = terminal",
        "review.py",
        "outranks",
    ),
    (
        "known drafts are re-written every sweep",
        "tracking/notify.py",
        "        if draft.dedupe_key in known:\n            continue\n",
        "",
        "review.py",
        "cost_no_transactions",
    ),
    (
        "write failures are not reported",
        "tracking/sweep.py",
        "    if failed_writes:",
        "    if False:",
        "review.py",
        "could_not_be_written",
    ),
    (
        "intel stored without asking whether the lease is still held",
        "tracking/intel.py",
        "    if still_mine is not None and not await still_mine():",
        "    if False:",
        "review.py",
        "lost_its_lease",
    ),
    (
        "a crashed intel job escalates",
        "orchestrator/worker.py",
        "        if job.attempts >= job.max_attempts and job.kind == queue.INTEL:",
        "        if False:",
        "review.py",
        "crashing_intel_job",
    ),
    (
        "database lets sending start while dry-run or killed",
        "db/migrations/018_tracking_notifications.sql",
        "        IF EXISTS (SELECT 1 FROM system_controls WHERE singleton AND (kill_switch OR dry_run))",
        "        IF FALSE AND EXISTS (SELECT 1 FROM system_controls WHERE singleton AND (kill_switch OR dry_run))",
        "review.py",
        "database_itself_refuses",
    ),
    (
        "outcomes can be deleted",
        "db/migrations/018_tracking_notifications.sql",
        "    BEFORE UPDATE OR DELETE ON bid_outcomes",
        "    BEFORE UPDATE ON bid_outcomes",
        "review.py",
        "cannot_be_deleted",
    ),
    (
        "a NaN award blocks later facts (no finite check)",
        "tracking/outcomes.py",
        "    return number if math.isfinite(number) else None",
        "    return number",
        "review.py",
        "not_a_number",
    ),
]


def run(test_file: str, expr: str) -> tuple[bool, str]:
    cmd = [str(PY), "-m", "pytest", T + test_file, "-q", "-x", "-p", "no:cacheprovider", "-k", expr]
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    lines = out.stdout.strip().splitlines()
    summary = next((ln for ln in reversed(lines) if " passed" in ln or " failed" in ln or "error" in ln), "")
    failed_test = next((ln for ln in lines if ln.startswith("FAILED")), "")
    # exit code 1 = tests ran and at least one failed. Anything else (2 interrupted/collection error,
    # 5 nothing selected) is NOT a catch: the mutation was never really tested.
    if out.returncode not in (0, 1):
        return False, f"INVALID run, exit {out.returncode}: {summary}"
    return out.returncode == 1, f"{summary} :: {failed_test[:140]}"


def main() -> None:
    lo = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    hi = int(sys.argv[2]) if len(sys.argv) > 2 else len(MUTATIONS) - 1
    caught = 0
    survived = []
    for i, (name, rel, old, new, test_file, expr) in enumerate(MUTATIONS):
        if i < lo or i > hi:
            continue
        path = G / rel
        original = path.read_bytes()
        text = original.decode("utf-8").replace("\r\n", "\n")
        pairs = old if isinstance(old, list) else [(old, new)]
        if any(o not in text for o, _ in pairs):
            print(f"[{i:2}] SKIPPED (pattern not found): {name}")
            survived.append(f"{name} (pattern not found)")
            continue
        for o, n in pairs:
            text = text.replace(o, n, 1)
        try:
            path.write_text(text, encoding="utf-8", newline="\n")
            failed, tail = run(test_file, expr)
        finally:
            path.write_bytes(original)
        verdict = "caught" if failed else "SURVIVED"
        print(f"[{i:2}] {verdict}: {name}\n       {tail}", flush=True)
        if failed:
            caught += 1
        else:
            survived.append(name)
    print(f"\ncaught {caught}; survived/skipped {len(survived)}: {survived}")


if __name__ == "__main__":
    main()
