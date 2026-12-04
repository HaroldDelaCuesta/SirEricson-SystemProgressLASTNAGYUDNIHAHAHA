"""Demo data for testing (professor's review: "try many reports on one maintenance personnel").

    py seed_demo.py --maintenance mario --count 40        # 40 reports assigned to the maintenance user "mario"
    py seed_demo.py --count 30 --spread                    # 30 reports spread across all maintenance staff by workload
    py seed_demo.py --clean                                # remove everything this script created

Every demo report starts with "[DEMO]" so it is easy to spot and to remove. It needs at least one active resident
(used as the reporter) and the maintenance user to exist. Never run this on the real, live database."""
import argparse
import random
import sys
from datetime import date, timedelta

from common import CATEGORIES, DUE_DAYS, SEVERITY_TO_PRIORITY, get_conn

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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--maintenance", help="username of the maintenance staff to load up")
    ap.add_argument("--count", type=int, default=40)
    ap.add_argument("--spread", action="store_true", help="spread across all maintenance staff by workload")
    ap.add_argument("--clean", action="store_true", help="delete demo reports")
    a = ap.parse_args()

    conn = get_conn()
    cur = conn.cursor()
    if a.clean:
        cur.execute("DELETE FROM maintenance_requests WHERE description LIKE '[DEMO]%%'")
        print(f"Removed {cur.rowcount} demo report(s).")
        conn.commit()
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
