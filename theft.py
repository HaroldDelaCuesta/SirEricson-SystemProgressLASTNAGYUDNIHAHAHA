"""Theft reports (professor's review: "gikawatan").

A resident reports that something was stolen; the security desk records what it did about it.
This is a record for the subdivision, NOT a police report and NOT an emergency service: every screen tells residents
to call 911 or the guardhouse right away if it is happening now, and to file a blotter at the barangay/police.

  open -> investigating -> referred (to barangay/police) -> resolved | closed
Updates can be shared with the resident or kept as staff-only notes."""
import re

from flask import abort, flash, g, redirect, render_template, request, url_for

from common import (LIST_LIMIT, arg, audit, auto_assign_security, execute, like, login_required, notify, notify_role,
                    query, safe_back, save_image)

THEFT_STATUSES = ("open", "investigating", "referred", "resolved", "closed")


def theft_log(report_id, text, internal=False):
    execute("INSERT INTO theft_history (report_id, actor_id, text, internal) VALUES (%s,%s,%s,%s)",
            (report_id, g.user["id"], text[:500], 1 if internal else 0))


def theft_history(report_id, include_internal):
    sql = ("SELECT h.text, h.internal, h.created_at, u.full_name AS actor, u.role AS actor_role FROM theft_history h "
           "LEFT JOIN users u ON u.id=h.actor_id WHERE h.report_id=%s")
    if not include_internal:
        sql += " AND h.internal=0"
    return query(sql + " ORDER BY h.id", (report_id,))


def possible_found_matches(items_text):
    """Found items at the guardhouse whose name shares a word with what was stolen."""
    words = [w for w in re.findall(r"[A-Za-z0-9]+", items_text or "") if len(w) > 3][:5]
    if not words:
        return []
    clause = " OR ".join(["item_name LIKE %s OR description LIKE %s"] * len(words))
    args = []
    for w in words:
        args += [like(w), like(w)]
    return query(f"SELECT id, item_name, created_at FROM lost_found WHERE kind='found' AND status IN ('open','claimed') "
                 f"AND ({clause}) ORDER BY created_at DESC LIMIT 5", args)


def register(app):
    # ---------- resident ----------
    @app.route("/resident/theft")
    @login_required("resident")
    def resident_theft():
        rows = query("SELECT t.*, a.full_name AS assignee FROM theft_reports t LEFT JOIN users a ON a.id=t.assigned_to "
                     "WHERE t.resident_id=%s ORDER BY t.created_at DESC", (g.user["id"],))
        return render_template("resident/theft.html", rows=rows)

    @app.route("/resident/theft/new", methods=["GET", "POST"])
    @login_required("resident")
    def resident_theft_new():
        form = {}
        if request.method == "POST":
            form = {k: request.form.get(k, "").strip() for k in ("items", "description", "location", "occurred_at", "police_ref")}
            occurred = None
            if form["occurred_at"]:
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", form["occurred_at"]):
                    occurred = form["occurred_at"].replace("T", " ") + ":00"
                else:
                    flash("That date and time isn't valid.", "error")
                    return render_template("resident/theft_new.html", form=form)
            if len(form["items"]) < 3 or len(form["description"]) < 10:
                flash("Say what was taken and describe what happened (at least 10 characters).", "error")
            else:
                try:
                    up = request.files.get("photo")
                    photo = save_image(up) if up and up.filename else None
                except ValueError as e:
                    flash(str(e), "error")
                    return render_template("resident/theft_new.html", form=form)
                tid = execute("INSERT INTO theft_reports (resident_id, stolen_items, description, location, occurred_at, photo, "
                              "police_ref) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                              (g.user["id"], form["items"][:200], form["description"][:4000], form["location"][:160] or None,
                               occurred, photo, form["police_ref"][:80] or None))
                theft_log(tid, "Theft reported by the resident")
                guard = auto_assign_security("theft_reports", tid, f"theft report #{tid}: {form['items'][:80]}",
                                             f"/security/theft/{tid}")
                if guard:
                    theft_log(tid, f"Assigned automatically to {guard['full_name']} (security)", internal=True)
                else:
                    notify_role("security", f"Theft reported: {form['items'][:120]}", f"/security/theft/{tid}")
                notify_role("subadmin", f"Theft reported by {g.user['full_name']}: {form['items'][:100]}", "/subdivision/theft")
                audit("theft.report", f"#{tid} {form['items'][:100]}")
                flash("Report sent to the security desk. If you haven't yet, file a blotter at the barangay or police; "
                      "you can add its number later.", "success")
                return redirect(url_for("resident_theft_detail", report_id=tid))
        return render_template("resident/theft_new.html", form=form)

    @app.route("/resident/theft/<int:report_id>")
    @login_required("resident")
    def resident_theft_detail(report_id):
        t = query("SELECT t.*, a.full_name AS assignee FROM theft_reports t LEFT JOIN users a ON a.id=t.assigned_to "
                  "WHERE t.id=%s AND t.resident_id=%s", (report_id, g.user["id"]), one=True)
        if not t:
            abort(404)
        matches = possible_found_matches(t["stolen_items"]) if t["status"] in ("open", "investigating", "referred") else []
        return render_template("resident/theft_detail.html", t=t, history=theft_history(report_id, False), matches=matches)

    @app.route("/resident/theft/<int:report_id>/blotter", methods=["POST"])
    @login_required("resident")
    def resident_theft_blotter(report_id):
        ref = request.form.get("police_ref", "").strip()[:80]
        t = query("SELECT assigned_to FROM theft_reports WHERE id=%s AND resident_id=%s", (report_id, g.user["id"]), one=True)
        if not t:
            abort(404)
        if ref:
            execute("UPDATE theft_reports SET police_ref=%s WHERE id=%s", (ref, report_id))
            theft_log(report_id, f"Resident added the blotter number: {ref}")
            if t["assigned_to"]:
                notify(t["assigned_to"], f"Blotter number added to theft report #{report_id}", f"/security/theft/{report_id}")
            flash("Blotter number saved.", "success")
        return redirect(url_for("resident_theft_detail", report_id=report_id))

    # ---------- security desk ----------
    @app.route("/security/theft")
    @login_required("security")
    def security_theft():
        search, status = arg("q"), arg("status", THEFT_STATUSES)
        view = arg("view", ("mine", "active"), "active")
        sql = ("SELECT t.*, r.full_name AS resident, r.address, a.full_name AS assignee FROM theft_reports t "
               "JOIN users r ON r.id=t.resident_id LEFT JOIN users a ON a.id=t.assigned_to WHERE 1=1")
        args = []
        if view == "mine":
            sql += " AND t.assigned_to=%s AND t.status IN ('open','investigating','referred')"; args.append(g.user["id"])
        elif view == "active" and not status:
            sql += " AND t.status IN ('open','investigating','referred')"
        if status:
            sql += " AND t.status=%s"; args.append(status)
        if search:
            sql += " AND (t.stolen_items LIKE %s OR t.description LIKE %s OR t.location LIKE %s OR r.full_name LIKE %s)"
            args += [like(search)] * 4
        rows = query(sql + f" ORDER BY FIELD(t.status,'open','investigating','referred','resolved','closed'), "
                           f"t.created_at DESC LIMIT {LIST_LIMIT}", args)
        return render_template("security/theft.html", rows=rows, q=search, status=status, view=view)

    @app.route("/security/theft/<int:report_id>")
    @login_required("security")
    def security_theft_detail(report_id):
        t = query("SELECT t.*, r.full_name AS resident, r.address, r.phone, r.email, a.full_name AS assignee "
                  "FROM theft_reports t JOIN users r ON r.id=t.resident_id LEFT JOIN users a ON a.id=t.assigned_to "
                  "WHERE t.id=%s", (report_id,), one=True)
        if not t:
            abort(404)
        return render_template("security/theft_detail.html", t=t, history=theft_history(report_id, True),
                               matches=possible_found_matches(t["stolen_items"]), statuses=THEFT_STATUSES)

    @app.route("/security/theft/<int:report_id>/update", methods=["POST"])
    @login_required("security")
    def security_theft_update(report_id):
        t = query("SELECT * FROM theft_reports WHERE id=%s", (report_id,), one=True)
        if not t:
            abort(404)
        new_status = request.form.get("status", t["status"])
        note = request.form.get("note", "").strip()[:500]
        internal = bool(request.form.get("internal"))
        ref = request.form.get("police_ref", "").strip()[:80]
        if new_status not in THEFT_STATUSES:
            abort(400, "Unknown status.")
        if new_status in ("resolved", "closed") and len(note) < 5:
            flash("Write what happened (the outcome) before resolving or closing the report.", "error")
            return redirect(url_for("security_theft_detail", report_id=report_id))
        if new_status == t["status"] and not note and ref == (t["police_ref"] or ""):
            flash("Nothing changed.", "info")
            return redirect(url_for("security_theft_detail", report_id=report_id))
        outcome = note if new_status in ("resolved", "closed") else t["outcome"]
        execute("UPDATE theft_reports SET status=%s, police_ref=%s, outcome=%s, assigned_to=COALESCE(assigned_to, %s) "
                "WHERE id=%s", (new_status, ref or None, outcome, g.user["id"], report_id))
        label = {"open": "Reported", "investigating": "Being checked by security", "referred": "Referred to barangay/police",
                 "resolved": "Resolved", "closed": "Closed"}
        if new_status != t["status"]:
            theft_log(report_id, f"Status: {label[new_status]}" + (f". {note}" if note and not internal else ""))
        if note and (internal or new_status == t["status"]):
            theft_log(report_id, ("Staff note: " if internal else "Update: ") + note, internal=internal)
        if ref and ref != (t["police_ref"] or ""):
            theft_log(report_id, f"Blotter number recorded: {ref}")
        if not internal and (new_status != t["status"] or note):
            notify(t["resident_id"], f"Update on your theft report #{report_id}: {label[new_status]}"
                   + (f" - {note}" if note else ""), f"/resident/theft/{report_id}")
        audit("theft.update", f"#{report_id} {new_status}" + (" (staff note)" if internal else ""))
        flash("Saved." + ("" if internal else " The resident was notified."), "success")
        return redirect(url_for("security_theft_detail", report_id=report_id))

    @app.route("/security/theft/<int:report_id>/take", methods=["POST"])
    @login_required("security")
    def security_theft_take(report_id):
        t = query("SELECT assigned_to FROM theft_reports WHERE id=%s", (report_id,), one=True)
        if not t:
            abort(404)
        execute("UPDATE theft_reports SET assigned_to=%s WHERE id=%s", (g.user["id"], report_id))
        theft_log(report_id, f"Taken over by {g.user['full_name']}", internal=True)
        flash("It's assigned to you now.", "success")
        return redirect(safe_back("security_theft"))

    # ---------- subdivision office: overview (read-only) ----------
    @app.route("/subdivision/theft")
    @login_required("subadmin")
    def sub_theft():
        status, search = arg("status", THEFT_STATUSES), arg("q")
        sql = ("SELECT t.*, r.full_name AS resident, r.address, a.full_name AS assignee FROM theft_reports t "
               "JOIN users r ON r.id=t.resident_id LEFT JOIN users a ON a.id=t.assigned_to WHERE 1=1")
        args = []
        if status:
            sql += " AND t.status=%s"; args.append(status)
        if search:
            sql += " AND (t.stolen_items LIKE %s OR t.location LIKE %s OR r.full_name LIKE %s)"; args += [like(search)] * 3
        rows = query(sql + f" ORDER BY t.created_at DESC LIMIT {LIST_LIMIT}", args)
        return render_template("subdivision/theft.html", rows=rows, status=status, q=search)
