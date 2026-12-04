"""Visitor log (professor's review: "ibalik ang visitor log").

  Resident pre-registers an expected visitor  -> status 'expected' (shows on the guard's "Expected today" list)
  Guard lets them in (or logs a walk-in)       -> 'inside', time_in recorded, the host resident is notified
  Guard logs them out                          -> 'left', time_out recorded
  Resident cancels                             -> 'cancelled'
An 'expected' visitor whose date has passed is shown as "Didn't arrive"; no background job is needed.
This is a gate record with time in/out only. Nothing tracks where visitors go inside the subdivision."""
import re
from datetime import date, timedelta

from flask import abort, flash, g, redirect, render_template, request, url_for

from common import LIST_LIMIT, arg, audit, date_arg, execute, execute_count, like, login_required, notify, query, safe_back

PLATE = re.compile(r"[A-Z0-9 -]{2,12}")


def visitor_fields(form):
    f = {k: (form.get(k, "") or "").strip() for k in ("visitor_name", "purpose", "vehicle_plate", "notes", "party_size")}
    f["visitor_name"] = " ".join(f["visitor_name"].split())[:120]
    f["purpose"] = f["purpose"][:160]
    f["notes"] = f["notes"][:300]
    f["vehicle_plate"] = f["vehicle_plate"].upper()[:20]
    try:
        f["party_size"] = max(1, min(30, int(f["party_size"] or 1)))
    except ValueError:
        f["party_size"] = 1
    if len(f["visitor_name"]) < 2:
        return f, "Enter the visitor's name."
    if f["vehicle_plate"] and not PLATE.fullmatch(f["vehicle_plate"]):
        return f, "The plate number can only have letters, numbers, spaces and dashes."
    return f, None


def display_status(v):
    if v["status"] == "expected" and v.get("expected_date") and v["expected_date"] < date.today():
        return "no_show"
    return v["status"]


def register(app):
    app.jinja_env.globals["visitor_status"] = display_status

    # ---------- resident ----------
    @app.route("/resident/visitors")
    @login_required("resident")
    def resident_visitors():
        me = g.user["id"]
        upcoming = query("SELECT * FROM visitors WHERE host_id=%s AND status IN ('expected','inside') "
                         "AND (status='inside' OR expected_date >= CURDATE()) ORDER BY status='inside' DESC, expected_date",
                         (me,))
        history = query("SELECT * FROM visitors WHERE host_id=%s AND NOT (status IN ('expected','inside') "
                        "AND (status='inside' OR expected_date >= CURDATE())) ORDER BY COALESCE(time_in, created_at) DESC "
                        "LIMIT 30", (me,))
        return render_template("resident/visitors.html", upcoming=upcoming, history=history,
                               today=date.today().isoformat(), max_day=(date.today() + timedelta(days=30)).isoformat())

    @app.route("/resident/visitors/new", methods=["POST"])
    @login_required("resident")
    def resident_visitor_new():
        f, error = visitor_fields(request.form)
        day = request.form.get("expected_date", "")
        try:
            expected = date.fromisoformat(day)
        except ValueError:
            expected = None
        if not error and (not expected or expected < date.today() or expected > date.today() + timedelta(days=30)):
            error = "Choose a date from today up to 30 days ahead."
        if error:
            flash(error, "error")
            return redirect(url_for("resident_visitors"))
        vid = execute("INSERT INTO visitors (host_id, visitor_name, party_size, purpose, vehicle_plate, expected_date, "
                      "status, pre_registered, created_by, notes) VALUES (%s,%s,%s,%s,%s,%s,'expected',1,%s,%s)",
                      (g.user["id"], f["visitor_name"], f["party_size"], f["purpose"] or None, f["vehicle_plate"] or None,
                       expected, g.user["id"], f["notes"] or None))
        audit("visitor.preregister", f"#{vid} {f['visitor_name']} on {expected}")
        flash(f"{f['visitor_name']} is on the guardhouse list for {expected.strftime('%b %d')}. "
              "You'll be notified when they arrive.", "success")
        return redirect(url_for("resident_visitors"))

    @app.route("/resident/visitors/<int:visit_id>/cancel", methods=["POST"])
    @login_required("resident")
    def resident_visitor_cancel(visit_id):
        n = execute_count("UPDATE visitors SET status='cancelled' WHERE id=%s AND host_id=%s AND status='expected'",
                          (visit_id, g.user["id"]))
        flash("Cancelled. The guardhouse won't expect them." if n else "That visit can't be cancelled any more.",
              "success" if n else "info")
        return redirect(url_for("resident_visitors"))

    # ---------- security desk ----------
    @app.route("/security/visitors")
    @login_required("security")
    def security_visitors():
        view = arg("view", ("expected", "inside", "log"), "expected")
        search = arg("q")
        d1, d2 = date_arg("from"), date_arg("to")
        base = ("SELECT v.*, h.full_name AS host, h.address AS host_address, gi.full_name AS in_by, go.full_name AS out_by "
                "FROM visitors v LEFT JOIN users h ON h.id=v.host_id LEFT JOIN users gi ON gi.id=v.logged_in_by "
                "LEFT JOIN users go ON go.id=v.logged_out_by WHERE 1=1")
        args = []
        if view == "expected":
            base += " AND v.status='expected' AND v.expected_date = CURDATE()"
        elif view == "inside":
            base += " AND v.status='inside'"
        else:
            if d1:
                base += " AND DATE(COALESCE(v.time_in, v.expected_date, v.created_at)) >= %s"; args.append(d1)
            if d2:
                base += " AND DATE(COALESCE(v.time_in, v.expected_date, v.created_at)) <= %s"; args.append(d2)
        if search:
            base += (" AND (v.visitor_name LIKE %s OR v.vehicle_plate LIKE %s OR h.full_name LIKE %s OR h.address LIKE %s "
                     "OR v.host_label LIKE %s)"); args += [like(search)] * 5
        order = {"expected": "v.visitor_name", "inside": "v.time_in"}.get(view, "COALESCE(v.time_in, v.created_at) DESC")
        rows = query(f"{base} ORDER BY {order} LIMIT {LIST_LIMIT}", args)
        counts = dict(
            expected=query("SELECT COUNT(*) AS n FROM visitors WHERE status='expected' AND expected_date=CURDATE()", one=True)["n"],
            inside=query("SELECT COUNT(*) AS n FROM visitors WHERE status='inside'", one=True)["n"])
        hosts = query("SELECT id, full_name, address FROM users WHERE role='resident' AND status='active' "
                      "ORDER BY address, full_name")
        return render_template("security/visitors.html", rows=rows, view=view, q=search, d1=d1, d2=d2, counts=counts,
                               hosts=hosts)

    @app.route("/security/visitors/walk-in", methods=["POST"])
    @login_required("security")
    def security_visitor_walkin():
        f, error = visitor_fields(request.form)
        host_raw = request.form.get("host_id", "")
        host_label = request.form.get("host_label", "").strip()[:160]
        host = None
        if host_raw.isdigit():
            host = query("SELECT id, full_name FROM users WHERE id=%s AND role='resident' AND status='active'",
                         (host_raw,), one=True)
        if not error and not host and len(host_label) < 3:
            error = "Choose the resident being visited, or say where they're going (e.g. clubhouse, delivery)."
        if error:
            flash(error, "error")
            return redirect(url_for("security_visitors", view="inside"))
        vid = execute("INSERT INTO visitors (host_id, host_label, visitor_name, party_size, purpose, vehicle_plate, status, "
                      "time_in, created_by, logged_in_by, notes) VALUES (%s,%s,%s,%s,%s,%s,'inside',NOW(),%s,%s,%s)",
                      (host["id"] if host else None, None if host else host_label, f["visitor_name"], f["party_size"],
                       f["purpose"] or None, f["vehicle_plate"] or None, g.user["id"], g.user["id"], f["notes"] or None))
        if host:
            notify(host["id"], f"Your visitor {f['visitor_name']} arrived at the gate.", "/resident/visitors")
        audit("visitor.walk_in", f"#{vid} {f['visitor_name']} -> {host['full_name'] if host else host_label}")
        flash(f"{f['visitor_name']} logged in." + (f" {host['full_name']} was notified." if host else ""), "success")
        return redirect(url_for("security_visitors", view="inside"))

    @app.route("/security/visitors/<int:visit_id>/arrive", methods=["POST"])
    @login_required("security")
    def security_visitor_arrive(visit_id):
        v = query("SELECT * FROM visitors WHERE id=%s AND status='expected'", (visit_id,), one=True)
        if not v:
            flash("That visitor isn't on the expected list any more.", "info")
            return redirect(safe_back("security_visitors"))
        plate = request.form.get("vehicle_plate", "").strip().upper()[:20] or v["vehicle_plate"]
        execute("UPDATE visitors SET status='inside', time_in=NOW(), logged_in_by=%s, vehicle_plate=%s WHERE id=%s",
                (g.user["id"], plate, visit_id))
        if v["host_id"]:
            notify(v["host_id"], f"Your visitor {v['visitor_name']} arrived at the gate.", "/resident/visitors")
        audit("visitor.arrive", f"#{visit_id} {v['visitor_name']}")
        flash(f"{v['visitor_name']} is in. The resident was notified.", "success")
        return redirect(safe_back("security_visitors"))

    @app.route("/security/visitors/<int:visit_id>/leave", methods=["POST"])
    @login_required("security")
    def security_visitor_leave(visit_id):
        v = query("SELECT visitor_name FROM visitors WHERE id=%s AND status='inside'", (visit_id,), one=True)
        if v:
            execute("UPDATE visitors SET status='left', time_out=NOW(), logged_out_by=%s WHERE id=%s", (g.user["id"], visit_id))
            audit("visitor.leave", f"#{visit_id} {v['visitor_name']}")
            flash(f"{v['visitor_name']} logged out.", "success")
        return redirect(safe_back("security_visitors"))

    # ---------- subdivision office: read-only log ----------
    @app.route("/subdivision/visitors")
    @login_required("subadmin")
    def sub_visitors():
        search, d1, d2 = arg("q"), date_arg("from"), date_arg("to")
        sql = ("SELECT v.*, h.full_name AS host, h.address AS host_address, gi.full_name AS in_by FROM visitors v "
               "LEFT JOIN users h ON h.id=v.host_id LEFT JOIN users gi ON gi.id=v.logged_in_by WHERE v.status<>'cancelled'")
        args = []
        if d1:
            sql += " AND DATE(COALESCE(v.time_in, v.expected_date, v.created_at)) >= %s"; args.append(d1)
        if d2:
            sql += " AND DATE(COALESCE(v.time_in, v.expected_date, v.created_at)) <= %s"; args.append(d2)
        if search:
            sql += " AND (v.visitor_name LIKE %s OR v.vehicle_plate LIKE %s OR h.full_name LIKE %s OR v.host_label LIKE %s)"
            args += [like(search)] * 4
        rows = query(sql + f" ORDER BY COALESCE(v.time_in, v.created_at) DESC LIMIT {LIST_LIMIT}", args)
        today = query("SELECT COUNT(*) AS n FROM visitors WHERE DATE(time_in)=CURDATE()", one=True)["n"]
        inside = query("SELECT COUNT(*) AS n FROM visitors WHERE status='inside'", one=True)["n"]
        return render_template("subdivision/visitors.html", rows=rows, q=search, d1=d1, d2=d2, today=today, inside=inside)

