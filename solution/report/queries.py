"""SQL-based linking, derived facts, and report queries."""
from __future__ import annotations

import sqlite3

_BASE_CTES = """
WITH call_lead_map AS (
    SELECT DISTINCT e.workflow_id, e.call_id, l.id AS lead_id
    FROM interaction_ledger e
    JOIN leads l
      ON l.workflow_id = e.workflow_id
     AND l.phone_hmac = e.phone_hmac
    WHERE e.phone_hmac IS NOT NULL
),
linked_events AS (
    SELECT
        e.*,
        COALESCE(l.id, clm.lead_id) AS lead_id
    FROM interaction_ledger e
    LEFT JOIN leads l
      ON e.phone_hmac IS NOT NULL
     AND l.workflow_id = e.workflow_id
     AND l.phone_hmac = e.phone_hmac
    LEFT JOIN call_lead_map clm
      ON e.event_type = 'disposition.override'
     AND clm.workflow_id = e.workflow_id
     AND clm.call_id = e.call_id
),
latest_override AS (
    SELECT workflow_id, call_id, disposition_code
    FROM (
        SELECT
            le.workflow_id,
            le.call_id,
            le.disposition_code,
            ROW_NUMBER() OVER (
                PARTITION BY le.workflow_id, le.call_id
                ORDER BY le.occurred_at_ist DESC, le.event_id DESC
            ) AS rn
        FROM linked_events le
        JOIN dispositions d
          ON d.workflow_id = le.workflow_id
         AND d.code = le.disposition_code
        WHERE le.lead_id IS NOT NULL
          AND le.event_type = 'disposition.override'
    )
    WHERE rn = 1
),
latest_set AS (
    SELECT workflow_id, call_id, disposition_code
    FROM (
        SELECT
            le.workflow_id,
            le.call_id,
            le.disposition_code,
            ROW_NUMBER() OVER (
                PARTITION BY le.workflow_id, le.call_id
                ORDER BY le.occurred_at_ist DESC, le.event_id DESC
            ) AS rn
        FROM linked_events le
        JOIN dispositions d
          ON d.workflow_id = le.workflow_id
         AND d.code = le.disposition_code
        WHERE le.lead_id IS NOT NULL
          AND le.event_type = 'disposition.set'
    )
    WHERE rn = 1
),
initiated_calls AS (
    SELECT
        workflow_id,
        call_id,
        lead_id,
        occurred_at_ist,
        occurred_date_ist,
        ROW_NUMBER() OVER (
            PARTITION BY workflow_id, call_id
            ORDER BY occurred_at_ist ASC, event_id ASC
        ) AS rn
    FROM linked_events
    WHERE lead_id IS NOT NULL
      AND event_type = 'call.initiated'
),
linked_calls AS (
    SELECT
        ci.workflow_id,
        ci.call_id,
        ci.lead_id,
        ci.occurred_at_ist AS initiated_at_ist,
        ci.occurred_date_ist AS call_date_ist,
        EXISTS (
            SELECT 1 FROM linked_events cc
            WHERE cc.lead_id IS NOT NULL
              AND cc.workflow_id = ci.workflow_id
              AND cc.call_id = ci.call_id
              AND cc.event_type = 'call.connected'
        ) AS is_connected,
        EXISTS (
            SELECT 1 FROM linked_events tf
            WHERE tf.lead_id IS NOT NULL
              AND tf.workflow_id = ci.workflow_id
              AND tf.call_id = ci.call_id
              AND tf.event_type = 'call.telephony_failed'
        ) AS has_telephony_failed,
        COALESCE(lo.disposition_code, ls.disposition_code) AS effective_disposition
    FROM initiated_calls ci
    LEFT JOIN latest_override lo
      ON lo.workflow_id = ci.workflow_id AND lo.call_id = ci.call_id
    LEFT JOIN latest_set ls
      ON ls.workflow_id = ci.workflow_id AND ls.call_id = ci.call_id
    WHERE ci.rn = 1
),
enriched_calls AS (
    SELECT
        c.*,
        COALESCE(d.is_terminal, 0) AS is_terminal,
        COALESCE(d.is_success, 0) AS is_success
    FROM linked_calls c
    LEFT JOIN dispositions d
      ON d.workflow_id = c.workflow_id AND d.code = c.effective_disposition
),
lead_agg AS (
    SELECT
        l.id AS lead_id,
        l.workflow_id,
        l.external_ref,
        l.batch_id,
        l.phone_masked,
        COUNT(ec.call_id) AS total_calls,
        COALESCE(SUM(ec.is_connected), 0) AS connected_calls,
        COALESCE(SUM(ec.has_telephony_failed), 0) AS telephony_failed_calls,
        MAX(ec.initiated_at_ist) AS last_call_at,
        COALESCE(MAX(ec.is_terminal), 0) AS has_terminal,
        COALESCE(MAX(ec.is_success), 0) AS ever_success
    FROM leads l
    LEFT JOIN enriched_calls ec ON ec.lead_id = l.id
    GROUP BY l.id
),
lead_current_disp AS (
    SELECT lead_id, effective_disposition
    FROM (
        SELECT
            lead_id,
            effective_disposition,
            ROW_NUMBER() OVER (
                PARTITION BY lead_id
                ORDER BY initiated_at_ist DESC, call_id DESC
            ) AS rn
        FROM enriched_calls
        WHERE effective_disposition IS NOT NULL
    )
    WHERE rn = 1
),
lead_summary AS (
    SELECT
        la.lead_id,
        la.workflow_id,
        la.external_ref,
        la.batch_id,
        la.phone_masked,
        CASE
            WHEN la.total_calls = 0 THEN 'yet_to_reach_out'
            WHEN la.has_terminal = 1 THEN 'completed'
            WHEN la.telephony_failed_calls = la.total_calls THEN 'in_progress_telephony_failed'
            ELSE 'in_progress_dialed'
        END AS bucket,
        la.total_calls,
        la.connected_calls,
        COALESCE(la.last_call_at, '') AS last_call_at,
        COALESCE(lcd.effective_disposition, '') AS current_disposition,
        la.ever_success
    FROM lead_agg la
    LEFT JOIN lead_current_disp lcd ON lcd.lead_id = la.lead_id
)
"""


def fetch_batch_summary(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    sql = _BASE_CTES + """
    SELECT
        workflow_id,
        batch_id,
        COUNT(*) AS total_leads,
        SUM(CASE WHEN bucket = 'yet_to_reach_out' THEN 1 ELSE 0 END) AS yet_to_reach_out,
        SUM(CASE WHEN bucket = 'in_progress_telephony_failed' THEN 1 ELSE 0 END) AS in_progress_telephony_failed,
        SUM(CASE WHEN bucket = 'in_progress_dialed' THEN 1 ELSE 0 END) AS in_progress_dialed,
        SUM(CASE WHEN bucket = 'completed' THEN 1 ELSE 0 END) AS completed
    FROM lead_summary
    GROUP BY workflow_id, batch_id
    ORDER BY workflow_id ASC, batch_id ASC
    """
    return conn.execute(sql).fetchall()


def fetch_daily_overview(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    sql = _BASE_CTES + """
    SELECT
        workflow_id,
        call_date_ist AS date,
        COUNT(*) AS total_calls,
        SUM(is_connected) AS connected_calls,
        COUNT(DISTINCT CASE WHEN is_success = 1 THEN lead_id END) AS success_leads
    FROM enriched_calls
    GROUP BY workflow_id, call_date_ist
    ORDER BY workflow_id ASC, call_date_ist ASC
    """
    return conn.execute(sql).fetchall()


def fetch_lead_report(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    sql = _BASE_CTES + """
    SELECT
        workflow_id,
        external_ref,
        batch_id,
        phone_masked,
        bucket,
        total_calls,
        connected_calls,
        last_call_at,
        current_disposition,
        ever_success
    FROM lead_summary
    ORDER BY workflow_id ASC, external_ref ASC
    """
    return conn.execute(sql).fetchall()


def fetch_rejections(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT workflow_id, batch_id, row_number, reason
        FROM lead_rejections
        ORDER BY workflow_id ASC, batch_id ASC, row_number ASC
        """
    ).fetchall()


def fetch_data_quality(conn: sqlite3.Connection) -> dict:
    counters = {
        row["key"]: row["value"]
        for row in conn.execute("SELECT key, value FROM pipeline_counters")
    }

    rej_rows = conn.execute(
        """
        SELECT reason, COUNT(*) AS cnt
        FROM lead_rejections
        GROUP BY reason
        ORDER BY reason ASC
        """
    ).fetchall()
    rejections_by_reason = {r["reason"]: r["cnt"] for r in rej_rows}
    lead_rows_rejected = sum(rejections_by_reason.values())

    dq_sql = """
    WITH call_lead_map AS (
        SELECT DISTINCT e.workflow_id, e.call_id, l.id AS lead_id
        FROM interaction_ledger e
        JOIN leads l
          ON l.workflow_id = e.workflow_id
         AND l.phone_hmac = e.phone_hmac
        WHERE e.phone_hmac IS NOT NULL
    ),
    linked_events AS (
        SELECT
            e.event_type,
            e.workflow_id,
            e.disposition_code,
            COALESCE(l.id, clm.lead_id) AS lead_id
        FROM interaction_ledger e
        LEFT JOIN leads l
          ON e.phone_hmac IS NOT NULL
         AND l.workflow_id = e.workflow_id
         AND l.phone_hmac = e.phone_hmac
        LEFT JOIN call_lead_map clm
          ON e.event_type = 'disposition.override'
         AND clm.workflow_id = e.workflow_id
         AND clm.call_id = e.call_id
    )
    SELECT
        COALESCE(SUM(CASE WHEN le.lead_id IS NULL THEN 1 ELSE 0 END), 0) AS orphan_events,
        COALESCE(SUM(
            CASE
                WHEN le.lead_id IS NOT NULL
                 AND le.event_type IN ('disposition.set', 'disposition.override')
                 AND d.code IS NULL
                THEN 1 ELSE 0
            END
        ), 0) AS unknown_disposition_events
    FROM linked_events le
    LEFT JOIN dispositions d
      ON d.workflow_id = le.workflow_id
     AND d.code = le.disposition_code
    """
    dq_row = conn.execute(dq_sql).fetchone()

    return {
        "lead_rows_total": counters.get("lead_rows_total", 0),
        "lead_rows_rejected": lead_rows_rejected,
        "rejections_by_reason": rejections_by_reason,
        "duplicate_lead_rows_merged": counters.get("duplicate_lead_rows_merged", 0),
        "field_warnings": counters.get("field_warnings", 0),
        "events_total": counters.get("events_total", 0),
        "malformed_events": counters.get("malformed_events", 0),
        "duplicate_events_dropped": counters.get("duplicate_events_dropped", 0),
        "orphan_events": dq_row["orphan_events"],
        "unknown_disposition_events": dq_row["unknown_disposition_events"],
    }

