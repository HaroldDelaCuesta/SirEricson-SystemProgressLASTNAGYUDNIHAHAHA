"""Resident pages: reports, tracking, announcements, lost & found, profile."""
import re

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

from common import (announce_lost_found, mask_name, CATEGORIES, LIST_LIMIT, LIVE_ANN, REPORT_STATUSES, auto_assign_report, auto_assign_security, SEVERITIES, SEVERITY_TO_PRIORITY, STAGES, arg, audit,
                    date_arg, execute, execute_count, history_for, lf_log, like, log_event, login_required, map_config, nearby_reports,
                    notify, notify_followers, notify_role, parse_pin, photos_for, query, refresh_item_status,
                    report_stage, safe_back, save_image, save_images)


def public_nearby(rows, me):
    """What a resident may see about a neighbor's report: the problem, never the person who reported it."""
    return [dict(id=r["id"], category=r["category"], location=r["location"] or "", distance=r["distance"],
                 stage=STAGES[report_stage(r)], filed=r["created_at"].strftime("%b %d"),
                 mine=r["resident_id"] == me, followers=int(r["followers"] or 0)) for r in rows]


def register(app):
    def my_report(report_id):
        r = query("SELECT m.*, a.full_name AS assignee FROM maintenance_requests m "
                  "LEFT JOIN users a ON a.id=m.assigned_to WHERE m.id=%s AND m.resident_id=%s",
                  (report_id, g.user["id"]), one=True)
        if not r:
            abort(404)
        return r

    # ---------- home ----------
    @app.route("/resident")
    @login_required("resident")
    def resident_home():
        me = g.user["id"]
        one = lambda sql: query(sql, (me,), one=True)["n"]
        stats = dict(
            total=one("SELECT COUNT(*) AS n FROM maintenance_requests WHERE resident_id=%s"),
            open=one("SELECT COUNT(*) AS n FROM maintenance_requests WHERE resident_id=%s AND status NOT IN ('completed','cancelled')"),
            confirm=one("SELECT COUNT(*) AS n FROM maintenance_requests WHERE resident_id=%s "
                        "AND status='completed' AND resident_response='none'"),
            claims=one("SELECT COUNT(*) AS n FROM lost_found_claims WHERE claimant_id=%s AND status='pending'"),
            turnover=one("SELECT COUNT(*) AS n FROM lost_found WHERE reported_by=%s AND status='turnover'"),
            to_ack=one(f"SELECT COUNT(*) AS n FROM announcements a WHERE {LIVE_ANN} AND (a.requires_ack=1 OR a.kind='alert') "
                       "AND NOT EXISTS (SELECT 1 FROM announcement_acks k WHERE k.announcement_id=a.id AND k.user_id=%s)"),
            following=one("SELECT COUNT(*) AS n FROM report_followers f JOIN maintenance_requests m ON m.id=f.request_id "
                          "WHERE f.user_id=%s AND m.status IN ('pending','in_progress')"),)
        news = query(f"SELECT a.* FROM announcements a WHERE {LIVE_ANN} AND a.kind<>'activity' "
                     "ORDER BY a.kind='alert' DESC, a.pinned DESC, a.created_at DESC LIMIT 3")
        upcoming = query(f"SELECT a.* FROM announcements a WHERE {LIVE_ANN} AND a.kind='activity' "
                         "AND a.event_date >= CURDATE() ORDER BY a.event_date LIMIT 3")
        reports = query("SELECT id, category, severity, location, status, created_at, updated_at, resident_response, "
                        "assigned_to, reviewed_at FROM maintenance_requests WHERE resident_id=%s "
                        "ORDER BY status IN ('completed','cancelled'), updated_at DESC LIMIT 5", (me,))
        return render_template("resident/home.html", stats=stats, news=news, upcoming=upcoming, reports=reports)

    # ---------- reports ----------
    @app.route("/resident/reports")
    @login_required("resident")
    def resident_reports():
        search, status = arg("q"), arg("status", REPORT_STATUSES)
        category, d1, d2 = arg("category"), date_arg("from"), date_arg("to")
        view = arg("view", ("confirm",))
        sql = "SELECT * FROM maintenance_requests WHERE resident_id=%s"
        args = [g.user["id"]]
        if search:
            sql += " AND (description LIKE %s OR category LIKE %s OR location LIKE %s OR CAST(id AS CHAR)=%s)"
            args += [like(search)] * 3 + [search]
        if status:
            sql += " AND status=%s"; args.append(status)
        if category:
            sql += " AND category=%s"; args.append(category)
        if d1:
            sql += " AND created_at >= %s"; args.append(d1)
        if d2:
            sql += " AND created_at < %s + INTERVAL 1 DAY"; args.append(d2)
        if view == "confirm":
            sql += " AND status='completed' AND resident_response='none'"
        sql += f" ORDER BY created_at DESC LIMIT {LIST_LIMIT}"
        cats = [(c, c) for c in sorted({*CATEGORIES, *[r["category"] for r in query(
            "SELECT DISTINCT category FROM maintenance_requests WHERE resident_id=%s", (g.user["id"],))]})]
        following = query("SELECT m.id, m.category, m.location, m.description, m.status FROM report_followers f "
                          "JOIN maintenance_requests m ON m.id=f.request_id WHERE f.user_id=%s ORDER BY f.created_at DESC",
                          (g.user["id"],))
        return render_template("resident/reports.html", rows=query(sql, args), q=search, status=status,
                               category=category, d1=d1, d2=d2, view=view, cats=cats, following=following)

    @app.route("/resident/reports/new", methods=["GET", "POST"])
    @login_required("resident")
    def resident_report_new():
        form = {"severity": "medium"}
        nearby = []
        if request.method == "POST":
            form = {k: request.form.get(k, "").strip() for k in
                    ("category", "severity", "location", "description", "lat", "lng")}
            try:
                lat, lng = parse_pin(form["lat"], form["lng"])
            except ValueError as e:
                lat = lng = None
                flash(str(e), "error")
                return render_template("resident/report_new.html", form=form, categories=CATEGORIES,
                                       severities=SEVERITIES, nearby=[], map=map_config())
            if form["category"] not in CATEGORIES:
                flash("Choose a category.", "error")
            elif form["severity"] not in SEVERITIES:
                flash("Choose how serious the problem is.", "error")
            elif len(form["description"]) < 10:
                flash("Describe the problem in a few words (at least 10 characters).", "error")
            elif lat is None and len(form["location"]) < 3:
                flash("Pin the problem on the map, or describe where it is (street, landmark, Block/Lot).", "error")
            else:
                nearby = public_nearby(nearby_reports(lat, lng, form["category"]), g.user["id"])
                if nearby and not request.form.get("submit_anyway"):
                    # Works without JavaScript too: show possible duplicates and let the resident decide.
                    flash("Someone may have already reported this. Follow their report, or submit yours anyway.", "info")
                    return render_template("resident/report_new.html", form=form, categories=CATEGORIES,
                                           severities=SEVERITIES, nearby=nearby, map=map_config())
                try:
                    photos = save_images(request.files.getlist("photos"), limit=4)
                except ValueError as e:
                    flash(str(e), "error")
                else:
                    rid = execute("INSERT INTO maintenance_requests (resident_id, category, severity, priority, location, "
                                  "latitude, longitude, description) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                                  (g.user["id"], form["category"], form["severity"],
                                   SEVERITY_TO_PRIORITY[form["severity"]], form["location"][:160], lat, lng,
                                   form["description"]))
                    for name in photos:
                        execute("INSERT INTO report_photos (request_id, file, kind, uploaded_by) VALUES (%s,%s,'report',%s)",
                                (rid, name, g.user["id"]))
                    log_event(rid, "Report submitted" + (" with a map pin" if lat is not None else "")
                              + (f" and {len(photos)} photo(s)" if photos else ""))
                    if nearby:
                        log_event(rid, "Possible duplicate: " + ", ".join(f"#{n['id']} ({n['distance']} m away)"
                                                                          for n in nearby[:3]))
                    # automatic assignment; possible duplicates wait for the office so two people aren't sent to one job
                    staff = None if nearby else auto_assign_report(rid)
                    flag = "SERIOUS " if form["severity"] == "high" else ""
                    notify_role("subadmin", f"New {flag}report #{rid}: {form['category']} from {g.user['full_name']}"
                                + (" (possible duplicate, not auto-assigned)" if nearby else "")
                                + (f", auto-assigned to {staff['full_name']}" if staff else ""), f"/subdivision/reports/{rid}")
                    audit("report.submit", f"#{rid} {form['category']} ({form['severity']})")
                    flash("Report submitted. You can follow its progress here.", "success")
                    return redirect(url_for("resident_report_detail", report_id=rid))
        return render_template("resident/report_new.html", form=form, categories=CATEGORIES, severities=SEVERITIES,
                               nearby=nearby, map=map_config())

    @app.route("/resident/reports/nearby")
    @login_required("resident")
    def resident_reports_nearby():
        """JSON for the report form: open reports pinned close to where the resident is pinning."""
        try:
            lat, lng = parse_pin(request.args.get("lat"), request.args.get("lng"))
        except ValueError as e:
            return jsonify(items=[], error=str(e))
        category = request.args.get("category", "")
        rows = nearby_reports(lat, lng, category if category in CATEGORIES else None)
        return jsonify(items=public_nearby(rows, g.user["id"]))

    @app.route("/resident/reports/<int:report_id>/follow", methods=["POST"])
    @login_required("resident")
    def resident_follow(report_id):
        """'I have the same problem': follow a neighbor's open report instead of filing a duplicate."""
        r = query("SELECT id, resident_id, category, status FROM maintenance_requests WHERE id=%s", (report_id,), one=True)
        if not r or r["status"] not in ("pending", "in_progress"):
            flash("That report is already closed. Submit a new one if the problem is back.", "error")
            return redirect(url_for("resident_report_new"))
        if r["resident_id"] == g.user["id"]:
            flash("That's your own report.", "info")
            return redirect(url_for("resident_report_detail", report_id=report_id))
        added = execute_count("INSERT IGNORE INTO report_followers (request_id, user_id) VALUES (%s,%s)",
                              (report_id, g.user["id"]))
        if added:
            log_event(report_id, "Another resident reported the same problem and is following this report")
            notify_role("subadmin", f"Report #{report_id} ({r['category']}): another resident has the same problem.",
                        f"/subdivision/reports/{report_id}")
            audit("report.follow", f"#{report_id}")
        flash(f"You're following report #{report_id}. You'll get its updates under My reports.", "success")
        return redirect(url_for("resident_reports"))

    @app.route("/resident/reports/<int:report_id>")
    @login_required("resident")
    def resident_report_detail(report_id):
        r = my_report(report_id)
        photos = photos_for(report_id)
        original_mine = bool(r["duplicate_of"] and query(
            "SELECT id FROM maintenance_requests WHERE id=%s AND resident_id=%s", (r["duplicate_of"], g.user["id"]), one=True))
        return render_template("resident/report_detail.html", r=r, original_mine=original_mine, map=map_config(),
                               report_photos=[p for p in photos if p["kind"] == "report"],
                               done_photos=[p for p in photos if p["kind"] == "completion"],
                               history=history_for(report_id))

    @app.route("/resident/reports/<int:report_id>/cancel", methods=["POST"])
    @login_required("resident")
    def resident_report_cancel(report_id):
        r = my_report(report_id)
        note = request.form.get("note", "").strip()[:300]
        if r["status"] != "pending":
            flash("Only a report that hasn't been started yet can be cancelled.", "error")
        else:
            execute("UPDATE maintenance_requests SET status='cancelled', cancel_reason='resident_request', "
                    "cancel_message=%s, cancelled_by=%s, cancelled_at=NOW() WHERE id=%s", (note or None, g.user["id"], report_id))
            log_event(report_id, "Cancelled by the resident" + (f": {note}" if note else ""))
            text = f"Report #{report_id} was cancelled by the resident" + (f": {note}" if note else ".")
            notify_role("subadmin", text[:255], f"/subdivision/reports/{report_id}")
            notify(r["assigned_to"], text[:255], f"/maintenance/tasks/{report_id}")
            notify_followers(report_id, f"Report #{report_id}, which you follow, was cancelled by its owner.")
            audit("report.cancel", f"#{report_id} by the resident")
            flash("Report cancelled.", "success")
        return redirect(url_for("resident_report_detail", report_id=report_id))

    @app.route("/resident/reports/<int:report_id>/unfollow", methods=["POST"])
    @login_required("resident")
    def resident_unfollow(report_id):
        execute("DELETE FROM report_followers WHERE request_id=%s AND user_id=%s", (report_id, g.user["id"]))
        flash("You stopped following that report.", "success")
        return redirect(safe_back("resident_reports"))

    @app.route("/resident/reports/<int:report_id>/confirm", methods=["POST"])
    @login_required("resident")
    def resident_report_confirm(report_id):
        r = my_report(report_id)
        if r["status"] != "completed" or r["resident_response"] != "none":
            flash("There's nothing to confirm on this report right now.", "info")
            return redirect(url_for("resident_report_detail", report_id=report_id))
        rating = request.form.get("rating", "")
        rating = int(rating) if rating.isdigit() and 1 <= int(rating) <= 5 else None
        feedback = request.form.get("feedback", "").strip()[:1000] or None
        execute("UPDATE maintenance_requests SET resident_response='confirmed', rating=%s, feedback=%s WHERE id=%s",
                (rating, feedback, report_id))
        log_event(report_id, "Resident confirmed the problem is fixed" + (f" (rated {rating}/5)" if rating else ""))
        text = f"Report #{report_id}: the resident confirmed it's fixed" + (f", rated {rating}/5." if rating else ".")
        notify_role("subadmin", text, f"/subdivision/reports/{report_id}")
        notify(r["assigned_to"], text, f"/maintenance/tasks/{report_id}")
        flash("Thanks for confirming!", "success")
        return redirect(url_for("resident_report_detail", report_id=report_id))

    @app.route("/resident/reports/<int:report_id>/reopen", methods=["POST"])
    @login_required("resident")
    def resident_report_reopen(report_id):
        r = my_report(report_id)
        note = request.form.get("note", "").strip()[:1000]
        if r["status"] != "completed":
            flash("Only completed reports can be reopened.", "error")
        elif len(note) < 5:
            flash("Please tell us what is still wrong.", "error")
        else:
            execute("UPDATE maintenance_requests SET status='pending', resident_response='reopened', reopen_note=%s, "
                    "verified=0, completed_at=NULL, rating=NULL, feedback=NULL WHERE id=%s", (note, report_id))
            log_event(report_id, f"Resident reopened the report: {note}")
            text = f"Report #{report_id} was reopened by the resident: {note[:120]}"
            notify_role("subadmin", text, f"/subdivision/reports/{report_id}")
            notify(r["assigned_to"], text, f"/maintenance/tasks/{report_id}")
            audit("report.reopen", f"#{report_id}")
            flash("Report reopened. We'll take another look.", "success")
        return redirect(url_for("resident_report_detail", report_id=report_id))

    # ---------- lost and found (several people can claim the same item) ----------
    @app.route("/resident/lost-found")
    @login_required("resident")
    def resident_lostfound():
        me, search = g.user["id"], arg("q")
        sql = ("SELECT l.id, l.item_name, l.description, l.location, l.photo, l.status, l.created_at, "
               "(SELECT COUNT(*) FROM lost_found_claims c WHERE c.item_id=l.id AND c.status='pending') AS n_claims, "
               "(SELECT COUNT(*) FROM lost_found_claims c WHERE c.item_id=l.id AND c.claimant_id=%s AND c.status='pending') AS my_claim "
               "FROM lost_found l WHERE l.kind='found' AND l.status IN ('open','claimed')")
        args = [me]
        if search:
            sql += " AND (l.item_name LIKE %s OR l.description LIKE %s OR l.location LIKE %s)"; args += [like(search)] * 3
        sql += f" ORDER BY l.created_at DESC LIMIT {LIST_LIMIT}"
        my_lost = query("SELECT id, item_name, description, location, status, close_note, created_at FROM lost_found "
                        "WHERE kind='lost' AND reported_by=%s AND status<>'removed' ORDER BY created_at DESC", (me,))
        for lost in my_lost:   # simple keyword match against found items that are listed now
            words = [w for w in re.findall(r"[A-Za-z0-9]+", lost["item_name"]) if len(w) > 3][:4]
            lost["matches"] = query(
                "SELECT id, item_name FROM lost_found WHERE kind='found' AND status IN ('open','claimed') AND ("
                + " OR ".join(["item_name LIKE %s"] * len(words)) + ") ORDER BY created_at DESC LIMIT 3",
                [like(w) for w in words]) if (words and lost["status"] == "open") else []
        my_found = query("SELECT id, item_name, description, location, status, close_note, created_at FROM lost_found "
                         "WHERE kind='found' AND reported_by=%s AND status<>'removed' ORDER BY created_at DESC", (me,))
        my_claims = query("SELECT c.id, c.status, c.decision_note, c.created_at, l.item_name, l.description "
                          "FROM lost_found_claims c JOIN lost_found l ON l.id=c.item_id "
                          "WHERE c.claimant_id=%s ORDER BY c.created_at DESC", (me,))
        # Lost reports from other residents are visible to everyone (name masked), so neighbours can help look.
        lsql = ("SELECT l.id, l.item_name, l.description, l.location, l.photo, l.created_at, u.full_name AS owner "
                "FROM lost_found l JOIN users u ON u.id=l.reported_by "
                "WHERE l.kind='lost' AND l.status='open' AND l.reported_by<>%s")
        largs = [me]
        if search:
            lsql += " AND (l.item_name LIKE %s OR l.description LIKE %s OR l.location LIKE %s)"; largs += [like(search)] * 3
        lsql += f" ORDER BY l.created_at DESC LIMIT {LIST_LIMIT}"
        others_lost = query(lsql, largs)
        for o in others_lost:
            o["owner"] = mask_name(o["owner"])
        return render_template("resident/lostfound.html", found=query(sql, args), my_lost=my_lost,
                               my_found=my_found, my_claims=my_claims, others_lost=others_lost, q=search)

    @app.route("/resident/lost-found/found", methods=["POST"])
    @login_required("resident")
    def resident_found_new():
        """A resident found something: log it, then bring it to the guardhouse. Security confirms receipt
        before it is listed for claiming, so the chain of custody is always the guardhouse."""
        f = {k: request.form.get(k, "").strip() for k in ("item_name", "description", "location")}
        if not f["item_name"] or len(f["description"]) < 5:
            flash("Give the item a name and describe it briefly.", "error")
            return redirect(url_for("resident_lostfound"))
        try:
            up = request.files.get("photo")
            photo = save_image(up) if up and up.filename else None
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("resident_lostfound"))
        lid = execute("INSERT INTO lost_found (reported_by, kind, item_name, description, location, finder_name, photo, status) "
                      "VALUES (%s,'found',%s,%s,%s,%s,%s,'turnover')",
                      (g.user["id"], f["item_name"][:120], f["description"], f["location"][:160],
                       g.user["full_name"][:120], photo))
        lf_log(lid, "Logged by the resident who found it; waiting to be handed to the guardhouse")
        if not auto_assign_security("lost_found", lid, f"a resident will bring in '{f['item_name']}'",
                                    f"/security/items/{lid}"):
            notify_role("security", f"A resident found '{f['item_name']}' and will bring it to the guardhouse.",
                        "/security/found?view=turnover")
        audit("lostfound.report_found", f"#{lid} {f['item_name']}")
        flash("Thank you! Please bring the item to the guardhouse. It's listed for its owner once security receives it.",
              "success")
        return redirect(url_for("resident_lostfound"))

    @app.route("/resident/lost-found/new", methods=["POST"])
    @login_required("resident")
    def resident_lost_new():
        f = {k: request.form.get(k, "").strip() for k in ("item_name", "description", "location")}
        if not f["item_name"] or len(f["description"]) < 5:
            flash("Give the item a name and describe it (color, brand, markings).", "error")
        else:
            try:
                up = request.files.get("photo")
                photo = save_image(up) if up and up.filename else None
            except ValueError as e:
                flash(str(e), "error")
                return redirect(url_for("resident_lostfound"))
            lid = execute("INSERT INTO lost_found (reported_by, kind, item_name, description, location, photo) "
                          "VALUES (%s,'lost',%s,%s,%s,%s)", (g.user["id"], f["item_name"][:120], f["description"],
                                                             f["location"][:160], photo))
            lf_log(lid, "Lost report filed by the resident")
            if not auto_assign_security("lost_found", lid, f"lost item reported: {f['item_name']}", f"/security/items/{lid}"):
                notify_role("security", f"Lost item reported: {f['item_name']}", "/security/found?kind=lost")
            announce_lost_found(f"Lost item: {f['item_name']}. Seen it? Check Lost & found.", g.user["id"])
            audit("lostfound.report_lost", f"#{lid} {f['item_name']}")
            flash("Lost item reported. Security will watch for it.", "success")
        return redirect(url_for("resident_lostfound"))

    @app.route("/resident/lost-found/<int:item_id>/claim", methods=["POST"])
    @login_required("resident")
    def resident_claim(item_id):
        item = query("SELECT item_name FROM lost_found WHERE id=%s AND kind='found' AND status IN ('open','claimed')",
                     (item_id,), one=True)
        details = request.form.get("claim_details", "").strip()[:1000]
        if not item:
            flash("That item is no longer available to claim.", "error")
        elif len(details) < 10:
            flash("Describe something only the owner would know (marks, contents, where you lost it).", "error")
        elif query("SELECT id FROM lost_found_claims WHERE item_id=%s AND claimant_id=%s AND status='pending'",
                   (item_id, g.user["id"]), one=True):
            flash("You already have a claim on this item.", "info")
        else:
            cid = execute("INSERT INTO lost_found_claims (item_id, claimant_id, details) VALUES (%s,%s,%s)",
                          (item_id, g.user["id"], details))
            lf_log(item_id, f"Claim #{cid} submitted by {g.user['full_name']}")
            execute("UPDATE lost_found SET status='claimed' WHERE id=%s AND status='open'", (item_id,))
            text = f"Claim on '{item['item_name']}' by {g.user['full_name']} needs verification"
            owner = query("SELECT assigned_to FROM lost_found WHERE id=%s", (item_id,), one=True)
            if owner and owner["assigned_to"]:
                notify(owner["assigned_to"], text, f"/security/items/{item_id}")
            elif not auto_assign_security("lost_found", item_id, text, f"/security/items/{item_id}"):
                notify_role("security", text, "/security/found?view=claims")
            audit("lostfound.claim", f"#{item_id} {item['item_name']}")
            flash("Claim sent. Bring a valid ID to the guardhouse so security can verify it.", "success")
        return redirect(url_for("resident_lostfound"))

    @app.route("/resident/lost-found/claims/<int:claim_id>/withdraw", methods=["POST"])
    @login_required("resident")
    def resident_claim_withdraw(claim_id):
        c = query("SELECT item_id FROM lost_found_claims WHERE id=%s AND claimant_id=%s AND status='pending'",
                  (claim_id, g.user["id"]), one=True)
        if c:
            execute("UPDATE lost_found_claims SET status='withdrawn', decided_at=NOW() WHERE id=%s", (claim_id,))
            refresh_item_status(c["item_id"])
            lf_log(c["item_id"], f"Claim #{claim_id} withdrawn by {g.user['full_name']}")
            flash("Claim withdrawn.", "success")
        return redirect(url_for("resident_lostfound"))

    @app.route("/resident/lost-found/<int:item_id>/close", methods=["POST"])
    @login_required("resident")
    def resident_lost_close(item_id):
        if execute_count("UPDATE lost_found SET status='closed', close_note='Owner marked it as found' WHERE id=%s "
                         "AND reported_by=%s AND kind='lost' AND status='open'", (item_id, g.user["id"])):
            lf_log(item_id, "The owner marked the lost item as found")
        flash("Marked as found. Glad you got it back!", "success")
        return redirect(url_for("resident_lostfound"))

    # ---------- profile ----------
    @app.route("/resident/profile", methods=["GET", "POST"])
    @login_required("resident")
    def resident_profile():
        me = query("SELECT * FROM users WHERE id=%s", (g.user["id"],), one=True)
        if request.method == "POST":
            f = {k: request.form.get(k, "").strip() for k in ("full_name", "email", "phone", "address")}
            f["email"] = f["email"].lower()
            if not all([f["full_name"], f["email"], f["address"]]) or "@" not in f["email"]:
                flash("Name, a valid email, and address are required.", "error")
            elif query("SELECT id FROM users WHERE email=%s AND id<>%s", (f["email"], me["id"]), one=True):
                flash("That email is already used by another account.", "error")
            else:
                execute("UPDATE users SET full_name=%s, email=%s, phone=%s, address=%s WHERE id=%s",
                        (f["full_name"][:120], f["email"][:120], f["phone"][:30], f["address"][:160], me["id"]))
                audit("profile.update", "")
                flash("Profile updated.", "success")
                return redirect(url_for("resident_profile"))
            me.update(f)
        return render_template("resident/profile.html", me=me)
