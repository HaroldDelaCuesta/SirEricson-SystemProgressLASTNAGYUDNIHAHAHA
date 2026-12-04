"""Resident onboarding and verification.

Flow:  sign up (pending) -> office checks Phase/Block/Lot -> approved (active)  or  rejected with a reason
       -> applicant corrects details and resubmits (pending again) -> ...
Applicants can log in the whole time, but only see /account/status (see limit_unapproved in app.py).
Subdivision Administrators review residents; System Administrators can review anyone."""
from flask import Response, abort, flash, g, redirect, render_template, request, url_for

from common import (APP_NAME, LIST_LIMIT, PUBLIC_URL, RESIDENCY_TYPES, arg, audit, compose_address, execute,
                    get_setting, like, login_required, notify, notify_role, query, read_lot_fields, safe_back,
                    MATCH_TEXT, clean_lot_part, lot_key, masterlist_match, name_key)
from mailer import account_email, send_mail_safe


def same_lot_accounts(user):
    """Other accounts registered at the same Phase/Block/Lot. Helps the office spot typos or a second household."""
    if not (user.get("block") and user.get("lot")):
        return []
    return query("SELECT id, full_name, status, residency FROM users WHERE role='resident' AND id<>%s "
                 "AND COALESCE(phase,'')=COALESCE(%s,'') AND block=%s AND lot=%s ORDER BY status, full_name",
                 (user["id"], user.get("phase"), user["block"], user["lot"]))


def review_account(user_id, action, note=""):
    """Sign-up decisions. Returns (ok, message).
    Residents go through two steps, as the subdivision office is the one that actually knows its residents:
      1. Subdivision Administrator: 'verify' (residency confirmed, ideally against the masterlist) or 'reject'
      2. System Administrator:      'approve' (activate the account) or 'reject'
    The System Administrator cannot activate a resident the subdivision office hasn't verified."""
    target = query("SELECT * FROM users WHERE id=%s", (user_id,), one=True)
    if not target:
        abort(404)
    role = g.user["role"]
    if role == "subadmin" and target["role"] != "resident":
        abort(403)
    site = get_setting("site_name", APP_NAME)
    note = (note or "").strip()[:500]
    resident = target["role"] == "resident"

    if action == "reject":
        allowed = ("pending",) if role == "subadmin" else ("pending", "verified")
        if target["status"] not in allowed:
            return False, f"{target['full_name']} is not waiting for review."
        if len(note) < 5:
            return False, "Write a short reason the applicant can act on (at least 5 characters)."
        execute("UPDATE users SET status='rejected', review_note=%s, reviewed_by=%s, reviewed_at=NOW(), "
                "verified_by=NULL, verified_at=NULL WHERE id=%s", (note, g.user["id"], user_id))
        notify(user_id, f"Your sign-up needs changes: {note}"[:255], "/account/status")
        subject, body = account_email("rejected", target, site, f"{PUBLIC_URL}/login", note)
        send_mail_safe(target["email"], subject, body, user_id, "/review")
        audit("account.reject", f"{target['username']}: {note}")
        return True, f"{target['full_name']} was told what to fix."

    if action == "verify":                                  # step 1, Subdivision Administrator
        if role != "subadmin":
            abort(403)
        if target["status"] != "pending":
            return False, f"{target['full_name']} is not waiting for verification."
        match = masterlist_match(target)
        auto = MATCH_TEXT[match["level"]][0]
        execute("UPDATE users SET status='verified', verified_by=%s, verified_at=NOW(), verify_note=%s WHERE id=%s",
                (g.user["id"], (note or auto)[:300], user_id))
        notify(user_id, "The subdivision office confirmed you live here. The System Administrator will activate "
                        "your account shortly.", "/account/status")
        notify_role("sysadmin", f"Resident verified by the subdivision office, ready to activate: {target['full_name']}",
                    "/system/accounts?status=verified")
        audit("account.verify", f"{target['username']} ({target['address']}): {auto}" + (f" - {note}" if note else ""))
        return True, f"{target['full_name']} is verified. The System Administrator was asked to activate the account."

    if action == "approve":                                 # step 2, System Administrator
        if role != "sysadmin":
            abort(403)
        ready = "verified" if resident else "pending"
        if target["status"] != ready:
            if resident and target["status"] == "pending":
                return False, (f"{target['full_name']} hasn't been verified by the subdivision office yet. "
                               "Residents must be verified there first.")
            return False, f"{target['full_name']} is not waiting for activation."
        execute("UPDATE users SET status='active', review_note=NULL, reviewed_by=%s, reviewed_at=NOW() WHERE id=%s",
                (g.user["id"], user_id))
        notify(user_id, "Welcome! Your account is active. You now have full access.", "/")
        subject, body = account_email("approved", target, site, f"{PUBLIC_URL}/login")
        send_mail_safe(target["email"], subject, body, user_id, "/review")
        audit("account.activate", f"{target['username']} ({target['address'] or 'no address'})")
        return True, f"{target['full_name']} is now active and was emailed."
    abort(400, "Unknown action.")


def register(app):
    # ---------- the applicant's own page ----------
    @app.route("/account/status", methods=["GET", "POST"])
    @login_required()
    def account_status():
        me = query("SELECT * FROM users WHERE id=%s", (g.user["id"],), one=True)
        if me["status"] == "active":
            return redirect(url_for("index"))
        if request.method == "POST" and me["status"] == "verified":
            flash("Your residency is already verified. Contact the subdivision office if something needs changing.", "info")
            return redirect(url_for("account_status"))
        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()[:120]
            phone = request.form.get("phone", "").strip()[:30]
            lot, error = read_lot_fields(request.form)
            if not full_name:
                error = "Enter your full name."
            if error:
                flash(error, "error")
                me.update(lot, full_name=full_name, phone=phone)
            else:
                address = compose_address(lot["phase"], lot["block"], lot["lot"], lot["street"])
                resubmit = me["status"] == "rejected"
                execute("UPDATE users SET full_name=%s, phone=%s, address=%s, phase=%s, block=%s, lot=%s, street=%s, "
                        "residency=%s, status='pending', submitted_at=IF(%s, NOW(), submitted_at) WHERE id=%s",
                        (full_name, phone, address, lot["phase"] or None, lot["block"], lot["lot"],
                         lot["street"] or None, lot["residency"], 1 if resubmit else 0, me["id"]))
                audit("account.resubmit" if resubmit else "account.update_application", address)
                if resubmit:
                    text = f"Resident sign-up sent again after corrections: {full_name} ({address})"
                    notify_role("subadmin", text[:255], "/subdivision/residents")
                flash("Sent again for verification." if resubmit else "Details updated.", "success")
                return redirect(url_for("account_status"))
        return render_template("account_status.html", me=me, residency_types=RESIDENCY_TYPES)

    # ---------- Subdivision Administrator: resident verification queue ----------
    @app.route("/subdivision/residents")
    @login_required("subadmin")
    def sub_residents():
        view = arg("view", ("pending", "verified", "rejected", "active", "inactive"), "pending")
        search = arg("q")
        sql = ("SELECT u.*, r.full_name AS reviewer FROM users u LEFT JOIN users r ON r.id=u.reviewed_by "
               "WHERE u.role='resident' AND u.status=%s")
        args = [view]
        if search:
            sql += " AND (u.full_name LIKE %s OR u.email LIKE %s OR u.address LIKE %s OR u.username LIKE %s)"
            args += [like(search)] * 4
        order = "u.submitted_at" if view == "pending" else "u.full_name"
        rows = query(sql + f" ORDER BY {order} LIMIT {LIST_LIMIT}", args)
        if view in ("pending", "verified", "rejected"):
            for r in rows:
                r["same_lot"] = same_lot_accounts(r)
                r["match"] = masterlist_match(r)
        counts = {r["status"]: r["n"] for r in query(
            "SELECT status, COUNT(*) AS n FROM users WHERE role='resident' GROUP BY status")}
        return render_template("subdivision/residents.html", rows=rows, view=view, q=search, counts=counts,
                               residency_types=RESIDENCY_TYPES)

    register_masterlist(app)

    @app.route("/subdivision/residents/<int:user_id>/review", methods=["POST"])
    @login_required("subadmin")
    def sub_resident_review(user_id):
        ok, message = review_account(user_id, request.form.get("action", ""), request.form.get("note", ""))
        flash(message, "success" if ok else "error")
        return redirect(safe_back("sub_residents"))


# ---------- residents' masterlist (the HOA list sign-ups are checked against) ----------
def parse_masterlist(text):
    """Rows of 'phase, block, lot, full name[, note]' or 'block, lot, full name'. Comma, tab or semicolon separated
    (so it can be pasted straight from Excel). Returns (rows, problems)."""
    import csv
    import io
    rows, problems = [], []
    for n, line in enumerate(text.splitlines(), start=1):
        # decide per line, so rows pasted from Excel (tabs) and typed rows (commas) can be mixed
        delim = "\t" if "\t" in line else (";" if line.count(";") > line.count(",") else ",")
        cols = [c.strip() for c in next(csv.reader(io.StringIO(line), delimiter=delim), [])]
        if not any(cols):
            continue
        if n == 1 and any(c.lower() in ("block", "blk", "lot", "name", "full name") for c in cols):
            continue                                            # header row
        if len(cols) >= 4:
            phase, block, lot, name, note = (cols + [""])[:5]
        elif len(cols) == 3:
            phase, (block, lot, name), note = "", cols, ""
        else:
            problems.append(f"line {n}: needs block, lot and name")
            continue
        parts = [clean_lot_part(phase), clean_lot_part(block), clean_lot_part(lot)]
        if None in parts or not parts[1] or not parts[2] or len(name) < 3:
            problems.append(f"line {n}: '{', '.join(cols)[:60]}'")
            continue
        rows.append(dict(phase=parts[0], block=parts[1], lot=parts[2], full_name=" ".join(name.split())[:120],
                         note=note[:160]))
    return rows, problems


def add_masterlist_rows(rows):
    """Insert, skipping people already listed at the same lot. Returns how many were added."""
    added = 0
    for r in rows:
        bl, ph = lot_key(r["block"]) + "-" + lot_key(r["lot"]), lot_key(r["phase"])
        existing = query("SELECT full_name FROM resident_masterlist WHERE bl_key=%s AND phase_key=%s", (bl, ph))
        if any(name_key(e["full_name"]) == name_key(r["full_name"]) for e in existing):
            continue
        execute("INSERT INTO resident_masterlist (phase, block, lot, full_name, note, phase_key, bl_key, added_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (r["phase"] or None, r["block"], r["lot"], r["full_name"],
                                                     r["note"] or None, ph, bl, g.user["id"]))
        added += 1
    return added


def register_masterlist(app):
    @app.route("/subdivision/masterlist")
    @login_required("subadmin")
    def sub_masterlist():
        search = arg("q")
        sql, args = "SELECT m.*, u.full_name AS adder FROM resident_masterlist m LEFT JOIN users u ON u.id=m.added_by", []
        if search:
            sql += " WHERE m.full_name LIKE %s OR m.block LIKE %s OR m.lot LIKE %s OR m.note LIKE %s"
            args = [like(search)] * 4
        if request.args.get("format") == "csv":                 # download a copy (backup or editing in Excel)
            import csv
            import io
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(["phase", "block", "lot", "full name", "note"])
            for r in query(sql + " ORDER BY m.phase_key, m.bl_key, m.full_name", args):
                w.writerow([r["phase"] or "", r["block"], r["lot"], r["full_name"], r["note"] or ""])
            audit("masterlist.export", f"{search or 'all'}")
            return Response(out.getvalue(), mimetype="text/csv",
                            headers={"Content-Disposition": "attachment; filename=residents-masterlist.csv"})
        rows = query(sql + f" ORDER BY m.phase_key, LENGTH(m.bl_key), m.bl_key, m.full_name LIMIT {LIST_LIMIT}", args)
        total = query("SELECT COUNT(*) AS n FROM resident_masterlist", one=True)["n"]
        return render_template("subdivision/masterlist.html", rows=rows, q=search, total=total)

    @app.route("/subdivision/masterlist/add", methods=["POST"])
    @login_required("subadmin")
    def sub_masterlist_add():
        f = {k: request.form.get(k, "").strip() for k in ("phase", "block", "lot", "full_name", "note")}
        rows, problems = parse_masterlist(",".join(f[k].replace(",", " ") for k in ("phase", "block", "lot", "full_name", "note")))
        if problems or not rows:
            flash("Enter a Block, a Lot and the person's full name (letters, numbers, - or / only for Phase/Block/Lot).", "error")
        elif add_masterlist_rows(rows):
            audit("masterlist.add", f"{rows[0]['full_name']} ({compose_address(f['phase'], f['block'], f['lot'])})")
            flash(f"Added {rows[0]['full_name']}.", "success")
        else:
            flash(f"{rows[0]['full_name']} is already on the list at that lot.", "info")
        return redirect(url_for("sub_masterlist"))

    @app.route("/subdivision/masterlist/import", methods=["POST"])
    @login_required("subadmin")
    def sub_masterlist_import():
        text = request.form.get("rows", "")
        upload = request.files.get("file")
        if upload and upload.filename:
            raw = upload.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                flash("That file is too large (2 MB at most).", "error")
                return redirect(url_for("sub_masterlist"))
            for enc in ("utf-8-sig", "cp1252"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
        rows, problems = parse_masterlist(text)
        if not rows:
            flash("Nothing to import. Use one person per line: phase, block, lot, full name (phase can be left empty).", "error")
            return redirect(url_for("sub_masterlist"))
        added = add_masterlist_rows(rows[:5000])
        audit("masterlist.import", f"{added} added, {len(rows) - added} already listed, {len(problems)} skipped")
        msg = f"Imported {added} resident(s)."
        if len(rows) > added:
            msg += f" {len(rows) - added} were already on the list."
        if problems:
            msg += f" Skipped {len(problems)} line(s) that couldn't be read: " + "; ".join(problems[:5])
        flash(msg, "success" if added else "info")
        return redirect(url_for("sub_masterlist"))

    @app.route("/subdivision/masterlist/<int:entry_id>/delete", methods=["POST"])
    @login_required("subadmin")
    def sub_masterlist_delete(entry_id):
        row = query("SELECT full_name, block, lot FROM resident_masterlist WHERE id=%s", (entry_id,), one=True)
        if row:
            execute("DELETE FROM resident_masterlist WHERE id=%s", (entry_id,))
            audit("masterlist.delete", f"{row['full_name']} (Block {row['block']}, Lot {row['lot']})")
            flash(f"Removed {row['full_name']} from the masterlist.", "success")
        return redirect(safe_back("sub_masterlist"))
