"""split the X-ray stage into a queue and the scan

The scan itself should take no more than about 5 minutes (from the project
owner's work at the port, issue #14), but the ``xray_scan`` stage also held
the wait for the scanner. A new ``xray_queue`` stage, between physical
inspection and the scan, holds that wait. The scan gets a target of 5
minutes; the queue has none until there are measurements.

What happens to existing data:

* A container that is in ``xray_scan`` right now moves to the queue, with the
  same entry time: a scan lasts minutes, so it is almost certainly waiting.
  The X-ray unit records the start of the scan when it begins.
* Finished X-ray visits stay as they are. Their time is queue and scan
  together, because the moment the scan started was never recorded.
* A target already set on ``xray_scan`` was for both together. It is replaced
  by the 5 minutes, and the old value is kept in the audit log.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-23

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCAN_TARGET_MINUTES = 5

QUEUE = "(SELECT id FROM stages WHERE code = 'xray_queue')"
SCAN = "(SELECT id FROM stages WHERE code = 'xray_scan')"


def _shift_sequences(after: int, by: int) -> None:
    # In two steps, because the unique constraint is checked row by row.
    op.execute(f"UPDATE stages SET sequence = sequence + 1000 WHERE sequence > {after}")
    op.execute(f"UPDATE stages SET sequence = sequence - 1000 + ({by}) WHERE sequence > 1000")


def upgrade() -> None:
    """Upgrade schema."""
    _shift_sequences(after=6, by=1)
    op.execute(
        "INSERT INTO stages (code, sequence, name, name_ar, department_id, red_lane_only)"
        " SELECT 'xray_queue', 7, 'X-ray queue', 'انتظار الفحص بالأشعة', department_id, true"
        " FROM stages WHERE code = 'xray_scan'"
    )
    op.execute(
        f"""
        UPDATE stage_events e SET stage_id = {QUEUE}
        WHERE e.stage_id = {SCAN} AND e.event_type = 'enter' AND NOT EXISTS (
            SELECT 1 FROM stage_events later
            WHERE later.container_id = e.container_id AND later.stage_id = e.stage_id
            AND (later.occurred_at, later.id) > (e.occurred_at, e.id)
        )
        """
    )
    op.execute(
        f"""
        INSERT INTO audit_log (action, entity_type, entity_key, changes)
        SELECT 'update', 'stage', code, jsonb_build_object(
            'target_minutes',
            jsonb_build_object('old', target_minutes, 'new', {SCAN_TARGET_MINUTES})
        )
        FROM stages
        WHERE code = 'xray_scan' AND target_minutes IS NOT NULL
        AND target_minutes <> {SCAN_TARGET_MINUTES}
        """
    )
    op.execute(f"UPDATE stages SET target_minutes = {SCAN_TARGET_MINUTES} WHERE code = 'xray_scan'")


def downgrade() -> None:
    """Downgrade schema: queue and scan become one ``xray_scan`` visit again."""
    # The alert check opens these again if they are still due.
    op.execute(
        f"""
        UPDATE alerts SET closed_at = now(), close_reason = 'no_longer_due'
        WHERE closed_at IS NULL AND stage_id IN ({QUEUE}, {SCAN})
        """
    )
    op.execute(f"UPDATE alerts SET stage_id = {SCAN} WHERE stage_id = {QUEUE}")
    # Where the scan began the moment the queue ended, drop both events, which
    # leaves one visit from the queue entry to the end of the scan.
    op.execute(
        f"""
        WITH handover AS (
            SELECT queue_exit.id AS queue_exit_id, scan_enter.id AS scan_enter_id
            FROM stage_events queue_exit
            JOIN stage_events scan_enter
                ON scan_enter.container_id = queue_exit.container_id
                AND scan_enter.occurred_at = queue_exit.occurred_at
            WHERE queue_exit.stage_id = {QUEUE} AND queue_exit.event_type = 'exit'
            AND scan_enter.stage_id = {SCAN} AND scan_enter.event_type = 'enter'
        )
        DELETE FROM stage_events WHERE id IN (
            SELECT queue_exit_id FROM handover UNION SELECT scan_enter_id FROM handover
        )
        """
    )
    op.execute(f"UPDATE stage_events SET stage_id = {SCAN} WHERE stage_id = {QUEUE}")
    op.execute("DELETE FROM stages WHERE code = 'xray_queue'")
    # A 5-minute target makes no sense for queue and scan together.
    op.execute("UPDATE stages SET target_minutes = NULL WHERE code = 'xray_scan'")
    _shift_sequences(after=7, by=-1)
