"""Demo data for testing (professor's review: "try many reports on one maintenance personnel").

    py seed_demo.py --maintenance mario --count 40        # 40 reports assigned to the maintenance user "mario"
    py seed_demo.py --count 30 --spread                    # 30 reports spread across all maintenance staff by workload
    py seed_demo.py --all                                  # a full demo: one account for every role + data for every module
    py seed_demo.py --clean                                # remove everything this script created

--all creates these accounts (password for all: DemoLogin2026):
    demo.sysadmin  demo.subadmin  demo.security  demo.security2  demo.maintenance  demo.maintenance2  demo.resident
    plus 4 more residents, and 3 sign-up applicants (waiting, verified, rejected) so the approval screens have something to show.
Run it more than once and it simply skips what already exists. --clean removes every demo account and everything they own.

Every demo report starts with "[DEMO]" so it is easy to spot and to remove. It needs at least one active resident
(used as the reporter) and the maintenance user to exist. Never run this on the real, live database."""
import argparse
import random
import sys
from datetime import date, datetime, timedelta

from werkzeug.security import generate_password_hash

from common import CATEGORIES, DUE_DAYS, SEVERITY_TO_PRIORITY, compose_address, get_conn, lot_key

DEMO_PASSWORD = "DemoLogin2026"

PLACES = ["Corner of Maple St. and Acacia St.", "Beside the chapel", "Phase 2 park", "In front of the clubhouse",
          "Gate 2 drainage", "Block 7 basketball court", "Along Narra St.", "Near the water tank", "Phase 1 entrance",
          "Behind the multi-purpose hall"]
PROBLEMS = {"Garbage accumulation": "Garbage bags piling up for three days, smells bad.",
            "Clogged drainage": "Drain is clogged, water stays after rain.",
            "Flooding": "Road floods ankle-deep whenever it rains.",
            "Damaged streetlight": "Streetlight is off at night, the street is very dark.",
            "Damaged road": "Large pothole, motorcycles keep swerving around it.",
            "Plumbing": "Leaking pipe near the sidewalk, water wasting.",
            "Electrical": "Exposed wire on the post, sparks when it rains.",
            "Trees and landscaping": "Overgrown branches touching the power line.",
            "Common areas": "Broken bench and swing in the playground.",
            "Other": "Stray dogs tearing open garbage bags."}
STATUS_MIX = ["pending"] * 5 + ["in_progress"] * 3 + ["completed"] * 2


# username, full name, role, status, (phase, block, lot, street), residency
ACCOUNTS = [
    ("demo.sysadmin", "Sofia Reyes", "sysadmin", "active", None, None),
    ("demo.subadmin", "Marco Villanueva", "subadmin", "active", None, None),
    ("demo.security", "Ramon Dizon", "security", "active", None, None),
    ("demo.security2", "Elena Cabrera", "security", "active", None, None),
    ("demo.maintenance", "Mario Santos", "maintenance", "active", None, None),
    ("demo.maintenance2", "Joel Navarro", "maintenance", "active", None, None),
    ("demo.resident", "Juan Dela Cruz", "resident", "active", ("1", "3", "12", "Maple St."), "owner"),
    ("demo.resident2", "Maria Lopez", "resident", "active", ("1", "5", "8", "Acacia St."), "owner"),
    ("demo.resident3", "Pedro Ramos", "resident", "active", ("2", "2", "4", "Narra St."), "tenant"),
    ("demo.resident4", "Ana Bautista", "resident", "active", ("2", "6", "15", "Maple St."), "owner"),
    ("demo.resident5", "Carlo Mendoza", "resident", "active", ("2", "7", "1", "Narra St."), "household"),
    ("demo.applicant1", "Lea Fernandez", "resident", "pending", ("1", "4", "20", "Acacia St."), "owner"),
    ("demo.applicant2", "Ben Aquino", "resident", "verified", ("2", "3", "9", "Maple St."), "tenant"),
    ("demo.applicant3", "Tina Gomez", "resident", "rejected", ("1", "9", "2", "Narra St."), "owner"),
]


def ago(days=0, hours=0):
    return datetime.now() - timedelta(days=days, hours=hours)


def seed_all(cur):
    """One account per actor and sample data for every module. Safe to run again: existing demo accounts are reused."""
    ph = generate_password_hash(DEMO_PASSWORD)
    uid = {}
    for username, name, role, status, lot, res in ACCOUNTS:
        cur.execute("SELECT id FROM users WHERE username=%s", (username,))
        row = cur.fetchone()
        if row:
            uid[username] = row["id"]
            continue
        p, b, l, st = lot or (None, None, None, None)
        addr = compose_address(p, b, l, st) if lot else None
        cur.execute(
            "INSERT INTO users (full_name, username, email, password_hash, role, status, phase, block, lot, street, address, "
            "residency, phone, submitted_at, review_note, must_change_password) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0)",
            (name, username, f"{username}@demo.local", ph, role, status, p, b, l, st, addr, res,
             "0917 000 0000" if role == "resident" else None, ago(2) if status in ("pending", "verified", "rejected") else None,
             "Name and lot not found in the masterlist." if status == "rejected" else None))
        uid[username] = cur.lastrowid
    if uid.get("demo.applicant2"):
        cur.execute("UPDATE users SET verified_by=%s, verified_at=%s, verify_note=%s WHERE id=%s AND status='verified'",
                    (uid["demo.subadmin"], ago(1), "Matches the masterlist.", uid["demo.applicant2"]))
    sub, sec1, sec2 = uid["demo.subadmin"], uid["demo.security"], uid["demo.security2"]
    mt1, mt2 = uid["demo.maintenance"], uid["demo.maintenance2"]
    res = [uid[f"demo.resident{n}"] if n > 1 else uid["demo.resident"] for n in range(1, 6)]

    # masterlist: the lots the demo residents and applicants live in (rejected applicant is NOT on it)
    cur.execute("SELECT COUNT(*) AS n FROM resident_masterlist WHERE note LIKE '[DEMO]%%'")
    if not cur.fetchone()["n"]:
        for username, name, role, status, lot, _ in ACCOUNTS:
            if lot and status != "rejected":
                p, b, l, _st = lot
                cur.execute("INSERT INTO resident_masterlist (phase, block, lot, full_name, note, phase_key, bl_key, added_by) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                            (p, b, l, name, "[DEMO] sample masterlist entry", lot_key(p), f"{lot_key(b)}-{lot_key(l)}", sub))

    # problem reports in every state, with a map pin and a timeline
    cur.execute("SELECT value FROM settings WHERE key_name IN ('map_lat','map_lng') ORDER BY key_name")
    vals = [float(r["value"]) for r in cur.fetchall()]
    lat0, lng0 = (vals + [10.2447, 123.7964])[:2]
    cur.execute("SELECT COUNT(*) AS n FROM maintenance_requests WHERE description LIKE '[DEMO]%%' AND resident_id IN "
                "(SELECT id FROM users WHERE username LIKE 'demo.%%')")
    if not cur.fetchone()["n"]:
        plan = [("pending", None), ("pending", mt1), ("in_progress", mt1), ("in_progress", mt2), ("completed", mt1),
                ("completed", mt2), ("pending", mt2), ("in_progress", mt1), ("cancelled", None), ("pending", mt1)]
        for i, (status, who) in enumerate(plan * 2):
            cat = CATEGORIES[i % len(CATEGORIES)]
            sev = ["low", "medium", "high"][i % 3]
            filed = date.today() - timedelta(days=(i * 2) % 15)
            cur.execute(
                "INSERT INTO maintenance_requests (resident_id, category, severity, priority, location, latitude, longitude, "
                "description, status, assigned_to, assigned_at, auto_assigned, due_date, reviewed_at, created_at, completed_at, "
                "work_notes, cancel_reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (res[i % 5], cat, sev, SEVERITY_TO_PRIORITY[sev], random.choice(PLACES),
                 round(lat0 + random.uniform(-0.0025, 0.0025), 6), round(lng0 + random.uniform(-0.0038, 0.0038), 6),
                 f"[DEMO] {PROBLEMS.get(cat, 'Needs fixing.')}", status, who, filed if who else None, 1 if who else 0,
                 filed + timedelta(days=DUE_DAYS[sev]) if who else None, filed if who else None, filed,
                 filed + timedelta(days=2) if status == "completed" else None,
                 "Fixed and checked." if status == "completed" else None,
                 "resident" if status == "cancelled" else None))
            rid = cur.lastrowid
            cur.execute("INSERT INTO report_history (request_id, actor_id, text, created_at) VALUES (%s,%s,%s,%s)",
                        (rid, res[i % 5], "Report filed", filed))

    # lost & found: every stage of the guardhouse flow
    cur.execute("SELECT COUNT(*) AS n FROM lost_found WHERE item_name LIKE '[DEMO]%%'")
    if not cur.fetchone()["n"]:
        def item(by, kind, name, desc, loc, status, assigned=None, **kw):
            cols = dict(reported_by=by, kind=kind, item_name=f"[DEMO] {name}", description=desc, location=loc, status=status,
                        assigned_to=assigned, created_at=ago(kw.pop("days", 1)))
            cols.update(kw)
            cur.execute(f"INSERT INTO lost_found ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))})", list(cols.values()))
            lid = cur.lastrowid
            cur.execute("INSERT INTO lost_found_history (item_id, actor_id, text, created_at) VALUES (%s,%s,%s,%s)",
                        (lid, by, "Item logged" if kind == "found" else "Lost report filed by the resident", cols["created_at"]))
            return lid
        item(res[0], "lost", "Black wallet", "Brown leather, has a family photo inside.", "Near the chapel", "open", sec1, days=3)
        item(res[1], "lost", "Blue umbrella", "Folding umbrella with a wooden handle.", "Clubhouse", "open", sec2, days=2)
        item(res[2], "lost", "House keys", "Three keys on a red strap.", "Phase 2 park", "closed", sec1, days=6,
             close_note="Owner found it.")
        item(res[3], "found", "Toyota car key", "Key with a red strap. Describe the rest to claim.", "Basketball court", "turnover",
             sec1, days=0)
        item(res[4], "found", "Kids bicycle helmet", "Small blue helmet.", "Playground", "open", sec2, days=3,
             received_by=sec2, received_at=ago(3), handled_by=sec2, hidden_detail="Name written inside the strap")
        c = item(res[0], "found", "Prescription glasses", "Black frame in a grey case.", "Gate 1", "claimed", sec1, days=4,
                 received_by=sec1, received_at=ago(4), handled_by=sec1, hidden_detail="Cracked left arm")
        cur.execute("INSERT INTO lost_found_claims (item_id, claimant_id, details, status, created_at) VALUES (%s,%s,%s,'pending',%s)",
                    (c, res[1], "They are mine. Black frame, the left arm is cracked and taped.", ago(1)))
        cur.execute("INSERT INTO lost_found_claims (item_id, claimant_id, details, status, created_at) VALUES (%s,%s,%s,'pending',%s)",
                    (c, res[2], "I lost glasses near Gate 1 yesterday.", ago(0, 5)))
        item(res[3], "found", "Gray backpack", "School bag with notebooks.", "Bus stop", "released", sec2, days=8,
             received_by=sec2, received_at=ago(8), handled_by=sec2, released_by=sec2, released_to="Carlo Mendoza",
             id_checked="Student ID", verification_notes="ID matches. Described the notebook cover correctly.",
             released_at=ago(6))
        item(res[1], "found", "Scooter helmet", "Two people say it is theirs.", "Phase 1 entrance", "claimed", sec1, days=2,
             received_by=sec1, received_at=ago(2), handled_by=sec1, referred=1)

    # announcements, notices and an activity with acknowledgements and RSVPs
    cur.execute("SELECT COUNT(*) AS n FROM announcements WHERE title LIKE '[DEMO]%%'")
    if not cur.fetchone()["n"]:
        def post(kind, title, body, **kw):
            cols = dict(author_id=sub, kind=kind, title=f"[DEMO] {title}", body=body, published=1, created_at=ago(kw.pop("days", 1)))
            cols.update(kw)
            cur.execute(f"INSERT INTO announcements ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))})", list(cols.values()))
            return cur.lastrowid
        a1 = post("alert", "Water interruption tomorrow", "No water from 8 AM to 3 PM while the main pipe is repaired. Please store water.",
                  requires_ack=1, pinned=1, expires_on=date.today() + timedelta(days=3))
        a2 = post("notice", "Garbage collection schedule", "Collection moves to Tuesday and Friday starting next week.", days=4)
        a3 = post("activity", "Community clean-up drive", "Bring gloves and a sack. Snacks will be provided.",
                  event_date=date.today() + timedelta(days=5), event_time="07:00:00", venue="Subdivision clubhouse",
                  rsvp_enabled=1, days=2)
        for u in res[:3]:
            cur.execute("INSERT INTO announcement_acks (announcement_id, user_id) VALUES (%s,%s)", (a1, u))
        for u, r in zip(res[:4], ["going", "going", "interested", "going"]):
            cur.execute("INSERT INTO announcement_rsvps (announcement_id, user_id, response) VALUES (%s,%s,%s)", (a3, u, r))

    # theft reports
    cur.execute("SELECT COUNT(*) AS n FROM theft_reports WHERE description LIKE '[DEMO]%%'")
    if not cur.fetchone()["n"]:
        for who, items, desc, status, asg, ref in [
                (res[0], "Motorcycle helmet and lock", "Taken from the porch overnight.", "open", sec1, None),
                (res[1], "Potted plants", "Three plants gone from the front gate.", "investigating", sec1, None),
                (res[3], "Bicycle", "Left outside the clubhouse for an hour.", "referred", sec2, "Barangay blotter 2026-114"),
                (res[2], "Package", "Parcel delivered and then missing.", "resolved", sec2, None)]:
            cur.execute("INSERT INTO theft_reports (resident_id, assigned_to, stolen_items, description, location, latitude, longitude, "
                        "occurred_at, status, police_ref, outcome, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (who, asg, items, f"[DEMO] {desc}", random.choice(PLACES),
                         round(lat0 + random.uniform(-0.002, 0.002), 6), round(lng0 + random.uniform(-0.003, 0.003), 6),
                         ago(2), status, ref, "Returned to the resident." if status == "resolved" else None, ago(2)))
            tid = cur.lastrowid
            cur.execute("INSERT INTO theft_history (report_id, actor_id, text, internal, created_at) VALUES (%s,%s,%s,0,%s)",
                        (tid, who, "Report filed", ago(2)))
            if status != "open":
                cur.execute("INSERT INTO theft_history (report_id, actor_id, text, internal, created_at) VALUES (%s,%s,%s,1,%s)",
                            (tid, asg, "Checked the nearest CCTV. Nothing clear yet.", ago(1)))

    # visitor log: expected today, inside now, already left
    cur.execute("SELECT COUNT(*) AS n FROM visitors WHERE notes LIKE '[DEMO]%%'")
    if not cur.fetchone()["n"]:
        for host, name, size, purpose, plate, status, pre in [
                (res[0], "Rico Salazar", 2, "Family visit", "ABC 1234", "expected", 1),
                (res[1], "LBC delivery", 1, "Parcel delivery", "NBD 5521", "expected", 1),
                (res[2], "Grace Tan", 1, "Tutoring", None, "inside", 0),
                (res[3], "Plumber (Mang Jose)", 1, "Repair", "RXT 998", "inside", 1),
                (res[4], "Lola Imelda", 3, "Family visit", None, "left", 1),
                (res[0], "Cable technician", 1, "Internet install", "DAA 8812", "left", 0)]:
            tin = ago(0, 2) if status in ("inside", "left") else None
            cur.execute("INSERT INTO visitors (host_id, visitor_name, party_size, purpose, vehicle_plate, expected_date, status, "
                        "time_in, time_out, pre_registered, created_by, logged_in_by, notes) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (host, name, size, purpose, plate, date.today() if pre else None, status, tin,
                         ago(0, 1) if status == "left" else None, pre, host if pre else sec1,
                         sec1 if tin else None, "[DEMO] sample visitor"))

    # a few notifications so the bell is not empty
    for who, msg, link in [(res[0], "Welcome to Report IT. This is a demo account.", "/"),
                           (sub, "3 new sign-ups are waiting for review.", "/subdivision/residents"),
                           (sec1, "A resident will bring in 'Toyota car key'.", "/security/found?view=turnover"),
                           (mt1, "New report assigned to you.", "/maintenance/tasks")]:
        cur.execute("INSERT INTO notifications (user_id, message, link) SELECT %s,%s,%s FROM DUAL WHERE NOT EXISTS "
                    "(SELECT 1 FROM notifications WHERE user_id=%s AND message=%s)", (who, msg, link, who, msg))
    return uid


def clean_all(cur):
    cur.execute("SELECT id FROM users WHERE username LIKE 'demo.%%'")
    ids = [r["id"] for r in cur.fetchall()]
    if ids:
        marks = ",".join(["%s"] * len(ids))
        for sql in (
            f"DELETE FROM lost_found_claims WHERE claimant_id IN ({marks})",
            f"DELETE FROM lost_found WHERE reported_by IN ({marks})",
            f"UPDATE lost_found SET handled_by=NULL WHERE handled_by IN ({marks})",
            f"UPDATE lost_found SET assigned_to=NULL WHERE assigned_to IN ({marks})",
            f"DELETE FROM announcements WHERE author_id IN ({marks})",
            f"DELETE FROM theft_reports WHERE resident_id IN ({marks})",
            f"DELETE FROM visitors WHERE created_by IN ({marks}) OR host_id IN ({marks})",
            f"DELETE FROM maintenance_requests WHERE resident_id IN ({marks})",
            f"UPDATE maintenance_requests SET assigned_to=NULL WHERE assigned_to IN ({marks})",
            f"DELETE FROM users WHERE id IN ({marks})"):
            n = 2 if sql.count(marks) == 2 else 1
            cur.execute(sql, ids * n)
        print(f"Removed {len(ids)} demo account(s) and everything they owned.")
    cur.execute("DELETE FROM resident_masterlist WHERE note LIKE '[DEMO]%%'")
    cur.execute("DELETE FROM maintenance_requests WHERE description LIKE '[DEMO]%%'")
    print(f"Removed {cur.rowcount} other demo report(s).")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--maintenance", help="username of the maintenance staff to load up")
    ap.add_argument("--count", type=int, default=40)
    ap.add_argument("--spread", action="store_true", help="spread across all maintenance staff by workload")
    ap.add_argument("--all", action="store_true", help="create demo accounts for every role and sample data for every module")
    ap.add_argument("--clean", action="store_true", help="delete demo accounts and demo data")
    a = ap.parse_args()

    conn = get_conn()
    cur = conn.cursor()
    if a.clean:
        clean_all(cur)
        conn.commit()
        return
    if a.all:
        uid = seed_all(cur)
        conn.commit()
        print(f"Demo data ready. Sign in with any of these (password {DEMO_PASSWORD}):")
        for username, name, role, status, *_ in ACCOUNTS:
            print(f"  {username:<18} {role:<12} {status:<9} {name}")
        print("Remove everything later with:  py seed_demo.py --clean")
        return

    cur.execute("SELECT id, full_name FROM users WHERE role='resident' AND status='active' ORDER BY id")
    residents = cur.fetchall()
    if not residents:
        sys.exit("Create and activate at least one resident account first (it will be used as the reporter).")
    if a.spread:
        cur.execute("SELECT id, full_name FROM users WHERE role='maintenance' AND status='active'")
        staff = cur.fetchall()
    else:
        if not a.maintenance:
            sys.exit("Give --maintenance USERNAME, or use --spread.")
        cur.execute("SELECT id, full_name FROM users WHERE username=%s AND role='maintenance' AND status='active'",
                    (a.maintenance.lower(),))
        staff = cur.fetchall()
    if not staff:
        sys.exit("No matching active maintenance account.")

    cur.execute("SELECT value FROM settings WHERE key_name IN ('map_lat','map_lng') ORDER BY key_name")
    vals = [float(r["value"]) for r in cur.fetchall()] or [10.2447, 123.7964]
    lat0, lng0 = (vals + [10.2447, 123.7964])[:2]
    loads = {s["id"]: 0 for s in staff}
    random.seed()
    for i in range(a.count):
        who = min(staff, key=lambda s: loads[s["id"]]) if a.spread else staff[0]
        loads[who["id"]] += 1
        cat = random.choice(CATEGORIES)
        sev = random.choices(["low", "medium", "high"], weights=[3, 5, 2])[0]
        status = random.choice(STATUS_MIX)
        filed = date.today() - timedelta(days=random.randint(0, 20))
        due = filed + timedelta(days=DUE_DAYS[sev])
        reporter = random.choice(residents)
        cur.execute(
            "INSERT INTO maintenance_requests (resident_id, category, severity, priority, location, latitude, longitude, "
            "description, status, assigned_to, assigned_at, auto_assigned, due_date, reviewed_at, created_at, completed_at, "
            "work_notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s,%s,%s,%s)",
            (reporter["id"], cat, sev, SEVERITY_TO_PRIORITY[sev], random.choice(PLACES),
             round(lat0 + random.uniform(-0.0025, 0.0025), 6), round(lng0 + random.uniform(-0.0038, 0.0038), 6),
             f"[DEMO] {PROBLEMS.get(cat, 'Needs fixing.')}", status, who["id"], filed, due, filed, filed,
             filed + timedelta(days=2) if status == "completed" else None,
             "Fixed during the demo." if status == "completed" else None))
        rid = cur.lastrowid
        cur.execute("INSERT INTO report_history (request_id, actor_id, text, created_at) VALUES (%s,NULL,%s,%s)",
                    (rid, f"Demo report assigned to {who['full_name']}", filed))
    conn.commit()
    for s in staff:
        if loads[s["id"]]:
            print(f"{s['full_name']}: {loads[s['id']]} demo report(s)")
    print("Done. Log in as that maintenance account and open My tasks. Remove them later with:  py seed_demo.py --clean")


if __name__ == "__main__":
    main()
