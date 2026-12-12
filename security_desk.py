"""Security personnel: found items, lost reports, and verifying claims (several people may claim one item).

Found-item life cycle
  turnover  a resident logged something they found and still has to bring it to the guardhouse
  open      the item is at the guardhouse and listed for residents to claim
  claimed   at least one claim is waiting for in-person verification
  released  handed to a verified owner (ID type, name, notes and the deciding guard are recorded)
  closed    unclaimed and disposed of / donated, or never handed over (a note is required)
Every step is written to lost_found_history, which staff see as the item's timeline."""
import re

from flask import abort, flash, g, redirect, render_template, request, url_for

from common import (ID_TYPES, LIST_LIMIT, arg, audit, execute, lf_history, lf_log, like, login_required,
                    announce_lost_found, notify, notify_role, query, refresh_item_status, safe_back, save_image)

STATUS_FILTER = ("turnover", "open", "claimed", "released", "closed", "removed")


def notify_lost_matches(item_name, item_id):
    """Tell residents whose open lost report sounds like this found item."""
    words = [w for w in re.findall(r"[A-Za-z0-9]+", item_name) if len(w) > 3][:4]
    if not words:
        return 0
    clause = " OR ".join(["item_name LIKE %s OR description LIKE %s"] * len(words))
    args = []
    for w in words:
        args += [like(w), like(w)]
    rows = query(f"SELECT DISTINCT reported_by FROM lost_found WHERE kind='lost' AND status='open' AND ({clause}) LIMIT 10", args)
    for m in rows:
        notify(m["reported_by"], f"A found item may match your lost report: {item_name}", "/resident/lost-found")
    if rows:
        lf_log(item_id, f"{len(rows)} resident(s) with a similar lost report were notified")
    # theft reports too: a stolen item sometimes gets dumped and handed in
    tclause = " OR ".join(["stolen_items LIKE %s OR description LIKE %s"] * len(words))
    thefts = query(f"SELECT id, resident_id, assigned_to FROM theft_reports WHERE status IN ('open','investigating','referred') "
                   f"AND ({tclause}) LIMIT 10", args)
    for t in thefts:
        notify(t["resident_id"], f"An item handed in at the guardhouse may match your theft report: {item_name}",
               f"/resident/theft/{t['id']}")
        if t["assigned_to"]:
            notify(t["assigned_to"], f"Found item #{item_id} '{item_name}' may match theft report #{t['id']}",
                   f"/security/theft/{t['id']}")
    if thefts:
        lf_log(item_id, f"May match {len(thefts)} open theft report(s); those residents were notified")
    return len(rows)


def claims_for(item_ids):
    out = {}
    if item_ids:
        marks = ",".join(["%s"] * len(item_ids))
        for c in query("SELECT c.*, u.full_name, u.address, d.full_name AS decider FROM lost_found_claims c "
                       "JOIN users u ON u.id=c.claimant_id LEFT JOIN users d ON d.id=c.decided_by "
                       f"WHERE c.item_id IN ({marks}) ORDER BY c.created_at", list(item_ids)):
            out.setdefault(c["item_id"], []).append(c)
    return out


def register(app):
    register_assign(app)

    @app.route("/security")
    @login_required("security")
    def security_home():
        one = lambda sql: query(sql, one=True)["n"]
        stats = dict(
            turnover=one("SELECT COUNT(*) AS n FROM lost_found WHERE status='turnover'"),
            held=one("SELECT COUNT(*) AS n FROM lost_found WHERE kind='found' AND status IN ('open','claimed')"),
            claims=one("SELECT COUNT(*) AS n FROM lost_found_claims WHERE status='pending'"),
            released=one("SELECT COUNT(*) AS n FROM lost_found WHERE status='released'"),
            lost=one("SELECT COUNT(*) AS n FROM lost_found WHERE kind='lost' AND status='open'"),
            decided=one("SELECT COUNT(*) AS n FROM lost_found WHERE status='claimed' AND admin_decision IS NOT NULL"),
            expected=one("SELECT COUNT(*) AS n FROM visitors WHERE status='expected' AND expected_date=CURDATE()"),
            inside=one("SELECT COUNT(*) AS n FROM visitors WHERE status='inside'"),
            theft_open=one("SELECT COUNT(*) AS n FROM theft_reports WHERE status='open'"),
            theft_mine=query("SELECT COUNT(*) AS n FROM theft_reports WHERE assigned_to=%s AND status IN ('open','investigating')",
                             (g.user["id"],), one=True)["n"],
            lf_mine=query("SELECT COUNT(*) AS n FROM lost_found WHERE assigned_to=%s AND (status IN ('turnover','claimed') "
                          "OR (kind='lost' AND status='open'))", (g.user["id"],), one=True)["n"])
        claims = query("SELECT l.id, l.item_name, l.admin_decision, u.full_name AS claimant, c.created_at AS claimed_at "
                       "FROM lost_found_claims c JOIN lost_found l ON l.id=c.item_id JOIN users u ON u.id=c.claimant_id "
                       "WHERE c.status='pending' ORDER BY c.created_at LIMIT 6")
        turnover = query("SELECT l.id, l.item_name, l.location, l.created_at, u.full_name AS finder FROM lost_found l "
                         "JOIN users u ON u.id=l.reported_by WHERE l.status='turnover' ORDER BY l.created_at LIMIT 6")
        return render_template("security/home.html", stats=stats, claims=claims, turnover=turnover)

    @app.route("/security/found")
    @login_required("security")
    def security_found():
        search, kind = arg("q"), arg("kind", ("lost", "found"))
        status = arg("status", STATUS_FILTER)
        view = arg("view", ("claims", "turnover", "mine"))
        sql = ("SELECT l.*, r.full_name AS logged_by, r.role AS logged_role, rc.full_name AS received_name, "
               "asg.full_name AS assignee, "
               "(SELECT COUNT(*) FROM lost_found_claims c WHERE c.item_id=l.id AND c.status='pending') AS n_claims "
               "FROM lost_found l JOIN users r ON r.id=l.reported_by LEFT JOIN users rc ON rc.id=l.received_by "
               "LEFT JOIN users asg ON asg.id=l.assigned_to WHERE l.status<>'removed'")
        args = []
        if view == "mine":
            sql += (" AND l.assigned_to=%s AND (l.status IN ('turnover','claimed') OR (l.kind='lost' AND l.status='open'))")
            args.append(g.user["id"])
        if view == "claims":
            sql += " AND l.status='claimed'"
        elif view == "turnover":
            sql += " AND l.status='turnover'"
        if search:
            sql += (" AND (l.item_name LIKE %s OR l.description LIKE %s OR l.location LIKE %s "
                    "OR l.finder_name LIKE %s OR CAST(l.id AS CHAR)=%s)"); args += [like(search)] * 4 + [search]
        if kind:
            sql += " AND l.kind=%s"; args.append(kind)
        if status:
            sql += " AND l.status=%s"; args.append(status)
        sql += f" ORDER BY (l.status='claimed') DESC, (l.status='turnover') DESC, l.created_at DESC LIMIT {LIST_LIMIT}"
        rows = query(sql, args)
        return render_template("security/found.html", rows=rows, claims_by=claims_for([r["id"] for r in rows]),
                               q=search, kind=kind, status=status, view=view, id_types=ID_TYPES)

    @app.route("/security/items/<int:item_id>")
    @login_required("security")
    def security_item(item_id):
        item = query("SELECT l.*, r.full_name AS logged_by, r.role AS logged_role, rc.full_name AS received_name, "
                     "asg.full_name AS assignee, "
                     "rel.full_name AS releaser FROM lost_found l JOIN users r ON r.id=l.reported_by "
                     "LEFT JOIN users asg ON asg.id=l.assigned_to "
                     "LEFT JOIN users rc ON rc.id=l.received_by LEFT JOIN users rel ON rel.id=l.released_by "
                     "WHERE l.id=%s", (item_id,), one=True)
        if not item:
            abort(404)
        return render_template("security/item.html", r=item, claims=claims_for([item_id]).get(item_id, []),
                               history=lf_history(item_id), id_types=ID_TYPES)

    @app.route("/security/found/new", methods=["POST"])
    @login_required("security")
    def security_found_new():
        f = {k: request.form.get(k, "").strip() for k in
             ("item_name", "description", "location", "finder_name", "hidden_detail")}
        if not f["item_name"] or len(f["description"]) < 5:
            flash("Give the item a name and describe it.", "error")
            return redirect(url_for("security_found"))
        try:
            up = request.files.get("photo")
            photo = save_image(up) if up and up.filename else None
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("security_found"))
        # reported_by = the guard who logged it; received_by = the guard who has it at the desk (same person here)
        lid = execute("INSERT INTO lost_found (reported_by, handled_by, assigned_to, received_by, received_at, kind, item_name, "
                      "description, location, finder_name, photo, hidden_detail) "
                      "VALUES (%s,%s,%s,%s,NOW(),'found',%s,%s,%s,%s,%s,%s)",
                      (g.user["id"], g.user["id"], g.user["id"], g.user["id"], f["item_name"][:120], f["description"],
                       f["location"][:160], f["finder_name"][:120] or None, photo, f["hidden_detail"][:300] or None))
        lf_log(lid, "Recorded at the guardhouse" + (f" (handed in by {f['finder_name'][:80]})" if f["finder_name"] else ""))
        notify_lost_matches(f["item_name"], lid)
        announce_lost_found(f"Found at the guardhouse: {f['item_name']}. Is it yours? Check Lost & found.", g.user["id"])
        audit("lostfound.record_found", f"#{lid} {f['item_name']}")
        flash("Found item recorded and listed for residents.", "success")
        return redirect(url_for("security_item", item_id=lid))

    @app.route("/security/found/<int:item_id>/receive", methods=["POST"])
    @login_required("security")
    def security_receive(item_id):
        """A resident logged a found item: confirm it reached the guardhouse (or close it if it never arrived)."""
        item = query("SELECT * FROM lost_found WHERE id=%s AND status='turnover'", (item_id,), one=True)
        if not item:
            flash("That item isn't waiting to be handed over.", "error")
            return redirect(safe_back("security_found"))
        if request.form.get("action") == "not_received":
            note = request.form.get("note", "").strip()[:300]
            if len(note) < 5:
                flash("Say why the item is being closed (at least 5 characters).", "error")
                return redirect(safe_back("security_found"))
            execute("UPDATE lost_found SET status='closed', close_note=%s, handled_by=%s WHERE id=%s",
                    (note, g.user["id"], item_id))
            lf_log(item_id, f"Closed without receiving the item: {note}")
            notify(item["reported_by"], f"Your found-item post '{item['item_name']}' was closed by security: {note}"[:255],
                   "/resident/lost-found")
            audit("lostfound.not_received", f"#{item_id} {item['item_name']}: {note}")
            flash("Closed. The resident was told.", "success")
            return redirect(safe_back("security_found"))
        hidden = request.form.get("hidden_detail", "").strip()[:300] or item["hidden_detail"]
        execute("UPDATE lost_found SET status='open', received_by=%s, received_at=NOW(), handled_by=%s, hidden_detail=%s, "
                "assigned_to=COALESCE(assigned_to, %s) WHERE id=%s", (g.user["id"], g.user["id"], hidden, g.user["id"], item_id))
        lf_log(item_id, "Received at the guardhouse and listed for claiming")
        notify(item["reported_by"], f"Thank you! Security received '{item['item_name']}' and will return it to its owner.",
               "/resident/lost-found")
        notify_lost_matches(item["item_name"], item_id)
        announce_lost_found(f"Found at the guardhouse: {item['item_name']}. Is it yours? Check Lost & found.", item["reported_by"])
        audit("lostfound.receive", f"#{item_id} {item['item_name']}")
        flash("Item received and now listed for residents to claim.", "success")
        return redirect(safe_back("security_found"))

    @app.route("/security/found/<int:item_id>/hidden", methods=["POST"])
    @login_required("security")
    def security_hidden_detail(item_id):
        if not query("SELECT id FROM lost_found WHERE id=%s AND kind='found'", (item_id,), one=True):
            abort(404)
        detail = request.form.get("hidden_detail", "").strip()[:300] or None
        execute("UPDATE lost_found SET hidden_detail=%s WHERE id=%s", (detail, item_id))
        lf_log(item_id, "Staff-only verification detail updated")
        flash("Saved. Only staff can see this detail.", "success")
        return redirect(url_for("security_item", item_id=item_id))

    @app.route("/security/found/<int:item_id>/release", methods=["POST"])
    @login_required("security")
    def security_release(item_id):
        item = query("SELECT * FROM lost_found WHERE id=%s", (item_id,), one=True)
        if not item:
            abort(404)
        claim_id = request.form.get("claim_id", "")
        claim = query("SELECT c.*, u.full_name FROM lost_found_claims c JOIN users u ON u.id=c.claimant_id "
                      "WHERE c.id=%s AND c.item_id=%s AND c.status='pending'", (claim_id, item_id), one=True) \
            if claim_id.isdigit() else None
        id_type = request.form.get("id_type", "")
        released_to = request.form.get("released_to", "").strip()[:120]
        notes = request.form.get("verification_notes", "").strip()[:1000]
        # The verification steps are required, not optional: the server refuses a release without all of them.
        if item["status"] != "claimed" or item["kind"] != "found" or not claim:
            flash("Choose the pending claim that passed verification.", "error")
        elif id_type not in ID_TYPES or not released_to or len(notes) < 5:
            flash("Record which ID was shown, who it was released to, and your verification notes.", "error")
        elif not (request.form.get("confirm_id") and request.form.get("confirm_details")):
            flash("Tick both checks: the ID matches the person, and their description matches the item.", "error")
        else:
            execute("UPDATE lost_found SET status='released', id_checked=%s, released_to=%s, verification_notes=%s, "
                    "released_at=NOW(), released_by=%s, handled_by=%s, referred=0 WHERE id=%s",
                    (id_type, released_to, notes, g.user["id"], g.user["id"], item_id))
            execute("UPDATE lost_found_claims SET status='released', decided_by=%s, decided_at=NOW(), decision_note=%s "
                    "WHERE id=%s", (g.user["id"], notes[:500], claim["id"]))
            others = query("SELECT claimant_id FROM lost_found_claims WHERE item_id=%s AND status='pending'", (item_id,))
            for other in others:
                notify(other["claimant_id"], f"Your claim on '{item['item_name']}' was not approved: the item was "
                                             "released to another claimant after verification.", "/resident/lost-found")
            execute("UPDATE lost_found_claims SET status='rejected', decided_by=%s, decided_at=NOW(), decision_note=%s "
                    "WHERE item_id=%s AND status='pending'",
                    (g.user["id"], "The item was released to another claimant after verification.", item_id))
            notify(claim["claimant_id"], f"Your claim was verified and '{item['item_name']}' has been released to you.",
                   "/resident/lost-found")
            lf_log(item_id, f"Released to {released_to} after checking a {id_type} (claim #{claim['id']}). "
                            f"Notes: {notes[:250]}" + (f". {len(others)} other claim(s) closed." if others else ""))
            if item["reported_by"] != g.user["id"] and query("SELECT id FROM users WHERE id=%s AND role='resident'",
                                                              (item["reported_by"],), one=True):
                notify(item["reported_by"], f"The item you found ('{item['item_name']}') is back with its owner. Thank you!",
                       "/resident/lost-found")
            audit("lostfound.release", f"#{item_id} {item['item_name']} to {released_to} ({id_type})")
            flash("Item released and the record saved. The other claimants were told.", "success")
        return redirect(safe_back("security_found"))

    @app.route("/security/claims/<int:claim_id>/reject", methods=["POST"])
    @login_required("security")
    def security_reject(claim_id):
        c = query("SELECT c.*, l.item_name, u.full_name FROM lost_found_claims c JOIN lost_found l ON l.id=c.item_id "
                  "JOIN users u ON u.id=c.claimant_id WHERE c.id=%s AND c.status='pending'", (claim_id,), one=True)
        reason = request.form.get("reason", "").strip()[:500]
        if not c:
            flash("There's no pending claim like that.", "error")
        elif len(reason) < 5:
            flash("Give a short reason so the resident understands.", "error")
        else:
            execute("UPDATE lost_found_claims SET status='rejected', decided_by=%s, decided_at=NOW(), decision_note=%s WHERE id=%s",
                    (g.user["id"], reason, claim_id))
            refresh_item_status(c["item_id"])
            lf_log(c["item_id"], f"Claim #{claim_id} by {c['full_name']} rejected: {reason}")
            notify(c["claimant_id"], f"Your claim on '{c['item_name']}' was not verified: {reason}"[:255], "/resident/lost-found")
            audit("lostfound.reject_claim", f"#{c['item_id']} {c['item_name']}: {reason}")
            flash("Claim rejected." + (" The item is available again." if not query(
                "SELECT id FROM lost_found_claims WHERE item_id=%s AND status='pending'", (c["item_id"],)) else ""), "success")
        return redirect(safe_back("security_found"))

    @app.route("/security/found/<int:item_id>/refer", methods=["POST"])
    @login_required("security")
    def security_refer(item_id):
        """Competing claims that can't be settled at the desk: hold the item and ask the subdivision office."""
        item = query("SELECT item_name FROM lost_found WHERE id=%s AND status='claimed'", (item_id,), one=True)
        note = request.form.get("note", "").strip()[:300]
        if not item:
            flash("That item has no pending claims.", "error")
        elif len(note) < 5:
            flash("Explain what needs deciding (at least 5 characters).", "error")
        else:
            execute("UPDATE lost_found SET referred=1, admin_decision=NULL WHERE id=%s", (item_id,))
            lf_log(item_id, f"Referred to the subdivision administrator: {note}")
            notify_role("subadmin", f"Security needs a decision on competing claims for '{item['item_name']}': {note}"[:255],
                        f"/subdivision/lost-found/{item_id}")
            audit("lostfound.refer", f"#{item_id} {item['item_name']}: {note}")
            flash("The subdivision administrator was notified. Keep the item at the guardhouse until they respond.", "success")
        return redirect(safe_back("security_found"))

    @app.route("/security/found/<int:item_id>/close", methods=["POST"])
    @login_required("security")
    def security_close_lost(item_id):
        """Close a resident's lost report (found elsewhere, or no longer needed)."""
        item = query("SELECT reported_by, item_name FROM lost_found WHERE id=%s AND kind='lost' AND status='open'",
                     (item_id,), one=True)
        if item:
            note = request.form.get("note", "").strip()[:300] or None
            execute("UPDATE lost_found SET status='closed', handled_by=%s, close_note=%s WHERE id=%s",
                    (g.user["id"], note, item_id))
            lf_log(item_id, "Lost report closed by security" + (f": {note}" if note else ""))
            notify(item["reported_by"], f"Your lost report '{item['item_name']}' was closed by security"
                   + (f": {note}" if note else "."), "/resident/lost-found")
            audit("lostfound.close", f"#{item_id}")
            flash("Lost report closed.", "success")
        return redirect(safe_back("security_found"))

    @app.route("/security/found/<int:item_id>/close-found", methods=["POST"])
    @login_required("security")
    def security_close_found(item_id):
        """An unclaimed found item leaves the guardhouse (donated, disposed of, handed to the barangay...)."""
        item = query("SELECT item_name FROM lost_found WHERE id=%s AND kind='found' AND status='open'", (item_id,), one=True)
        note = request.form.get("note", "").strip()[:300]
        if not item:
            flash("Only an unclaimed item with no pending claims can be closed.", "error")
        elif len(note) < 5:
            flash("Record what happened to the item (at least 5 characters).", "error")
        else:
            execute("UPDATE lost_found SET status='closed', close_note=%s, handled_by=%s WHERE id=%s",
                    (note, g.user["id"], item_id))
            lf_log(item_id, f"Closed as unclaimed: {note}")
            audit("lostfound.close_found", f"#{item_id} {item['item_name']}: {note}")
            flash("Item closed and taken off the residents' list.", "success")
        return redirect(safe_back("security_found"))


def register_assign(app):
    @app.route("/security/items/<int:item_id>/take", methods=["POST"])
    @login_required("security")
    def security_take(item_id):
        """Guards share the desk: anyone can take over an item (e.g. when the assigned guard is off duty)."""
        item = query("SELECT item_name, assigned_to FROM lost_found WHERE id=%s", (item_id,), one=True)
        if not item:
            abort(404)
        execute("UPDATE lost_found SET assigned_to=%s WHERE id=%s", (g.user["id"], item_id))
        lf_log(item_id, f"Taken over by {g.user['full_name']}")
        if item["assigned_to"] and item["assigned_to"] != g.user["id"]:
            notify(item["assigned_to"], f"{g.user['full_name']} took over '{item['item_name']}'.", f"/security/items/{item_id}")
        flash("It's assigned to you now.", "success")
        return redirect(url_for("security_item", item_id=item_id))
