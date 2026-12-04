"""Subdivision administrator: reports, assignments, announcements, lost & found, summary."""
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import abort, flash, g, redirect, render_template, request, url_for

from common import (ANN_KINDS, APP_NAME, CATEGORIES, LIST_LIMIT, LIVE_ANN, PRIORITIES, PRIORITY_ORDER, REPORT_STATUSES,
                    CANCEL_REASONS, SEVERITIES, STAGES, notify_followers, arg, audit, date_arg, execute, execute_count,
                    get_setting, history_for, like, lf_history, lf_log, log_event, login_required, map_config,
                    nearby_reports, notify, notify_all_active, notify_role, parse_date, photos_for, query,
                    refresh_item_status, report_stage, safe_back)


def get_pdf_builder():
    """PDF export needs the optional 'reportlab' package."""
    try:
        from pdf import build_pdf
        return build_pdf
    except ImportError:
        return None


def site_name():
    return get_setting("site_name", APP_NAME)


def day(value):
    return value.strftime("%b %d, %Y") if value else ""


def register(app):
    # ---------- dashboard ----------
    @app.route("/subdivision")
    @login_required("subadmin")
    def sub_dashboard():
        def count(sql):
            return query(sql, one=True)["n"]

        stats = dict(
            total=count("SELECT COUNT(*) AS n FROM maintenance_requests"),
            new=count("SELECT COUNT(*) AS n FROM maintenance_requests WHERE status='pending' AND reviewed_at IS NULL"),
            unassigned=count("SELECT COUNT(*) AS n FROM maintenance_requests WHERE assigned_to IS NULL AND status='pending'"),
            residents=count("SELECT COUNT(*) AS n FROM users WHERE role='resident' AND status='pending'"),
            referred=count("SELECT COUNT(*) AS n FROM lost_found WHERE referred=1 AND status='claimed'"),
            in_progress=count("SELECT COUNT(*) AS n FROM maintenance_requests WHERE status='in_progress'"),
            to_verify=count("SELECT COUNT(*) AS n FROM maintenance_requests WHERE status='completed' AND verified=0"),
            overdue=count("SELECT COUNT(*) AS n FROM maintenance_requests WHERE due_date < CURDATE() AND status NOT IN ('completed','cancelled')"),
            reopened=count("SELECT COUNT(*) AS n FROM maintenance_requests WHERE resident_response='reopened' AND status NOT IN ('completed','cancelled')"),
            announcements=count(f"SELECT COUNT(*) AS n FROM announcements a WHERE {LIVE_ANN}"),
            lost_open=count("SELECT COUNT(*) AS n FROM lost_found WHERE status IN ('open','claimed')"),
            serious=count("SELECT COUNT(*) AS n FROM maintenance_requests WHERE severity='high' AND status='pending' "
                          "AND assigned_to IS NULL"),
            drafts=count("SELECT COUNT(*) AS n FROM announcements WHERE published=0"),
            residents_active=count("SELECT COUNT(*) AS n FROM users WHERE role='resident' AND status='active'"),
            theft_open=count("SELECT COUNT(*) AS n FROM theft_reports WHERE status IN ('open','investigating','referred')"),
            visitors_today=count("SELECT COUNT(*) AS n FROM visitors WHERE DATE(time_in)=CURDATE()"),
        )
        base = ("SELECT m.id, m.category, m.priority, m.severity, m.location, m.created_at, m.due_date, m.reviewed_at, "
                "u.full_name AS resident, a.full_name AS assignee "
                "FROM maintenance_requests m JOIN users u ON u.id=m.resident_id "
                "LEFT JOIN users a ON a.id=m.assigned_to ")
        unassigned = query(base + "WHERE m.assigned_to IS NULL AND m.status='pending' "
                           f"ORDER BY m.reviewed_at IS NOT NULL, FIELD(m.severity,'high','medium','low'), {PRIORITY_ORDER}, "
                           "m.created_at LIMIT 8")
        to_verify = query(base + "WHERE m.status='completed' AND m.verified=0 ORDER BY m.completed_at LIMIT 6")
        upcoming = query(f"SELECT a.id, a.title, a.event_date, a.event_time, a.venue, "
                         "(SELECT COUNT(*) FROM announcement_rsvps r WHERE r.announcement_id=a.id AND r.response='going') AS n_going "
                         f"FROM announcements a WHERE {LIVE_ANN} AND a.kind='activity' AND a.event_date >= CURDATE() "
                         "ORDER BY a.event_date LIMIT 4")
        by_category = query("SELECT category, COUNT(*) AS n, SUM(status='completed') AS done "
                            "FROM maintenance_requests GROUP BY category ORDER BY n DESC LIMIT 8")
        return render_template("subdivision/dashboard.html", stats=stats, unassigned=unassigned,
                               to_verify=to_verify, by_category=by_category, upcoming=upcoming)

    # ---------- reports ----------
    def report_filters():
        return dict(q=arg("q"), status=arg("status", REPORT_STATUSES), priority=arg("priority", PRIORITIES),
                    category=arg("category"), severity=arg("severity", SEVERITIES),
                    view=arg("view", ("new", "unassigned", "to_verify", "overdue", "reopened")),
                    d1=date_arg("from"), d2=date_arg("to"))

    def report_rows(f):
        sql = ("SELECT m.*, u.full_name AS resident, u.address, a.full_name AS assignee, "
               "(m.due_date < CURDATE() AND m.status NOT IN ('completed','cancelled')) AS overdue, (SELECT COUNT(*) FROM report_followers f WHERE f.request_id=m.id) AS followers "
               "FROM maintenance_requests m JOIN users u ON u.id=m.resident_id "
               "LEFT JOIN users a ON a.id=m.assigned_to WHERE 1=1")
        args = []
        if f["q"]:
            sql += (" AND (m.description LIKE %s OR m.category LIKE %s OR m.location LIKE %s OR "
                    "u.full_name LIKE %s OR u.address LIKE %s OR CAST(m.id AS CHAR)=%s)")
            args += [like(f["q"])] * 5 + [f["q"]]
        if f["status"]:
            sql += " AND m.status=%s"; args.append(f["status"])
        if f["priority"]:
            sql += " AND m.priority=%s"; args.append(f["priority"])
        if f["category"]:
            sql += " AND m.category=%s"; args.append(f["category"])
        if f["severity"]:
            sql += " AND m.severity=%s"; args.append(f["severity"])
        if f["d1"]:
            sql += " AND m.created_at >= %s"; args.append(f["d1"])
        if f["d2"]:
            sql += " AND m.created_at < %s + INTERVAL 1 DAY"; args.append(f["d2"])
        sql += {"new": " AND m.status='pending' AND m.reviewed_at IS NULL",
                "unassigned": " AND m.assigned_to IS NULL AND m.status='pending'",
                "to_verify": " AND m.status='completed' AND m.verified=0",
                "overdue": " AND m.due_date < CURDATE() AND m.status NOT IN ('completed','cancelled')",
                "reopened": " AND m.resident_response='reopened' AND m.status NOT IN ('completed','cancelled')"}.get(f["view"], "")
        sql += f" ORDER BY {PRIORITY_ORDER}, m.due_date IS NULL, m.due_date, m.created_at DESC LIMIT {LIST_LIMIT}"
        return query(sql, args)

    @app.route("/subdivision/reports")
    @login_required("subadmin")
    def sub_reports():
        f = report_filters()
        rows = report_rows(f)
        if arg("format") == "pdf":
            build_pdf = get_pdf_builder()
            if build_pdf is None:
                flash("PDF download needs the reportlab package. Run: py -m pip install reportlab", "error")
                return redirect(request.path)
            audit("export.pdf", "reports list")
            data = [[r["id"], day(r["created_at"]), r["resident"], r["category"], r["priority"],
                     r["status"].replace("_", " "), r["assignee"] or "Unassigned", day(r["due_date"])] for r in rows]
            return build_pdf("Resident reports", f"{len(rows)} report(s) matching the current filters",
                             [dict(heading="Reports", headers=["#", "Filed", "Resident", "Category", "Priority",
                                                               "Status", "Assigned to", "Due"],
                                   rows=data, widths=[.05, .13, .18, .16, .09, .11, .17, .11])],
                             "reports.pdf", site_name(), wide=True)
        staff = query("SELECT id, full_name FROM users WHERE role='maintenance' AND status='active' ORDER BY full_name")
        cats = [(c, c) for c in sorted({*CATEGORIES, *[r["category"] for r in query(
            "SELECT DISTINCT category FROM maintenance_requests")]})]
        return render_template("subdivision/reports.html", rows=rows, staff=staff, cats=cats, f=f,
                               priorities=PRIORITIES, statuses=REPORT_STATUSES, categories=CATEGORIES)

    @app.route("/subdivision/reports/map")
    @login_required("subadmin")
    def sub_reports_map():
        """Open problems on the subdivision map (pins are problem locations, not people)."""
        rows = query("SELECT m.id, m.category, m.status, m.severity, m.priority, m.location, m.latitude, m.longitude, "
                     "m.assigned_to, m.reviewed_at, m.resident_response, m.created_at FROM maintenance_requests m "
                     "WHERE m.latitude IS NOT NULL AND m.status IN ('pending','in_progress') "
                     f"ORDER BY {PRIORITY_ORDER} LIMIT {LIST_LIMIT}")
        pins = [dict(lat=float(r["latitude"]), lng=float(r["longitude"]), sev=r["severity"],
                     label=f"#{r['id']} {r['category']} · {STAGES[report_stage(r)]}",
                     url=url_for("sub_report_detail", report_id=r["id"])) for r in rows]
        unpinned = query("SELECT COUNT(*) AS n FROM maintenance_requests WHERE latitude IS NULL "
                         "AND status IN ('pending','in_progress')", one=True)["n"]
        return render_template("subdivision/reports_map.html", rows=rows, pins=pins, unpinned=unpinned, map=map_config())

    @app.route("/subdivision/reports/<int:report_id>")
    @login_required("subadmin")
    def sub_report_detail(report_id):
        r = query("SELECT m.*, u.full_name AS resident, u.address, u.phone, a.full_name AS assignee, "
                  "(m.due_date < CURDATE() AND m.status NOT IN ('completed','cancelled')) AS overdue, (SELECT COUNT(*) FROM report_followers f WHERE f.request_id=m.id) AS followers "
                  "FROM maintenance_requests m JOIN users u ON u.id=m.resident_id "
                  "LEFT JOIN users a ON a.id=m.assigned_to WHERE m.id=%s", (report_id,), one=True)
        if not r:
            abort(404)
        staff = query("SELECT u.id, u.full_name, (SELECT COUNT(*) FROM maintenance_requests t WHERE t.assigned_to=u.id "
                      "AND t.status IN ('pending','in_progress')) AS load_n FROM users u "
                      "WHERE u.role='maintenance' AND u.status='active' ORDER BY u.full_name")
        nearby = nearby_reports(r["latitude"], r["longitude"], None, report_id, radius=150) if r["latitude"] is not None else []
        return render_template("subdivision/report_detail.html", r=r, photos=photos_for(report_id),
                               history=history_for(report_id), staff=staff, priorities=PRIORITIES,
                               nearby=nearby, map=map_config(), categories=CATEGORIES)

    @app.route("/subdivision/reports/<int:report_id>/review", methods=["POST"])
    @login_required("subadmin")
    def sub_review(report_id):
        """'We've seen it': tells the resident a person looked at the report, even before anyone is assigned."""
        r = query("SELECT resident_id, reviewed_at, status FROM maintenance_requests WHERE id=%s", (report_id,), one=True)
        if not r:
            abort(404)
        if r["status"] != "pending" or r["reviewed_at"]:
            flash(f"Report #{report_id} was already reviewed.", "info")
        else:
            note = request.form.get("note", "").strip()[:300]
            execute("UPDATE maintenance_requests SET reviewed_at=NOW(), reviewed_by=%s WHERE id=%s", (g.user["id"], report_id))
            log_event(report_id, "Reviewed by the subdivision office" + (f": {note}" if note else ""))
            notify(r["resident_id"], f"Your report #{report_id} was reviewed by the subdivision office."
                   + (f" {note}" if note else ""), f"/resident/reports/{report_id}")
            notify_followers(report_id, f"Report #{report_id}, which you follow, was reviewed by the office.")
            audit("report.review", f"#{report_id}")
            flash(f"Report #{report_id} marked as reviewed. The resident was told.", "success")
        return redirect(safe_back("sub_reports"))

    @app.route("/subdivision/reports/<int:report_id>/assign", methods=["POST"])
    @login_required("subadmin")
    def sub_assign(report_id):
        old = query("SELECT * FROM maintenance_requests WHERE id=%s", (report_id,), one=True)
        if not old:
            abort(404)
        if old["status"] in ("completed", "cancelled"):
            flash(f"Report #{report_id} is {old['status']}, so it can no longer be changed.", "error")
            return redirect(safe_back("sub_reports"))
        priority = request.form.get("priority", "normal")
        category = request.form.get("category", "").strip()[:60] or "Uncategorized"
        assignee = request.form.get("assigned_to", "")
        raw_due = request.form.get("due_date", "").strip()
        due = parse_date(raw_due)
        if priority not in PRIORITIES:
            abort(400, "Unknown priority.")
        if raw_due and not due:
            abort(400, "That due date isn't valid.")
        assignee_id, assignee_name = None, None
        if old["status"] == "in_progress":
            # Work has started, so the assigned person can't be swapped. They must return the task first.
            if request.form.get("assigned_to") not in (None, str(old["assigned_to"])):
                flash("Work on this report has already started, so the assigned staff member can't be changed. "
                      "Ask them to return the task first.", "error")
                return redirect(safe_back("sub_reports"))
            assignee_id, assignee = old["assigned_to"], ""
        if assignee:
            person = query("SELECT id, full_name FROM users WHERE id=%s AND role='maintenance' AND status='active'",
                           (assignee,), one=True)
            if not person:
                abort(400, "That person is not an active maintenance staff member.")
            assignee_id, assignee_name = person["id"], person["full_name"]

        execute("UPDATE maintenance_requests SET assigned_to=%s, priority=%s, category=%s, due_date=%s, "
                "auto_assigned=IF(assigned_to <=> %s, auto_assigned, 0), "
                "reviewed_at=COALESCE(reviewed_at, NOW()), reviewed_by=COALESCE(reviewed_by, %s) WHERE id=%s",
                (assignee_id, priority, category, due, assignee_id, g.user["id"], report_id))
        if not old["reviewed_at"]:
            log_event(report_id, "Reviewed by the subdivision office")
        link_staff, link_res = f"/maintenance/tasks/{report_id}", f"/resident/reports/{report_id}"
        if assignee_id != old["assigned_to"]:
            if assignee_id:
                execute("UPDATE maintenance_requests SET assigned_at=NOW() WHERE id=%s", (report_id,))
                log_event(report_id, f"Assigned to {assignee_name}")
                notify(assignee_id, f"New task #{report_id} ({category}), priority {priority}"
                                    + (f", due {due}" if due else ""), link_staff)
                notify(old["resident_id"], f"Your report #{report_id} was assigned to our maintenance team.", link_res)
                notify_followers(report_id, f"Report #{report_id}, which you follow, was assigned to maintenance.")
            else:
                log_event(report_id, "Unassigned")
        elif assignee_id and (due != (old["due_date"].isoformat() if old["due_date"] else None)):
            notify(assignee_id, f"Task #{report_id}: due date is now {due or 'not set'}", link_staff)
        if priority != old["priority"]:
            log_event(report_id, f"Priority set to {priority}")
        if category != old["category"]:
            log_event(report_id, f"Category changed to {category}")
        if due != (old["due_date"].isoformat() if old["due_date"] else None):
            log_event(report_id, f"Due date {'set to ' + due if due else 'cleared'}")
        audit("report.assign", f"#{report_id} to {assignee_name or 'nobody'}, {priority}, due {due or '-'}")
        flash(f"Report #{report_id} updated.", "success")
        return redirect(safe_back("sub_reports"))

    @app.route("/subdivision/reports/<int:report_id>/verify", methods=["POST"])
    @login_required("subadmin")
    def sub_verify(report_id):
        r = query("SELECT resident_id FROM maintenance_requests WHERE id=%s AND status='completed'",
                  (report_id,), one=True)
        if r:
            execute("UPDATE maintenance_requests SET verified=1 WHERE id=%s", (report_id,))
            log_event(report_id, "Repair verified by the subdivision office")
            notify(r["resident_id"], f"Report #{report_id}: the repair was verified by the subdivision office.",
                   f"/resident/reports/{report_id}")
            audit("report.verify", f"#{report_id}")
            flash(f"Report #{report_id} marked as verified.", "success")
        return redirect(safe_back("sub_reports"))

    @app.route("/subdivision/reports/<int:report_id>/cancel", methods=["POST"])
    @login_required("subadmin")
    def sub_cancel(report_id):
        """Cancel a report that hasn't been started (usually a duplicate) and tell the resident why."""
        r = query("SELECT * FROM maintenance_requests WHERE id=%s", (report_id,), one=True)
        if not r:
            abort(404)
        reason = request.form.get("reason", "")
        message = request.form.get("message", "").strip()[:500]
        dup = request.form.get("duplicate_of", "").strip().lstrip("#")
        back = redirect(safe_back("sub_reports"))
        if r["status"] != "pending":
            flash("Only a report that hasn't been started can be cancelled. If work began, ask maintenance to return the task first.", "error")
            return back
        if reason not in ("duplicate", "invalid", "other"):
            flash("Choose a reason.", "error")
            return back
        if len(message) < 5:
            flash("Write a short message for the resident (at least 5 characters).", "error")
            return back
        orig = None
        if reason == "duplicate":
            orig = query("SELECT id, resident_id FROM maintenance_requests WHERE id=%s AND id<>%s AND status<>'cancelled'",
                         (int(dup), report_id), one=True) if dup.isdigit() else None
            if not orig:
                flash("Enter the number of the original report this duplicates.", "error")
                return back
        execute("UPDATE maintenance_requests SET status='cancelled', cancel_reason=%s, cancel_message=%s, duplicate_of=%s, "
                "cancelled_by=%s, cancelled_at=NOW() WHERE id=%s",
                (reason, message, orig["id"] if orig else None, g.user["id"], report_id))
        log_event(report_id, f"Cancelled by the subdivision office ({CANCEL_REASONS[reason]}): {message}")
        text = f"Your report #{report_id} was cancelled: {message}"
        if orig:
            text += f" It duplicates report #{orig['id']}. You'll get updates on that one."
            if orig["resident_id"] != r["resident_id"]:   # keep the resident informed about the original
                execute("INSERT IGNORE INTO report_followers (request_id, user_id) VALUES (%s,%s)", (orig["id"], r["resident_id"]))
        notify(r["resident_id"], text[:255], f"/resident/reports/{report_id}")
        notify(r["assigned_to"], f"Task #{report_id} was cancelled: {message}"[:255], f"/maintenance/tasks/{report_id}")
        notify_followers(report_id, f"Report #{report_id}, which you follow, was cancelled: {message}"[:255])
        audit("report.cancel", f"#{report_id} ({reason}){' duplicate of #' + str(orig['id']) if orig else ''}")
        flash(f"Report #{report_id} cancelled. The resident was told why.", "success")
        return back

    # ---------- announcements: urgent alerts, notices, activities ----------
    def announcement_fields():
        """Read and check the post form. Returns (fields dict, error message or None)."""
        f = dict(
            kind=request.form.get("kind", "notice"),
            title=request.form.get("title", "").strip()[:160],
            body=request.form.get("body", "").strip()[:5000],
            event_date=parse_date(request.form.get("event_date", "")),
            event_time=request.form.get("event_time", "").strip() or None,
            venue=request.form.get("venue", "").strip()[:160] or None,
            expires_on=parse_date(request.form.get("expires_on", "")),
            published=1 if request.form.get("published") else 0,
            pinned=1 if request.form.get("pinned") else 0,
            requires_ack=1 if request.form.get("requires_ack") else 0,
            rsvp_enabled=1 if request.form.get("rsvp_enabled") else 0,
        )
        if f["kind"] not in ANN_KINDS:
            return f, "Choose a type of post."
        if not f["title"] or not f["body"]:
            return f, "Add a title and some text."
        if f["event_time"] and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", f["event_time"]):
            return f, "That time isn't valid."
        if f["kind"] == "activity":
            if not f["event_date"]:
                return f, "An activity needs a date."
        else:                                  # dates, venue and RSVPs only make sense for activities
            f.update(event_date=None, event_time=None, venue=None, rsvp_enabled=0)
        if f["kind"] == "alert" and not f["expires_on"]:
            f["expires_on"] = (date.today() + timedelta(days=3)).isoformat()   # alerts never linger forever
        if f["expires_on"] and f["expires_on"] < date.today().isoformat():
            return f, "The 'show until' date is already past."
        return f, None

    COLS = ("kind", "title", "body", "event_date", "event_time", "venue", "expires_on", "published", "pinned",
            "requires_ack", "rsvp_enabled")

    def announce(ann_id, f):
        """Notify people when a post goes live. Alerts reach every account; the rest reach residents."""
        label = ANN_KINDS[f["kind"]]
        link = f"/announcements#post-{ann_id}"
        if f["kind"] == "alert":
            notify_all_active(f"URGENT: {f['title']}", link)
        else:
            when = f" on {f['event_date']}" if f["kind"] == "activity" and f["event_date"] else ""
            notify_role("resident", f"New {label.lower()}: {f['title']}{when}"[:255], link)

    @app.route("/subdivision/announcements")
    @login_required("subadmin")
    def sub_announcements():
        search, kind = arg("q"), arg("kind", ANN_KINDS)
        state = arg("state", ("live", "draft", "expired", "pinned"))
        sql, args = ("SELECT a.*, u.full_name AS author, "
                     "(a.expires_on IS NOT NULL AND a.expires_on < CURDATE()) AS expired, "
                     "(a.kind='activity' AND a.event_date < CURDATE()) AS past, "
                     "(SELECT COUNT(*) FROM announcement_acks k WHERE k.announcement_id=a.id) AS n_ack, "
                     "(SELECT COUNT(*) FROM announcement_rsvps r WHERE r.announcement_id=a.id AND r.response='going') AS n_going, "
                     "(SELECT COUNT(*) FROM announcement_rsvps r WHERE r.announcement_id=a.id AND r.response='interested') AS n_interested "
                     "FROM announcements a JOIN users u ON u.id=a.author_id WHERE 1=1"), []
        if search:
            sql += " AND (a.title LIKE %s OR a.body LIKE %s)"; args += [like(search)] * 2
        if kind:
            sql += " AND a.kind=%s"; args.append(kind)
        sql += {"live": f" AND {LIVE_ANN}", "draft": " AND a.published=0",
                "expired": " AND a.expires_on < CURDATE()", "pinned": " AND a.pinned=1"}.get(state, "")
        sql += f" ORDER BY a.kind='alert' DESC, a.pinned DESC, a.created_at DESC LIMIT {LIST_LIMIT}"
        residents = query("SELECT COUNT(*) AS n FROM users WHERE role='resident' AND status='active'", one=True)["n"]
        compose = arg("compose", ANN_KINDS)
        return render_template("subdivision/announcements.html", rows=query(sql, args), q=search, kind=kind,
                               state=state, residents=residents, compose=compose, kinds=ANN_KINDS,
                               default_expiry=(date.today() + timedelta(days=3)).isoformat())

    @app.route("/subdivision/announcements/new", methods=["POST"])
    @login_required("subadmin")
    def sub_announcement_new():
        f, error = announcement_fields()
        if error:
            flash(error, "error")
            return redirect(url_for("sub_announcements", compose=f["kind"] if f["kind"] in ANN_KINDS else None))
        aid = execute(f"INSERT INTO announcements (author_id, {', '.join(COLS)}) VALUES (%s{', %s' * len(COLS)})",
                      (g.user["id"], *[f[c] for c in COLS]))
        audit("announcement.create", f"#{aid} {f['kind']}: {f['title']}")
        if f["published"]:
            announce(aid, f)
        flash(("Published. " + ("Every account was notified." if f["kind"] == "alert" else "Residents were notified."))
              if f["published"] else "Saved as a draft.", "success")
        return redirect(url_for("sub_announcements"))

    @app.route("/subdivision/announcements/<int:ann_id>")
    @login_required("subadmin")
    def sub_announcement_detail(ann_id):
        a = query("SELECT a.*, u.full_name AS author FROM announcements a JOIN users u ON u.id=a.author_id WHERE a.id=%s",
                  (ann_id,), one=True)
        if not a:
            abort(404)
        acks = query("SELECT u.full_name, u.role, k.created_at FROM announcement_acks k JOIN users u ON u.id=k.user_id "
                     "WHERE k.announcement_id=%s ORDER BY k.created_at", (ann_id,))
        rsvps = query("SELECT u.full_name, u.address, r.response, r.updated_at FROM announcement_rsvps r "
                      "JOIN users u ON u.id=r.user_id WHERE r.announcement_id=%s ORDER BY r.response, u.full_name", (ann_id,))
        residents = query("SELECT COUNT(*) AS n FROM users WHERE role='resident' AND status='active'", one=True)["n"]
        return render_template("subdivision/announcement_detail.html", a=a, acks=acks, rsvps=rsvps, residents=residents)

    @app.route("/subdivision/announcements/<int:ann_id>/edit", methods=["GET", "POST"])
    @login_required("subadmin")
    def sub_announcement_edit(ann_id):
        item = query("SELECT * FROM announcements WHERE id=%s", (ann_id,), one=True)
        if not item:
            abort(404)
        if request.method == "POST":
            f, error = announcement_fields()
            if error:
                flash(error, "error")
                item.update({k: v for k, v in f.items() if k in COLS})
            else:
                execute(f"UPDATE announcements SET {', '.join(c + '=%s' for c in COLS)} WHERE id=%s",
                        (*[f[c] for c in COLS], ann_id))
                audit("announcement.edit", f"#{ann_id} {f['title']}")
                if f["published"] and not item["published"]:
                    announce(ann_id, f)
                flash("Changes saved.", "success")
                return redirect(url_for("sub_announcements"))
        return render_template("subdivision/announcement_edit.html", a=item, kinds=ANN_KINDS)

    @app.route("/subdivision/announcements/<int:ann_id>/toggle", methods=["POST"])
    @login_required("subadmin")
    def sub_announcement_toggle(ann_id):
        item = query("SELECT * FROM announcements WHERE id=%s", (ann_id,), one=True)
        if not item:
            abort(404)
        execute("UPDATE announcements SET published = 1 - published WHERE id=%s", (ann_id,))
        audit("announcement.unpublish" if item["published"] else "announcement.publish", f"#{ann_id} {item['title']}")
        if not item["published"]:
            announce(ann_id, item)
        flash("Unpublished." if item["published"] else "Published and announced.", "success")
        return redirect(safe_back("sub_announcements"))

    @app.route("/subdivision/announcements/<int:ann_id>/pin", methods=["POST"])
    @login_required("subadmin")
    def sub_announcement_pin(ann_id):
        item = query("SELECT title, pinned FROM announcements WHERE id=%s", (ann_id,), one=True)
        if not item:
            abort(404)
        execute("UPDATE announcements SET pinned = 1 - pinned WHERE id=%s", (ann_id,))
        audit("announcement.unpin" if item["pinned"] else "announcement.pin", f"#{ann_id} {item['title']}")
        flash("Unpinned." if item["pinned"] else "Pinned to the top for residents.", "success")
        return redirect(safe_back("sub_announcements"))

    @app.route("/subdivision/announcements/<int:ann_id>/delete", methods=["POST"])
    @login_required("subadmin")
    def sub_announcement_delete(ann_id):
        item = query("SELECT title FROM announcements WHERE id=%s", (ann_id,), one=True)
        if item:
            execute("DELETE FROM announcements WHERE id=%s", (ann_id,))
            audit("announcement.delete", f"#{ann_id} {item['title']}")
            flash("Removed.", "success")
        return redirect(url_for("sub_announcements"))

    # ---------- lost & found moderation ----------
    @app.route("/subdivision/lost-found")
    @login_required("subadmin")
    def sub_lostfound():
        search, kind = arg("q"), arg("kind", ("lost", "found"))
        status = arg("status", ("turnover", "open", "claimed", "released", "closed", "removed"))
        view = arg("view", ("referred",))
        sql, args = ("SELECT l.*, r.full_name AS reporter, r.role AS reporter_role, rel.full_name AS releaser, "
                     "(SELECT COUNT(*) FROM lost_found_claims c WHERE c.item_id=l.id) AS n_claims "
                     "FROM lost_found l JOIN users r ON r.id=l.reported_by "
                     "LEFT JOIN users rel ON rel.id=l.released_by WHERE 1=1"), []
        if view == "referred":
            sql += " AND l.referred=1 AND l.status='claimed'"
        if search:
            sql += " AND (l.item_name LIKE %s OR l.description LIKE %s OR l.location LIKE %s)"; args += [like(search)] * 3
        if kind:
            sql += " AND l.kind=%s"; args.append(kind)
        if status:
            sql += " AND l.status=%s"; args.append(status)
        sql += f" ORDER BY l.created_at DESC LIMIT {LIST_LIMIT}"
        return render_template("subdivision/lostfound.html", rows=query(sql, args), q=search, kind=kind, status=status,
                               view=view)

    @app.route("/subdivision/lost-found/<int:item_id>")
    @login_required("subadmin")
    def sub_lostfound_item(item_id):
        item = query("SELECT l.*, r.full_name AS reporter, r.role AS reporter_role, rc.full_name AS received_name, "
                     "rel.full_name AS releaser FROM lost_found l JOIN users r ON r.id=l.reported_by "
                     "LEFT JOIN users rc ON rc.id=l.received_by LEFT JOIN users rel ON rel.id=l.released_by "
                     "WHERE l.id=%s", (item_id,), one=True)
        if not item:
            abort(404)
        claims = query("SELECT c.*, u.full_name, u.address, d.full_name AS decider FROM lost_found_claims c "
                       "JOIN users u ON u.id=c.claimant_id LEFT JOIN users d ON d.id=c.decided_by "
                       "WHERE c.item_id=%s ORDER BY c.created_at", (item_id,))
        return render_template("subdivision/lostfound_item.html", r=item, claims=claims, history=lf_history(item_id))

    @app.route("/subdivision/lost-found/<int:item_id>/decide", methods=["POST"])
    @login_required("subadmin")
    def sub_lostfound_decide(item_id):
        """Competing claims referred by security: record the office's decision. Security still does the
        in-person ID check and the release, so the hand-over record stays at the guardhouse."""
        item = query("SELECT item_name, status FROM lost_found WHERE id=%s", (item_id,), one=True)
        if not item:
            abort(404)
        decision = request.form.get("decision", "").strip()[:400]
        claim_id = request.form.get("claim_id", "")
        claim = query("SELECT c.id, u.full_name FROM lost_found_claims c JOIN users u ON u.id=c.claimant_id "
                      "WHERE c.id=%s AND c.item_id=%s AND c.status='pending'", (claim_id, item_id), one=True) \
            if claim_id.isdigit() else None
        if item["status"] != "claimed":
            flash("This item has no pending claims to decide on.", "error")
        elif len(decision) < 5:
            flash("Write the decision for security (at least 5 characters).", "error")
        else:
            text = (f"Release to {claim['full_name']} (claim #{claim['id']}) after the usual ID check. " if claim
                    else "Hold the item. ") + decision
            execute("UPDATE lost_found SET admin_decision=%s, referred=0 WHERE id=%s", (text[:500], item_id))
            lf_log(item_id, f"Decision from the subdivision office: {text}")
            notify_role("security", f"Decision on '{item['item_name']}': {text}"[:255], f"/security/items/{item_id}")
            audit("lostfound.decide", f"#{item_id} {item['item_name']}: {text[:150]}")
            flash("Decision recorded and sent to security.", "success")
        return redirect(url_for("sub_lostfound_item", item_id=item_id))

    @app.route("/subdivision/lost-found/<int:item_id>/moderate", methods=["POST"])
    @login_required("subadmin")
    def sub_lostfound_toggle(item_id):
        item = query("SELECT item_name FROM lost_found WHERE id=%s", (item_id,), one=True)
        if not item:
            abort(404)
        if request.form.get("action") == "remove":
            note = request.form.get("note", "").strip()[:200]
            if execute_count("UPDATE lost_found SET status='removed' WHERE id=%s AND status<>'released'", (item_id,)):
                lf_log(item_id, "Post removed by the subdivision office" + (f": {note}" if note else ""))
            audit("lostfound.remove", f"#{item_id} {item['item_name']}")
            flash("Post removed from the lost & found list.", "success")
        else:
            # back to where it belongs: a found item still at a resident's home returns to 'turnover'
            if execute_count("UPDATE lost_found SET status=IF(kind='found' AND received_by IS NULL, 'turnover', 'open') "
                             "WHERE id=%s AND status='removed'", (item_id,)):
                lf_log(item_id, "Post restored by the subdivision office")
                refresh_item_status(item_id)
            audit("lostfound.restore", f"#{item_id} {item['item_name']}")
            flash("Post restored.", "success")
        return redirect(safe_back("sub_lostfound"))

    # ---------- summary report (+ PDF) ----------
    def summary_data():
        today = date.today()
        d1 = date_arg("from") or today.replace(day=1).isoformat()
        d2 = date_arg("to") or today.isoformat()
        rng = lambda col: f"{col} >= %s AND {col} < %s + INTERVAL 1 DAY"
        span = (d1, d2)
        one = lambda sql, a=span: query(sql, a, one=True)
        s = dict(d1=d1, d2=d2)
        s["total"] = one(f"SELECT COUNT(*) AS n FROM maintenance_requests WHERE {rng('created_at')}")["n"]
        s["by_status"] = query(f"SELECT status, COUNT(*) AS n FROM maintenance_requests WHERE {rng('created_at')} "
                               "GROUP BY status", span)
        s["by_priority"] = query(f"SELECT priority, COUNT(*) AS n FROM maintenance_requests WHERE {rng('created_at')} "
                                 f"GROUP BY priority ORDER BY FIELD(priority,'urgent','high','normal','low')", span)
        s["by_category"] = query(f"SELECT category, COUNT(*) AS n, SUM(status='completed') AS done "
                                 f"FROM maintenance_requests WHERE {rng('created_at')} GROUP BY category "
                                 "ORDER BY n DESC", span)
        row = one(f"SELECT AVG(TIMESTAMPDIFF(HOUR, created_at, completed_at)) AS h, AVG(rating) AS r, "
                  f"SUM(resident_response='reopened') AS reopened FROM maintenance_requests WHERE {rng('created_at')}")
        s["avg_days"] = round(float(row["h"]) / 24, 1) if row["h"] is not None else None
        s["avg_rating"] = round(float(row["r"]), 1) if row["r"] is not None else None
        s["reopened"] = int(row["reopened"] or 0)
        s["overdue_now"] = query("SELECT COUNT(*) AS n FROM maintenance_requests WHERE due_date < CURDATE() "
                                 "AND status NOT IN ('completed','cancelled')", one=True)["n"]
        s["lf"] = dict(
            found=one(f"SELECT COUNT(*) AS n FROM lost_found WHERE kind='found' AND {rng('created_at')}")["n"],
            lost=one(f"SELECT COUNT(*) AS n FROM lost_found WHERE kind='lost' AND {rng('created_at')}")["n"],
            claims=one(f"SELECT COUNT(*) AS n FROM lost_found_claims WHERE {rng('created_at')}")["n"],
            released=one(f"SELECT COUNT(*) AS n FROM lost_found WHERE {rng('released_at')}")["n"])
        s["rows"] = query(f"SELECT m.id, m.created_at, m.category, m.priority, m.status, u.full_name AS resident, "
                          "a.full_name AS assignee FROM maintenance_requests m JOIN users u ON u.id=m.resident_id "
                          f"LEFT JOIN users a ON a.id=m.assigned_to WHERE {rng('m.created_at')} "
                          f"ORDER BY m.created_at DESC LIMIT {LIST_LIMIT}", span)
        return s

    @app.route("/subdivision/summary")
    @login_required("subadmin")
    def sub_summary():
        s = summary_data()
        if arg("format") == "pdf":
            build_pdf = get_pdf_builder()
            if build_pdf is None:
                flash("PDF download needs the reportlab package. Run: py -m pip install reportlab", "error")
                return redirect(request.path)
            audit("export.pdf", f"summary {s['d1']} to {s['d2']}")
            money = lambda v: f"PHP {float(v):,.2f}"
            na = lambda v, suffix="": "n/a" if v is None else f"{v}{suffix}"
            sections = [
                dict(heading="Overview", headers=["Measure", "Value"], widths=[.6, .4], rows=[
                    ["Reports received", s["total"]],
                    ["Average time to complete", na(s["avg_days"], " days")],
                    ["Average resident rating", na(s["avg_rating"], " / 5")],
                    ["Reports reopened by residents", s["reopened"]],
                    ["Overdue tasks right now", s["overdue_now"]]]),
                dict(heading="Reports by status", headers=["Status", "Reports"], widths=[.6, .4],
                     rows=[[r["status"].replace("_", " "), r["n"]] for r in s["by_status"]]),
                dict(heading="Reports by category", headers=["Category", "Reports", "Completed"], widths=[.5, .25, .25],
                     rows=[[r["category"], r["n"], int(r["done"] or 0)] for r in s["by_category"]]),
                dict(heading="Lost and found", headers=["Measure", "Value"], widths=[.6, .4], rows=[
                    ["Found items recorded", s["lf"]["found"]], ["Lost items reported", s["lf"]["lost"]],
                    ["Claims made", s["lf"]["claims"]], ["Items released", s["lf"]["released"]]]),
                dict(heading="All reports in this period",
                     headers=["#", "Filed", "Resident", "Category", "Priority", "Status", "Assigned to"],
                     widths=[.06, .14, .2, .17, .1, .13, .2],
                     rows=[[r["id"], day(r["created_at"]), r["resident"], r["category"], r["priority"],
                            r["status"].replace("_", " "), r["assignee"] or "Unassigned"] for r in s["rows"]]),
            ]
            return build_pdf("Subdivision summary report", f"Period: {s['d1']} to {s['d2']}", sections,
                             f"summary-{s['d1']}-to-{s['d2']}.pdf", site_name())
        return render_template("subdivision/summary.html", s=s)

