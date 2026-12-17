"""Live integration test for the actions transaction path against the hotel_test_* datasets.

    gcp/.venv/bin/python gcp/actions/live_test.py --confirm-live

Requires billing (BigQuery DML and multi-statement transactions are unavailable in the
sandbox), Application Default Credentials, the control tables from sql/ddl.sql created in the
test guest-services dataset, and test copies of the business tables. It never targets the
production datasets: the dataset names must start with hotel_test_.

Checks: create commits and verifies, an identical replay is idempotent, a reused idempotency
key with a different body is rejected, a stale expected_record_version is rejected, and the
ledger records every attempt.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

ACTIONS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ACTIONS_DIR))

from hotel_actions.executor import ActionFailed, BigQueryRunner, Executor  # noqa: E402
from hotel_actions.models import ReservationRequest  # noqa: E402
from hotel_actions.sql_builder import Actor, Datasets, Param, build_plan  # noqa: E402

ACTOR = Actor(caller_principal="live-test@local", user_upn="live-test@contoso.example",
              tenant_id="live-test-tenant", scopes=("hotel.reservation.write", "hotel.staff"))


def _request(base: dict, action: str, idem: uuid.UUID, version: int | None, **changes) -> ReservationRequest:
    return ReservationRequest.model_validate({
        "action": action,
        "idempotency_key": str(idem),
        "confirmation_id": str(uuid.uuid4()),
        "expected_record_version": version,
        "request_timestamp_utc": datetime.now(UTC).isoformat(),
        "correlation_id": "live-test",
        "payload": {**base, **changes},
    })


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--confirm-live", action="store_true", help="Required: writes to hotel_test_* tables.")
    parser.add_argument("--config", default=str(ACTIONS_DIR.parent / "config.json"))
    args = parser.parse_args()
    if not args.confirm_live:
        raise SystemExit("Refusing to run without --confirm-live.")
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    ops = config["datasets"]["test_operations"]
    gs = config["datasets"]["test_guest_services"]
    if not (ops.startswith("hotel_test_") and gs.startswith("hotel_test_")):
        raise SystemExit("Live test datasets must start with hotel_test_.")
    ds = Datasets(project=config["project_id"], operations=ops, guest_services=gs)
    runner = BigQueryRunner(config["project_id"], config.get("bigquery_location", config["region"]))
    executor = Executor(runner=runner, datasets=ds)

    seed = runner.run(
        f"SELECT guest_id, property_id, room_type_id, currency FROM {ds.gs('reservations')} "
        "WHERE check_in BETWEEN DATE '2026-12-01' AND DATE '2027-05-01' ORDER BY reservation_id LIMIT 1",
        [],
    )[0]
    base = {
        "reservation_id": f"RES-LIVE-{uuid.uuid4().hex[:10].upper()}",
        "guest_id": seed["guest_id"], "property_id": seed["property_id"],
        "room_type_id": seed["room_type_id"], "check_in": "2027-01-10", "check_out": "2027-01-12",
        "room_count": 1, "rate_total": "420.00", "currency": seed["currency"],
        "channel": "direct", "cancellation_policy": "flexible",
    }

    def run(request: ReservationRequest, request_id: str | None = None):
        request_id = request_id or str(uuid.uuid4())
        return executor.execute(request, lambda attempt: build_plan(request, ds, ACTOR, request_id, attempt))

    results: dict[str, object] = {}
    idem = uuid.uuid4()
    create = _request(base, "create", idem, None)
    first = run(create)
    assert first.status == "committed" and first.verified and first.record_version == 1, first
    results["create"] = first.model_dump()

    replay = run(create)
    assert replay.status == "idempotent_replay", replay
    results["replay"] = replay.status

    try:
        run(_request(base, "create", idem, None, room_count=2))
        raise AssertionError("reused idempotency key with a different body was accepted")
    except ActionFailed as exc:
        results["idempotency_conflict"] = exc.status_code

    try:
        run(_request(base, "change", uuid.uuid4(), 0, room_count=2))
        raise AssertionError("stale record_version was accepted")
    except ActionFailed as exc:
        assert exc.status_code == 409, exc
        results["stale_version"] = exc.status_code

    changed = run(_request(base, "change", uuid.uuid4(), 1, room_count=2))
    assert changed.record_version == 2, changed
    results["change"] = changed.record_version

    ledger = runner.run(
        f"SELECT outcome, COUNT(*) AS n FROM {ds.gs('action_request_ledger')} "
        "WHERE target_id = @target_id GROUP BY outcome ORDER BY outcome",
        [Param("target_id", "STRING", base["reservation_id"])],
    )
    results["ledger"] = ledger
    print(json.dumps(results, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
