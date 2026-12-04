"""Community board: urgent alerts, notices, and activities/events. Every active account can read it.

  alert    : urgent and time-limited (water interruption, flooding, road closure). Notifies every account and shows
             a banner on every page until the person acknowledges it or it expires. NOT an emergency dispatch.
  notice   : routine information (rules, schedules, reminders). Can ask residents to acknowledge.
  activity : clean-up drives, meetings, events, with date, time and venue. Can collect RSVPs (going / interested).
The Subdivision Administrator writes posts on /subdivision/announcements (subadmin.py)."""
from datetime import date

from flask import abort, flash, g, redirect, render_template, request, url_for

from common import ANN_KINDS, LIST_LIMIT, LIVE_ANN, arg, audit, execute, like, login_required, query, safe_back


def live_post(ann_id):
    a = query(f"SELECT a.* FROM announcements a WHERE a.id=%s AND {LIVE_ANN}", (ann_id,), one=True)
    if not a:
        abort(404)
    return a


def register(app):
    @app.route("/announcements")
    @login_required()
    def community_board():
        me = g.user["id"]
        search, kind = arg("q"), arg("kind", ANN_KINDS)
        when = arg("when", ("upcoming", "past"))
        sql = ("SELECT a.*, "
               "(SELECT COUNT(*) FROM announcement_rsvps r WHERE r.announcement_id=a.id AND r.response='going') AS n_going, "
               "(SELECT COUNT(*) FROM announcement_rsvps r WHERE r.announcement_id=a.id AND r.response='interested') AS n_interested, "
               "(SELECT r.response FROM announcement_rsvps r WHERE r.announcement_id=a.id AND r.user_id=%s) AS my_rsvp, "
               "(SELECT 1 FROM announcement_acks k WHERE k.announcement_id=a.id AND k.user_id=%s) AS my_ack "
               f"FROM announcements a WHERE {LIVE_ANN}")
        args = [me, me]
        if search:
            sql += " AND (a.title LIKE %s OR a.body LIKE %s OR a.venue LIKE %s)"; args += [like(search)] * 3
        if kind:
            sql += " AND a.kind=%s"; args.append(kind)
        if when == "upcoming":
            sql += " AND a.kind='activity' AND a.event_date >= CURDATE()"
        elif when == "past":
            sql += " AND a.kind='activity' AND a.event_date < CURDATE()"
        # alerts first, then pinned, then upcoming events by date, then newest
        sql += (" ORDER BY a.kind='alert' DESC, a.pinned DESC, "
                "(a.kind='activity' AND a.event_date >= CURDATE()) DESC, "
                "CASE WHEN a.kind='activity' AND a.event_date >= CURDATE() THEN a.event_date END, "
                f"a.created_at DESC LIMIT {LIST_LIMIT}")
        rows = query(sql, args)
        return render_template("board.html", rows=rows, q=search, kind=kind, when=when, now_date=date.today())

    @app.route("/resident/announcements")
    @login_required("resident")
    def resident_announcements():
        """Old address, kept so bookmarks and old notifications still work."""
        args = request.args.to_dict()
        if args.get("kind") == "announcement":
            args["kind"] = "notice"
        return redirect(url_for("community_board", **args))

    @app.route("/announcements/<int:ann_id>/ack", methods=["POST"])
    @login_required()
    def board_ack(ann_id):
        a = live_post(ann_id)
        execute("INSERT IGNORE INTO announcement_acks (announcement_id, user_id) VALUES (%s,%s)", (ann_id, g.user["id"]))
        if a["requires_ack"]:
            flash("Thanks, your acknowledgment was recorded.", "success")
        return redirect(safe_back("community_board"))

    @app.route("/announcements/<int:ann_id>/rsvp", methods=["POST"])
    @login_required()
    def board_rsvp(ann_id):
        a = live_post(ann_id)
        response = request.form.get("response", "")
        if a["kind"] != "activity" or not a["rsvp_enabled"]:
            flash("This post doesn't take RSVPs.", "error")
        elif a["event_date"] and a["event_date"] < date.today():
            flash("This activity has already happened.", "info")
        elif response == "clear":
            execute("DELETE FROM announcement_rsvps WHERE announcement_id=%s AND user_id=%s", (ann_id, g.user["id"]))
            flash("Your RSVP was removed.", "success")
        elif response in ("going", "interested"):
            execute("INSERT INTO announcement_rsvps (announcement_id, user_id, response) VALUES (%s,%s,%s) "
                    "ON DUPLICATE KEY UPDATE response=VALUES(response), updated_at=NOW()", (ann_id, g.user["id"], response))
            audit("activity.rsvp", f"#{ann_id} {response}")
            flash("See you there!" if response == "going" else "Marked as interested. We'll keep you posted.", "success")
        else:
            abort(400, "Unknown RSVP.")
        return redirect(safe_back("community_board"))
