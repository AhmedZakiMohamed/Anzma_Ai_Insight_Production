"""The ticket timer on a real PostgreSQL: incident -> ticket -> severity rise -> overdue -> one escalation.

Everything happens in one transaction that is rolled back, so the shared migrated database is left as it was.
"""
from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from app.boxes.tickets.impl import mail, tickets
from pg_guard import require_disposable_pg


@pytest.fixture()
def cur():
    host, port = require_disposable_pg()
    conn = psycopg.connect(host=host, port=port, user=os.getenv("PGUSER", "postgres"), password=os.environ["PGPASSWORD"],
                           dbname=os.getenv("PGDATABASE", "anzma"), row_factory=dict_row)
    try:
        with conn.cursor() as c:
            yield c
    finally:
        conn.rollback()
        conn.close()


def one(cur, sql, *params):
    cur.execute(sql, params)
    return cur.fetchone()


def user(cur, tag, name):
    uid = one(cur, "INSERT INTO users(email,display_name,password_hash,status) VALUES (%s,%s,'test-only','active') "
                   "RETURNING user_id", f"{name}-{tag}@example.test", name)["user_id"]
    cur.execute("INSERT INTO user_roles(user_id,role_id) SELECT %s, role_id FROM roles WHERE name='Administrator'", (uid,))
    return uid


def test_incident_ticket_severity_rise_and_one_escalation(cur):
    tag = uuid4().hex[:8]
    lead, boss, duty = (user(cur, tag, name) for name in ("lead", "boss", "duty"))
    cur.execute("""INSERT INTO teams(name,role_id,leader_user_id,manager_user_id,on_duty_user_id,urgent_hours,normal_hours,
                                     low_hours,is_default)
                   SELECT %s, role_id, %s, %s, %s, 4, 24, 72, true FROM roles WHERE name='Maintenance'""",
                (f"Timer {tag}", lead, boss, duty))
    building = one(cur, "INSERT INTO buildings(name,building_code) VALUES (%s,%s) RETURNING building_id",
                   f"Timer {tag}", f"TIMER-{tag.upper()}")["building_id"]
    location = one(cur, "INSERT INTO locations(building_id,floor,name) VALUES (%s,1,'Plant') RETURNING location_id",
                   building)["location_id"]
    cur.execute("INSERT INTO system_types(code) VALUES ('HVAC') ON CONFLICT (code) DO NOTHING")
    asset = one(cur, """INSERT INTO assets(asset_code,name,asset_type,system_type_id,location_id)
                        SELECT %s,'CRAC 9','CRAC',system_type_id,%s FROM system_types WHERE code='HVAC'
                        RETURNING asset_id""", f"TIMER-{tag}", location)["asset_id"]
    incident = one(cur, """INSERT INTO incidents(location_id,title,severity,first_ts,last_ts)
                           VALUES (%s,'Cooling lost','info',now(),now()) RETURNING incident_id""", location)["incident_id"]
    cur.execute("""INSERT INTO alerts(rule_id,detection_method,severity,asset_id,title,summary,first_ts,last_ts,detected_ts,
                                      evidence,incident_id)
                   VALUES ('timer-test','threshold','info',%s,'Hot','Hot',now(),now(),now(),'{}',%s)""", (asset, incident))

    def ticket():
        return one(cur, "SELECT * FROM tickets WHERE incident_id=%s", incident)

    def count(table, column, value):
        return one(cur, f"SELECT count(*) AS n FROM {table} WHERE ticket_id=%s AND {column}=%s",
                   ticket()["ticket_id"], value)["n"]

    tickets.open_incident_tickets(cur)
    first = ticket()
    assert (first["kind"], first["priority"], first["system_type_code"], first["equipment"], first["owner_user_id"]) == (
        "incident", "low", "HVAC", "CRAC 9", duty)

    cur.execute("UPDATE incidents SET severity='critical' WHERE incident_id=%s", (incident,))
    tickets.open_incident_tickets(cur)
    raised = ticket()
    assert raised["priority"] == "urgent" and raised["due_at"] < first["due_at"]
    assert count("ticket_history", "action", "priority_raised") == 1

    late = raised["due_at"] + timedelta(hours=1)
    for _ in range(2):                                   # the second tick must add nothing
        tickets.open_incident_tickets(cur)
        mail._queue_due(cur, late)
    assert ticket()["escalated_at"] is not None
    assert count("ticket_history", "action", "escalated") == 1
    assert count("ticket_history", "action", "priority_raised") == 1
    assert count("ticket_emails", "kind", "escalated") == 1
    assert count("ticket_emails", "kind", "due") == 2    # the owner and the team leader


def test_camera_back_online_confirms_the_waiting_ticket(cur):
    """The real event names are lowercase (migration 014); the recovery check must still match them."""
    tag = uuid4().hex[:8]
    lead = user(cur, tag, "lead")
    cur.execute("""INSERT INTO teams(name,role_id,leader_user_id,manager_user_id,on_duty_user_id,urgent_hours,normal_hours,
                                     low_hours,is_default)
                   SELECT %s, role_id, %s, %s, %s, 4, 24, 72, true FROM roles WHERE name='Maintenance'""",
                (f"Camera {tag}", lead, lead, lead))
    building = one(cur, "INSERT INTO buildings(name,building_code) VALUES (%s,%s) RETURNING building_id",
                   f"Camera {tag}", f"CAM-{tag.upper()}")["building_id"]
    location = one(cur, "INSERT INTO locations(building_id,floor,name) VALUES (%s,1,'Gate') RETURNING location_id",
                   building)["location_id"]
    cur.execute("INSERT INTO system_types(code) VALUES ('CCTV') ON CONFLICT (code) DO NOTHING")
    asset = one(cur, """INSERT INTO assets(asset_code,name,asset_type,system_type_id,location_id)
                        SELECT %s,'Gate camera','Camera',system_type_id,%s FROM system_types WHERE code='CCTV'
                        RETURNING asset_id""", f"CAM-{tag}", location)["asset_id"]
    incident = one(cur, """INSERT INTO incidents(location_id,title,severity,first_ts,last_ts)
                           VALUES (%s,'Camera offline','warning',now(),now()) RETURNING incident_id""", location)["incident_id"]
    cur.execute("""INSERT INTO alerts(rule_id,detection_method,severity,asset_id,title,summary,first_ts,last_ts,detected_ts,
                                      evidence,incident_id)
                   VALUES ('CCTV_OFFLINE_LONG','threshold','warning',%s,'Off','Off',now(),now(),now(),'{}',%s)""",
                (asset, incident))
    tickets.open_incident_tickets(cur)
    ticket_id = one(cur, "SELECT ticket_id FROM tickets WHERE incident_id=%s", incident)["ticket_id"]
    cur.execute("UPDATE tickets SET status='waiting', reason='Restarted', resolved_by=%s, resolved_at=now() WHERE ticket_id=%s",
                (lead, ticket_id))
    assert not tickets.confirm_recovered(cur, ticket_id, resolve_incident=lambda *a: None)
    cur.execute("""INSERT INTO event_records(asset_id,event_type_id,ts,severity)
                   SELECT %s, event_type_id, now() + interval '1 second', 'info' FROM event_types WHERE name='camera_online'""", (asset,))
    assert tickets.confirm_recovered(cur, ticket_id, resolve_incident=lambda *a: None)
    assert one(cur, "SELECT status, validation FROM tickets WHERE ticket_id=%s", ticket_id) == {
        "status": "resolved", "validation": "system"}
