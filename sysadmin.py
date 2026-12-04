"""System administrator: accounts, roles, passwords, settings, error log, audit log, sessions, backup."""
import hashlib
import os
import re
import secrets
from datetime import datetime

from flask import (Response, abort, flash, g, redirect, render_template, request, session,
                   stream_with_context, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from common import (APP_NAME, IDLE_TIMEOUT, LIST_LIMIT, ROLE_LABELS, UPLOAD_DIR, save_image, arg, audit, date_arg, drop_user_sessions,
                    execute, get_conn, get_setting, like, log_event, login_required, notify, notify_role,
                    password_problem, query, safe_back)
from onboarding import review_account, same_lot_accounts
from common import auto_assign_report, map_config, masterlist_match

SCHEMA_VERSION = 7      # bump together with a new upgrade_vN.sql


def release_open_tasks(user_id, name):
    """A deactivated maintenance worker's unfinished tasks go back to the office instead of getting stuck."""
    tasks = query("SELECT id, resident_id FROM maintenance_requests WHERE assigned_to=%s "
                  "AND status IN ('pending','in_progress')", (user_id,))
    for t in tasks:
        execute("UPDATE maintenance_requests SET assigned_to=NULL, assigned_at=NULL, auto_assigned=0, status='pending' "
                "WHERE id=%s", (t["id"],))
        log_event(t["id"], f"Returned to the office: {name}'s account was deactivated")
    left = [t for t in tasks if not auto_assign_report(t["id"], "Reassigned automatically")]
    if left:
        notify_role("subadmin", f"{len(left)} task(s) need reassigning: {name}'s account was deactivated.",
                    "/subdivision/reports?view=unassigned")
    return len(tasks), len(tasks) - len(left)


def register(app):
    # ---------- dashboard ----------
    @app.route("/system")
    @login_required("sysadmin")
    def sys_dashboard():
        counts = {r["role"]: r["n"] for r in query(
            "SELECT role, COUNT(*) AS n FROM users WHERE status='active' GROUP BY role")}
        stats = dict(
            counts=counts, total=sum(counts.values()),
            pending=query("SELECT COUNT(*) AS n FROM users WHERE status='verified' OR (status='pending' AND role<>'resident')",
                          one=True)["n"],
            at_office=query("SELECT COUNT(*) AS n FROM users WHERE status='pending' AND role='resident'", one=True)["n"],
            inactive=query("SELECT COUNT(*) AS n FROM users WHERE status='inactive'", one=True)["n"],
            errors=query("SELECT COUNT(*) AS n FROM system_errors "
                         "WHERE created_at >= NOW() - INTERVAL 7 DAY", one=True)["n"],
            online=query("SELECT COUNT(DISTINCT user_id) AS n FROM user_sessions "
                         "WHERE last_seen >= NOW() - INTERVAL %s SECOND", (IDLE_TIMEOUT,), one=True)["n"],
            failed_logins=query("SELECT COUNT(*) AS n FROM login_history WHERE success=0 "
                                "AND created_at >= NOW() - INTERVAL 1 DAY", one=True)["n"],
        )
        pending = query("SELECT u.id, u.full_name, u.address, u.email, u.created_at, u.submitted_at, u.residency, u.phase, "
                        "u.block, u.lot, u.verified_at, u.verify_note, v.full_name AS verifier FROM users u "
                        "LEFT JOIN users v ON v.id=u.verified_by WHERE u.status='verified' OR (u.status='pending' AND u.role<>'resident') "
                        "ORDER BY u.verified_at LIMIT 8")
        try:
            schema = int(get_setting("schema_version", "0") or 0)
        except ValueError:
            schema = 0
        stats["schema_ok"], stats["schema"], stats["schema_needed"] = schema >= SCHEMA_VERSION, schema, SCHEMA_VERSION
        last_backup = query("SELECT created_at FROM audit_log WHERE action='backup.download' ORDER BY id DESC LIMIT 1", one=True)
        stats["last_backup"] = last_backup["created_at"] if last_backup else None
        stats["backup_due"] = (not last_backup) or (datetime.now() - last_backup["created_at"]).days >= 7
        errors = query("SELECT path, message, created_at FROM system_errors ORDER BY created_at DESC LIMIT 5")
        activity = query("SELECT a.action, a.detail, a.created_at, u.full_name FROM audit_log a "
                         "LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 6")
        return render_template("system/dashboard.html", stats=stats, pending=pending, errors=errors,
                               activity=activity)

    # ---------- accounts ----------
    @app.route("/system/accounts")
    @login_required("sysadmin")
    def sys_accounts():
        role = arg("role", ROLE_LABELS)
        status = arg("status", ("pending", "verified", "active", "inactive", "rejected"))
        search = arg("q")
        sql, args = "SELECT * FROM users WHERE 1=1", []
        if role:
            sql += " AND role=%s"; args.append(role)
        if status:
            sql += " AND status=%s"; args.append(status)
        if search:
            sql += " AND (full_name LIKE %s OR username LIKE %s OR email LIKE %s OR address LIKE %s)"
            args += [like(search)] * 4
        sql += f" ORDER BY FIELD(status,'verified','pending','rejected','active','inactive'), created_at DESC LIMIT {LIST_LIMIT}"
        users = query(sql, args)
        for u in users:
            if u["status"] in ("pending", "verified") and u["role"] == "resident":
                u["same_lot"] = same_lot_accounts(u)
                u["match"] = masterlist_match(u)
        return render_template("system/accounts.html", users=users, role=role, status=status, q=search)

    @app.route("/system/accounts/new", methods=["POST"])
    @login_required("sysadmin")
    def sys_create_user():
        f = {k: request.form.get(k, "").strip() for k in
             ("full_name", "username", "email", "phone", "address", "role")}
        f["username"], f["email"] = f["username"].lower(), f["email"].lower()
        password = request.form.get("password", "")
        problem = password_problem(password, f["username"], f["email"].split("@")[0])

        if f["role"] not in ROLE_LABELS or not all([f["full_name"], f["username"], f["email"]]):
            flash("Fill in name, username, email, and role.", "error")
        elif problem:
            flash(problem, "error")
        elif query("SELECT id FROM users WHERE username=%s OR email=%s", (f["username"], f["email"]), one=True):
            flash("That username or email is already registered.", "error")
        else:
            execute(
                "INSERT INTO users (full_name, username, email, phone, address, password_hash, role, status, "
                "must_change_password) VALUES (%s,%s,%s,%s,%s,%s,%s,'active',1)",
                (f["full_name"], f["username"], f["email"], f["phone"], f["address"],
                 generate_password_hash(password), f["role"]))
            audit("account.create", f"{f['username']} as {ROLE_LABELS[f['role']]}")
            flash(f"Account created for {f['full_name']}.", "success")
        return redirect(url_for("sys_accounts"))

    @app.route("/system/accounts/<int:user_id>/status", methods=["POST"])
    @login_required("sysadmin")
    def sys_set_status(user_id):
        action = request.form.get("action")
        if action not in ("approve", "reject", "activate", "deactivate"):
            abort(400, "Unknown action.")
        target = query("SELECT id, username, full_name, role, status FROM users WHERE id=%s", (user_id,), one=True)
        if not target:
            abort(404)
        if user_id == g.user["id"]:
            flash("You can't change your own account status.", "error")
        elif action in ("approve", "reject"):
            ok, message = review_account(user_id, action, request.form.get("note", ""))
            flash(message, "success" if ok else "error")
        elif action == "activate" and target["status"] != "inactive":
            flash("Only deactivated accounts can be reactivated. Use Approve for sign-ups.", "error")
        elif action == "deactivate" and target["status"] == "inactive":
            flash("That account is already deactivated.", "info")
        else:
            new_status = "active" if action == "activate" else "inactive"
            execute("UPDATE users SET status=%s WHERE id=%s", (new_status, user_id))
            extra = ""
            if new_status == "inactive":
                drop_user_sessions(user_id)   # kick them out immediately
                if target["role"] == "maintenance":
                    n, moved = release_open_tasks(user_id, target["full_name"])
                    parts = ([f"{moved} open task(s) were reassigned automatically"] if moved else []) + \
                            ([f"{n - moved} open task(s) went back to the office to reassign"] if n - moved else [])
                    extra = (" " + "; ".join(parts) + ".") if parts else ""
            audit(f"account.{action}", target["username"] + extra)
            flash(("Account reactivated." if action == "activate" else "Account deactivated.") + extra, "success")
        return redirect(safe_back("sys_accounts"))

    @app.route("/system/accounts/<int:user_id>/reset", methods=["POST"])
    @login_required("sysadmin")
    def sys_reset_password(user_id):
        user = query("SELECT full_name, username FROM users WHERE id=%s", (user_id,), one=True)
        if not user:
            abort(404)
        temp = secrets.token_urlsafe(8)
        execute("UPDATE users SET password_hash=%s, must_change_password=1 WHERE id=%s",
                (generate_password_hash(temp), user_id))
        drop_user_sessions(user_id)
        audit("account.reset_password", user["username"])
        flash(f"Temporary password for {user['full_name']}: {temp}  (shown once, share it privately. "
              "They must choose a new one at next login.)", "success")
        return redirect(url_for("sys_accounts"))

    # ---------- settings ----------
    @app.route("/system/settings", methods=["GET", "POST"])
    @login_required("sysadmin")
    def sys_settings():
        if request.method == "POST":
            site_name = request.form.get("site_name", "").strip()[:60]
            allow = "1" if request.form.get("allow_registration") else "0"
            emergency = " ".join(request.form.get("emergency_note", "").split())[:255]
            try:
                lat = float(request.form.get("map_lat", ""))
                lng = float(request.form.get("map_lng", ""))
                zoom = int(request.form.get("map_zoom", "17"))
                radius = int(request.form.get("map_radius_m", "1500"))
                map_ok = -90 <= lat <= 90 and -180 <= lng <= 180 and 12 <= zoom <= 19 and 100 <= radius <= 10000
            except ValueError:
                map_ok = False
            if not site_name:
                flash("The system name can't be empty.", "error")
            elif not map_ok:
                flash("Map settings: latitude/longitude must be valid, zoom 12-19, radius 100-10000 meters.", "error")
            elif len(emergency) < 10:
                flash("Keep an emergency note so residents know reports are not for emergencies.", "error")
            else:
                ui_style = "glass" if request.form.get("ui_style") == "glass" else "classic"
                bg_note = ""
                old_bg = get_setting("auth_bg", "")
                upload = request.files.get("auth_bg")
                try:
                    new_bg = save_image(upload) if upload and upload.filename else None
                except ValueError as e:
                    flash(f"Background photo not changed: {e}", "error")
                    new_bg = None
                if new_bg or request.form.get("auth_bg_default"):
                    execute("REPLACE INTO settings (key_name, value) VALUES ('auth_bg', %s)", (new_bg or "",))
                    if old_bg and old_bg != new_bg and re.fullmatch(r"[0-9a-f]{32}\.\w+", old_bg):
                        try:
                            os.remove(os.path.join(UPLOAD_DIR, old_bg))
                        except OSError:
                            pass
                    bg_note = ", new background photo" if new_bg else ", default background photo"
                execute("REPLACE INTO settings (key_name, value) VALUES ('ui_style', %s)", (ui_style,))
                # ---- map: site plan (offline) or online map; optional uploaded plan of the real subdivision
                map_mode = "osm" if request.form.get("map_mode") == "osm" else "plan"
                execute("REPLACE INTO settings (key_name, value) VALUES ('map_mode', %s)", (map_mode,))
                old_plan = get_setting("plan_img", "")
                plan_up = request.files.get("plan_img")
                try:
                    plan_w = float(request.form.get("plan_w_m", "") or get_setting("plan_w_m", "900"))
                except ValueError:
                    plan_w = 0
                new_plan = None
                if plan_up and plan_up.filename:
                    if not 100 <= plan_w <= 5000:
                        flash("Site plan not changed: give its real width in meters (100 to 5000).", "error")
                    else:
                        try:
                            new_plan = save_image(plan_up, max_side=3200)
                        except ValueError as e:
                            flash(f"Site plan not changed: {e}", "error")
                if new_plan or request.form.get("plan_default"):
                    plan_h = ""
                    if new_plan:   # height follows the picture's own proportions, so pins can't be stretched
                        try:
                            from PIL import Image as _I
                            with _I.open(os.path.join(UPLOAD_DIR, new_plan)) as im:
                                plan_h = f"{plan_w * im.height / im.width:.1f}"
                        except Exception:
                            plan_h = f"{plan_w * 2 / 3:.1f}"
                    for key, value in (("plan_img", new_plan or ""), ("plan_w_m", f"{plan_w:.1f}" if new_plan else ""),
                                       ("plan_h_m", plan_h)):
                        execute("REPLACE INTO settings (key_name, value) VALUES (%s,%s)", (key, value))
                    if old_plan and old_plan != new_plan and re.fullmatch(r"[0-9a-f]{32}\.\w+", old_plan):
                        try:
                            os.remove(os.path.join(UPLOAD_DIR, old_plan))
                        except OSError:
                            pass
                    bg_note += ", new site plan" if new_plan else ", built-in site plan"
                elif old_plan and 100 <= plan_w <= 5000 and f"{plan_w:.1f}" != get_setting("plan_w_m", ""):
                    # width corrected for the existing uploaded plan: keep the same proportions
                    ratio = float(get_setting("plan_h_m", "600") or 600) / float(get_setting("plan_w_m", "900") or 900)
                    execute("REPLACE INTO settings (key_name, value) VALUES ('plan_w_m', %s)", (f"{plan_w:.1f}",))
                    execute("REPLACE INTO settings (key_name, value) VALUES ('plan_h_m', %s)", (f"{plan_w * ratio:.1f}",))
                for key in ("auto_assign_reports", "auto_assign_lostfound"):
                    execute("REPLACE INTO settings (key_name, value) VALUES (%s, %s)",
                            (key, "1" if request.form.get(key) else "0"))
                for key, value in (("site_name", site_name), ("allow_registration", allow),
                                   ("emergency_note", emergency), ("map_lat", f"{lat:.6f}"), ("map_lng", f"{lng:.6f}"),
                                   ("map_zoom", str(zoom)), ("map_radius_m", str(radius))):
                    execute("REPLACE INTO settings (key_name, value) VALUES (%s,%s)", (key, value))
                audit("settings.update", f"name={site_name}, sign-up {'open' if allow == '1' else 'closed'}, "
                                         f"map {lat:.5f},{lng:.5f} r={radius}m, style={ui_style}{bg_note}")
                flash("Settings saved.", "success")
            return redirect(url_for("sys_settings"))
        return render_template("system/settings.html", site_name=get_setting("site_name", APP_NAME),
                               allow_registration=get_setting("allow_registration", "1") == "1",
                               emergency_note=get_setting("emergency_note", ""),
                               map_lat=get_setting("map_lat", "10.2447"), map_lng=get_setting("map_lng", "123.7964"),
                               map_zoom=get_setting("map_zoom", "17"), map_radius=get_setting("map_radius_m", "1500"),
                               ui_style=get_setting("ui_style", "classic"), custom_bg=bool(get_setting("auth_bg", "")),
                               auto_reports=get_setting("auto_assign_reports", "1") == "1",
                               auto_lf=get_setting("auto_assign_lostfound", "1") == "1",
                               map_mode=get_setting("map_mode", "plan"), custom_plan=bool(get_setting("plan_img", "")),
                               plan_w=get_setting("plan_w_m", "") or "900", plan_src=map_config()["plan_src"])

    # ---------- error log ----------
    @app.route("/system/errors")
    @login_required("sysadmin")
    def sys_errors():
        search, d1, d2 = arg("q"), date_arg("from"), date_arg("to")
        sql, args = ("SELECT e.*, u.full_name FROM system_errors e LEFT JOIN users u ON u.id=e.user_id "
                     "WHERE 1=1"), []
        if search:
            sql += " AND (e.path LIKE %s OR e.message LIKE %s)"; args += [like(search)] * 2
        if d1:
            sql += " AND e.created_at >= %s"; args.append(d1)
        if d2:
            sql += " AND e.created_at < %s + INTERVAL 1 DAY"; args.append(d2)
        sql += f" ORDER BY e.created_at DESC LIMIT {LIST_LIMIT}"
        return render_template("system/errors.html", rows=query(sql, args), q=search, d1=d1, d2=d2)

    # ---------- audit log ----------
    @app.route("/system/audit")
    @login_required("sysadmin")
    def sys_audit():
        search, d1, d2 = arg("q"), date_arg("from"), date_arg("to")
        who = arg("user")
        sql, args = ("SELECT a.*, u.full_name, u.role FROM audit_log a LEFT JOIN users u ON u.id=a.user_id "
                     "WHERE 1=1"), []
        if search:
            sql += " AND (a.action LIKE %s OR a.detail LIKE %s)"; args += [like(search)] * 2
        if who.isdigit():
            sql += " AND a.user_id=%s"; args.append(int(who))
        if d1:
            sql += " AND a.created_at >= %s"; args.append(d1)
        if d2:
            sql += " AND a.created_at < %s + INTERVAL 1 DAY"; args.append(d2)
        sql += f" ORDER BY a.id DESC LIMIT {LIST_LIMIT}"
        people = [(str(p["id"]), p["full_name"]) for p in query("SELECT id, full_name FROM users ORDER BY full_name")]
        return render_template("system/audit.html", rows=query(sql, args), people=people, q=search,
                               who=who, d1=d1, d2=d2)

    # ---------- who is logged in now ----------
    @app.route("/system/sessions")
    @login_required("sysadmin")
    def sys_sessions():
        rows = query(
            "SELECT LEFT(SHA2(s.token,256),16) AS handle, s.created_at, s.last_seen, s.ip, s.user_agent, "
            "u.id AS user_id, u.full_name, u.username, u.role, "
            "TIMESTAMPDIFF(MINUTE, s.last_seen, NOW()) AS idle_min "
            "FROM user_sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.last_seen >= NOW() - INTERVAL %s SECOND ORDER BY s.last_seen DESC", (IDLE_TIMEOUT,))
        mine = hashlib.sha256(session["token"].encode()).hexdigest()[:16]
        return render_template("system/sessions.html", rows=rows, mine=mine)

    @app.route("/system/sessions/<handle>/end", methods=["POST"])
    @login_required("sysadmin")
    def sys_end_session(handle):
        if len(handle) != 16 or any(c not in "0123456789abcdef" for c in handle):
            abort(404)
        if handle == hashlib.sha256(session["token"].encode()).hexdigest()[:16]:
            flash("That's your own login. Use Log out instead.", "error")
        else:
            row = query("SELECT u.username FROM user_sessions s JOIN users u ON u.id=s.user_id "
                        "WHERE LEFT(SHA2(s.token,256),16)=%s", (handle,), one=True)
            execute("DELETE FROM user_sessions WHERE LEFT(SHA2(token,256),16)=%s", (handle,))
            if row:
                audit("session.force_logout", row["username"])
            flash("That login was ended. They'll be asked to log in again.", "success")
        return redirect(url_for("sys_sessions"))

    @app.route("/system/accounts/<int:user_id>/logout-all", methods=["POST"])
    @login_required("sysadmin")
    def sys_logout_all(user_id):
        user = query("SELECT username FROM users WHERE id=%s", (user_id,), one=True)
        if not user:
            abort(404)
        if user_id == g.user["id"]:
            flash("Use Log out for your own account.", "error")
        else:
            drop_user_sessions(user_id)
            audit("session.force_logout_all", user["username"])
            flash(f"{user['username']} was logged out everywhere.", "success")
        return redirect(url_for("sys_sessions"))

    # ---------- login history ----------
    @app.route("/system/logins")
    @login_required("sysadmin")
    def sys_logins():
        search, d1, d2 = arg("q"), date_arg("from"), date_arg("to")
        who, result = arg("user"), arg("result", ("ok", "failed"))
        sql, args = ("SELECT h.*, u.full_name, u.username FROM login_history h "
                     "LEFT JOIN users u ON u.id=h.user_id WHERE 1=1"), []
        if search:
            sql += " AND (h.identifier LIKE %s OR h.ip LIKE %s)"; args += [like(search)] * 2
        if who.isdigit():
            sql += " AND h.user_id=%s"; args.append(int(who))
        if result:
            sql += " AND h.success=%s"; args.append(1 if result == "ok" else 0)
        if d1:
            sql += " AND h.created_at >= %s"; args.append(d1)
        if d2:
            sql += " AND h.created_at < %s + INTERVAL 1 DAY"; args.append(d2)
        sql += f" ORDER BY h.id DESC LIMIT {LIST_LIMIT}"
        people = [(str(p["id"]), f"{p['full_name']} (@{p['username']})")
                  for p in query("SELECT id, full_name, username FROM users ORDER BY full_name")]
        return render_template("system/logins.html", rows=query(sql, args), people=people, q=search,
                               who=who, result=result, d1=d1, d2=d2)

    # ---------- database backup ----------
    NO_DATA = {"user_sessions", "password_resets", "login_attempts"}   # never put live logins in a backup

    def dump_sql():
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                yield (f"-- {get_setting('site_name', APP_NAME)} backup, {datetime.now():%Y-%m-%d %H:%M}\n"
                       "-- Restore: phpMyAdmin > Import. Uploaded photos live in the 'uploads' folder; copy it too.\n"
                       "SET NAMES utf8mb4;\nSET FOREIGN_KEY_CHECKS=0;\n\n")
                cur.execute("SHOW FULL TABLES WHERE Table_type='BASE TABLE'")
                tables = [list(r.values())[0] for r in cur.fetchall()]
                for table in tables:
                    cur.execute(f"SHOW CREATE TABLE `{table}`")
                    yield f"DROP TABLE IF EXISTS `{table}`;\n{cur.fetchone()['Create Table']};\n\n"
                    if table in NO_DATA:
                        continue
                    cur.execute(f"SELECT * FROM `{table}`")
                    cols = None
                    while True:
                        rows = cur.fetchmany(300)
                        if not rows:
                            break
                        if cols is None:
                            cols = ", ".join(f"`{c}`" for c in rows[0].keys())
                        values = ",\n".join("(" + ",".join(conn.escape(v) for v in r.values()) + ")" for r in rows)
                        yield f"INSERT INTO `{table}` ({cols}) VALUES\n{values};\n"
                    yield "\n"
                yield "SET FOREIGN_KEY_CHECKS=1;\n"
        finally:
            conn.close()

    @app.route("/system/backup", methods=["GET", "POST"])
    @login_required("sysadmin")
    def sys_backup():
        if request.method == "POST":
            row = query("SELECT password_hash FROM users WHERE id=%s", (g.user["id"],), one=True)
            if not check_password_hash(row["password_hash"], request.form.get("password", "")):
                audit("backup.denied", "wrong password")
                flash("Password incorrect. No backup was made.", "error")
                return redirect(url_for("sys_backup"))
            audit("backup.download", "full database")
            name = f"backup-{datetime.now():%Y%m%d-%H%M}.sql"
            return Response(stream_with_context(dump_sql()), mimetype="application/sql",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})
        last = query("SELECT created_at FROM audit_log WHERE action='backup.download' ORDER BY id DESC LIMIT 1",
                     one=True)
        return render_template("system/backup.html", last=last)
