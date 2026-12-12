"""Helpers shared by every part of the portal (database, login checks, uploads, notifications)."""
import io
import math
import os
import re
import secrets
from datetime import datetime, date
from functools import wraps
from urllib.parse import urlparse

import pymysql
import pymysql.cursors
from flask import abort, flash, g, redirect, request, session, url_for
from werkzeug.security import generate_password_hash

try:                                   # Pillow is optional: it shrinks photos and strips hidden data (like GPS)
    from PIL import Image, ImageOps
    HAVE_PIL = True
except ImportError:
    Image = ImageOps = None
    HAVE_PIL = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

# XAMPP defaults: user "root", empty password. Override with environment variables if you changed them.
DB_CONFIG = dict(
    host=os.environ.get("DB_HOST", "localhost"),
    user=os.environ.get("DB_USER", "root"),
    password=os.environ.get("DB_PASSWORD", ""),
    database=os.environ.get("DB_NAME", "subdivision_db"),
    charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor, autocommit=True,
)

APP_NAME = "Report IT"                 # fallback; the live name is a setting in the database
CURRENCY = "₱"

PUBLIC_URL = os.environ.get("PUBLIC_URL", "http://127.0.0.1:5000").rstrip("/")   # used in emailed links

IDLE_TIMEOUT = 30 * 60                 # seconds of inactivity before auto logout
ABSOLUTE_TIMEOUT = 8 * 3600            # longest a single login can last
LIST_LIMIT = 500                       # most rows any list page shows

ROLE_LABELS = {
    "sysadmin": "System administrator",
    "subadmin": "Subdivision administrator",
    "security": "Security personnel",
    "maintenance": "Maintenance personnel",
    "resident": "Resident",
}
ROLE_HOME = {
    "sysadmin": "sys_dashboard", "subadmin": "sub_dashboard", "security": "security_home",
    "maintenance": "maintenance_home", "resident": "resident_home",
}
PRIORITIES = ("low", "normal", "high", "urgent")
PRIORITY_ORDER = "FIELD(m.priority,'urgent','high','normal','low')"
WORK_STATUSES = ("pending", "in_progress", "completed")          # what maintenance can set
REPORT_STATUSES = WORK_STATUSES + ("cancelled",)                   # every status a report can have
CANCEL_REASONS = {"duplicate": "Duplicate of another report", "invalid": "Not valid or not a subdivision concern",
                  "other": "Other", "resident_request": "Cancelled by the resident"}
CATEGORIES = ["Garbage accumulation", "Clogged drainage", "Flooding", "Damaged streetlight", "Damaged road",
              "Plumbing", "Electrical", "Trees and landscaping", "Common areas", "Other"]
SEVERITIES = {"low": "Minor - can wait", "medium": "Moderate - needs attention soon",
              "high": "Serious - a hazard or blocking access"}
SEVERITY_TO_PRIORITY = {"low": "low", "medium": "normal", "high": "high"}
RESIDENCY_TYPES = {"owner": "Homeowner", "tenant": "Tenant / renter", "household": "Household member"}
ANN_KINDS = {"alert": "Urgent alert", "notice": "Notice", "activity": "Activity / event"}
NEARBY_METERS = 80                     # how close two pins must be to count as "possibly the same problem"
ID_TYPES = ["Driver's license", "Passport", "National ID / PhilID", "Voter's ID", "Company or school ID",
            "Subdivision ID", "Other government ID"]
PAY_METHODS = ["Cash", "GCash", "Bank transfer", "Check", "Other"]   # unused: billing is out of scope


# ---------- database ----------
def get_conn():
    return pymysql.connect(**DB_CONFIG)


def db():
    if "db" not in g:
        g.db = get_conn()
    return g.db


def query(sql, args=(), one=False):
    with db().cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone() if one else cur.fetchall()


def execute(sql, args=()):
    with db().cursor() as cur:
        cur.execute(sql, args)
        return cur.lastrowid


def execute_count(sql, args=()):
    """Like execute(), but returns how many rows were changed."""
    with db().cursor() as cur:
        cur.execute(sql, args)
        return cur.rowcount


def get_setting(key, default=""):
    row = query("SELECT value FROM settings WHERE key_name=%s", (key,), one=True)
    return row["value"] if row else default


# ---------- request helpers ----------
def client_ip():
    return request.remote_addr or "0.0.0.0"


def like(text):
    """Wrap text for a LIKE search, with %, _ and \\ treated as ordinary characters."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def arg(name, allowed=None, default=""):
    value = request.args.get(name, "").strip()
    if allowed is not None and value not in allowed:
        return default
    return value[:120]


def parse_date(value):
    """'2026-10-31' -> '2026-10-31', anything else -> None."""
    value = (value or "").strip()
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return value
    except ValueError:
        return None


def date_arg(name):
    return parse_date(request.args.get(name, "")) or ""


def safe_back(fallback_endpoint):
    """Where to go after a form: the page we came from, but only if it's on this site."""
    ref = request.referrer
    if ref:
        parts = urlparse(ref)
        if parts.netloc == request.host:
            return parts.path + (("?" + parts.query) if parts.query else "")
    return url_for(fallback_endpoint)


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def login_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.get("user"):
                if not g.get("expired"):
                    flash("Please log in to continue.", "info")
                return redirect(url_for("login"))
            if roles and g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# ---------- passwords ----------
COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "12345678", "123456789", "1234567890",
    "qwerty123", "qwertyuiop", "admin12345", "admin123456", "letmein123", "iloveyou1", "welcome123",
}
DUMMY_HASH = generate_password_hash("not-a-real-password")   # keeps login timing equal for unknown users


def password_problem(pw, *personal):
    """Return a message if the password is too weak, otherwise None."""
    if len(pw) < 10:
        return "Password must be at least 10 characters."
    if len(pw) > 128:
        return "Password is too long (128 characters at most)."
    if not (any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw)):
        return "Password must contain both letters and numbers."
    low = pw.lower()
    if low in COMMON_PASSWORDS:
        return "That password is too common. Choose something less guessable."
    for bit in personal:
        if bit and len(bit) >= 3 and bit.lower() in low:
            return "Password can't contain your username or email name."
    return None


def drop_user_sessions(user_id, keep_token=None):
    if keep_token:
        execute("DELETE FROM user_sessions WHERE user_id=%s AND token<>%s", (user_id, keep_token))
    else:
        execute("DELETE FROM user_sessions WHERE user_id=%s", (user_id,))


# ---------- logs and notifications ----------
def audit(action, detail="", user_id=None):
    """Write one line to the activity log (who did what, and when)."""
    uid = user_id if user_id is not None else (g.user["id"] if g.get("user") else None)
    execute("INSERT INTO audit_log (user_id, action, detail, ip) VALUES (%s,%s,%s,%s)",
            (uid, action[:60], (detail or "")[:255], client_ip()))


def record_login(user_id, ident, success, reason):
    execute("INSERT INTO login_history (user_id, identifier, success, reason, ip, user_agent) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (user_id, ident[:120], 1 if success else 0, reason, client_ip(),
             request.headers.get("User-Agent", "")[:255]))


def notify(user_id, message, link=None):
    if user_id:
        execute("INSERT INTO notifications (user_id, message, link) VALUES (%s,%s,%s)",
                (user_id, message[:255], link))


def notify_role(role, message, link=None):
    execute("INSERT INTO notifications (user_id, message, link) "
            "SELECT id, %s, %s FROM users WHERE role=%s AND status='active'", (message[:255], link, role))


def log_event(request_id, text, actor_id=None):
    """Add a line to a report's timeline (what residents and staff see under 'History')."""
    actor = actor_id if actor_id is not None else (g.user["id"] if g.get("user") else None)
    execute("INSERT INTO report_history (request_id, actor_id, text) VALUES (%s,%s,%s)",
            (request_id, actor, text[:500]))


# ---------- photo uploads ----------
if HAVE_PIL:
    Image.MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_BYTES = 8 * 1024 * 1024


SIGNATURES = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"), (b"GIF87a", ".gif"), (b"GIF89a", ".gif"))


def sniff_ext(data):
    """Work out the real picture type from the first bytes of the file (not from its name)."""
    for sig, ext in SIGNATURES:
        if data.startswith(sig):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def save_image(storage, max_side=1600):
    """Check that an upload really is a picture, strip hidden data (like GPS), shrink it, and save it
    under a random name. Returns the file name, or None if nothing was uploaded."""
    data = storage.read(MAX_IMAGE_BYTES + 1)
    if not data:
        return None
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Each photo must be 8 MB or smaller.")
    if not HAVE_PIL:   # basic check only: the file must really start like a JPG, PNG, GIF or WEBP
        ext = sniff_ext(data)
        if not ext:
            raise ValueError("Only JPG, PNG, GIF or WEBP photos are allowed.")
        name = secrets.token_hex(16) + ext
        with open(os.path.join(UPLOAD_DIR, name), "wb") as f:
            f.write(data)
        return name
    try:
        Image.open(io.BytesIO(data)).verify()
        img = Image.open(io.BytesIO(data))
        fmt = img.format
        img.load()
    except Exception:
        raise ValueError("One of the files isn't a valid image.")
    if fmt not in ("JPEG", "PNG", "GIF", "WEBP"):
        raise ValueError("Only JPG, PNG, GIF or WEBP photos are allowed.")
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        flat = Image.new("RGB", img.size, "white")
        flat.paste(img, mask=img.split()[-1])
        img = flat
    else:
        img = img.convert("RGB")
    img.thumbnail((max_side, max_side))
    name = secrets.token_hex(16) + ".jpg"
    img.save(os.path.join(UPLOAD_DIR, name), "JPEG", quality=85, optimize=True)
    return name


def save_images(files, limit=4):
    files = [f for f in files if f and f.filename]
    if len(files) > limit:
        raise ValueError(f"You can attach up to {limit} photos.")
    saved = []
    try:
        for f in files:
            name = save_image(f)
            if name:
                saved.append(name)
    except ValueError:
        for name in saved:
            try:
                os.remove(os.path.join(UPLOAD_DIR, name))
            except OSError:
                pass
        raise
    return saved


def photos_for(request_id):
    return query("SELECT file, kind FROM report_photos WHERE request_id=%s ORDER BY id", (request_id,))


def history_for(request_id):
    return query("SELECT h.text, h.created_at, u.full_name AS actor FROM report_history h "
                 "LEFT JOIN users u ON u.id=h.actor_id WHERE h.request_id=%s ORDER BY h.id", (request_id,))


def notify_followers(request_id, message, link="/resident/reports"):
    """Tell every resident who follows this report (they reported the same problem)."""
    execute("INSERT INTO notifications (user_id, message, link) SELECT user_id, %s, %s FROM report_followers "
            "WHERE request_id=%s", (message[:255], link, request_id))


def refresh_item_status(item_id):
    """A found item is 'claimed' while any claim is pending, and 'open' again when none are."""
    n = query("SELECT COUNT(*) AS n FROM lost_found_claims WHERE item_id=%s AND status='pending'", (item_id,), one=True)["n"]
    if n:
        execute("UPDATE lost_found SET status='claimed' WHERE id=%s AND status='open'", (item_id,))
    else:
        execute("UPDATE lost_found SET status='open' WHERE id=%s AND status='claimed'", (item_id,))


# ---------- resident address (Phase / Block / Lot) ----------
def compose_address(phase, block, lot, street=""):
    """'2', '4', '12', 'Maple St.' -> 'Phase 2, Block 4, Lot 12, Maple St.'"""
    parts = []
    for label, value in (("Phase", phase), ("Block", block), ("Lot", lot)):
        value = (value or "").strip()
        if value:
            parts.append(value if value.lower().startswith(label.lower()) else f"{label} {value}")
    if (street or "").strip():
        parts.append(street.strip())
    return ", ".join(parts)[:160]


def clean_lot_part(value, size=20):
    """Phase/Block/Lot: letters, digits, spaces, dash and slash only (e.g. '2A', '12-B')."""
    value = re.sub(r"\s+", " ", (value or "").strip())[:size]
    return value if re.fullmatch(r"[A-Za-z0-9 /-]*", value) else None


LOT_FIELDS = ("phase", "block", "lot", "street")


def read_lot_fields(form_source):
    """Phase/Block/Lot/Street + residency from a form. Returns (values, error or None)."""
    f = {k: (form_source.get(k, "") or "").strip() for k in LOT_FIELDS + ("residency",)}
    for k in ("phase", "block", "lot"):
        cleaned = clean_lot_part(f[k])
        if cleaned is None:
            return f, f"{k.capitalize()} can only contain letters, numbers, spaces, - or /."
        f[k] = cleaned
    f["street"] = f["street"][:80]
    if not f["block"] or not f["lot"]:
        return f, "Enter your Block and Lot so the office can verify that you live in the subdivision."
    if f["residency"] not in RESIDENCY_TYPES:
        return f, "Choose whether you are a homeowner, tenant, or household member."
    return f, None


# ---------- residents' masterlist (HOA list) and sign-up matching ----------
def lot_key(value):
    """'Blk 04' -> '4', 'Phase 2-A' -> '2a', 'lot 12' -> '12'. Used only for comparing."""
    v = re.sub(r"\b(phase|ph|block|blk|lot|lt)\b\.?", "", (value or "").lower())
    v = re.sub(r"[^a-z0-9]", "", v)
    return v.lstrip("0") or ("0" if v else "")


def name_key(name):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", (name or "").lower())).strip()


def names_match(a, b):
    """Same person? Exact, or same first and last name (middle names/initials may differ), or one contains the other."""
    a, b = name_key(a), name_key(b)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    ta, tb = a.split(), b.split()
    return ta[-1] == tb[-1] and (ta[0] == tb[0] or ta[0][0] == tb[0][0] and (len(ta[0]) == 1 or len(tb[0]) == 1))


def masterlist_match(user):
    """Compare a sign-up with the HOA list. Returns dict(level, entries):
    level 'match' (name + lot found), 'lot' (lot found, different names), 'none' (lot not listed), 'empty' (no list yet)."""
    if not query("SELECT id FROM resident_masterlist LIMIT 1", one=True):
        return {"level": "empty", "entries": []}
    bl = lot_key(user.get("block")) + "-" + lot_key(user.get("lot"))
    rows = query("SELECT * FROM resident_masterlist WHERE bl_key=%s ORDER BY full_name", (bl,))
    phase = lot_key(user.get("phase"))
    if phase:   # if the subdivision uses phases, prefer the same phase; a missing phase on either side still counts
        rows = [r for r in rows if not r["phase_key"] or r["phase_key"] == phase]
    if not rows:
        return {"level": "none", "entries": []}
    named = [r for r in rows if names_match(r["full_name"], user.get("full_name"))]
    return {"level": "match" if named else "lot", "entries": named or rows}


MATCH_TEXT = {"match": ("On the residents' list", "ok"), "lot": ("Lot listed, name differs", "warn"),
              "none": ("Lot not on the residents' list", "bad"), "empty": ("No residents' list uploaded yet", "neutral")}


# ---------- automatic assignment (professor's review) ----------
# New work goes to the active staff member with the fewest open items; ties go to whoever got work least recently.
# The Subdivision Administrator can always reassign. Each kind can be switched off in System Settings.
DUE_DAYS = {"high": 2, "medium": 5, "low": 10}          # default due date from the resident's severity


def least_loaded_maintenance():
    return query("SELECT u.id, u.full_name, "
                 "(SELECT COUNT(*) FROM maintenance_requests t WHERE t.assigned_to=u.id AND t.status IN ('pending','in_progress')) AS load_n, "
                 "(SELECT MAX(t.assigned_at) FROM maintenance_requests t WHERE t.assigned_to=u.id) AS last_at "
                 "FROM users u WHERE u.role='maintenance' AND u.status='active' "
                 "ORDER BY load_n, last_at IS NOT NULL, last_at, u.id LIMIT 1", one=True)


def least_loaded_security():
    return query("SELECT u.id, u.full_name, "
                 "((SELECT COUNT(*) FROM lost_found l WHERE l.assigned_to=u.id AND (l.status IN ('turnover','claimed') "
                 "   OR (l.kind='lost' AND l.status='open'))) + "
                 " (SELECT COUNT(*) FROM theft_reports t WHERE t.assigned_to=u.id AND t.status IN ('open','investigating'))) AS load_n "
                 "FROM users u WHERE u.role='security' AND u.status='active' ORDER BY load_n, u.id LIMIT 1", one=True)


def auto_assign_report(report_id, reason="Assigned automatically"):
    """Give a new (or returned) report to the least busy maintenance staff. Returns the assignee or None."""
    if get_setting("auto_assign_reports", "1") != "1":
        return None
    r = query("SELECT id, resident_id, category, severity, status, assigned_to, due_date FROM maintenance_requests "
              "WHERE id=%s", (report_id,), one=True)
    if not r or r["assigned_to"] or r["status"] != "pending":
        return None
    staff = least_loaded_maintenance()
    if not staff:
        return None
    execute("UPDATE maintenance_requests SET assigned_to=%s, assigned_at=NOW(), auto_assigned=1, "
            "due_date=COALESCE(due_date, CURDATE() + INTERVAL %s DAY) WHERE id=%s",
            (staff["id"], DUE_DAYS.get(r["severity"], 5), report_id))
    log_event(report_id, f"{reason} to {staff['full_name']} ({staff['load_n']} other open task(s))")
    notify(staff["id"], f"New task #{report_id}: {r['category']}", f"/maintenance/tasks/{report_id}")
    notify(r["resident_id"], f"Your report #{report_id} was assigned to our maintenance team.", f"/resident/reports/{report_id}")
    return staff


def auto_assign_security(table, item_id, label, link):
    """Give a lost & found item or theft report to the least busy security personnel. Returns the guard or None."""
    if get_setting("auto_assign_lostfound", "1") != "1":
        return None
    guard = least_loaded_security()
    if not guard:
        return None
    execute(f"UPDATE {table} SET assigned_to=%s WHERE id=%s AND assigned_to IS NULL", (guard["id"], item_id))
    notify(guard["id"], f"Assigned to you: {label}"[:255], link)
    return guard


# ---------- one status vocabulary for every screen ----------
# (label people read, tone for the badge color). Tones: ok, warn, bad, info, neutral.
# Templates use the status() macro so the same state reads the same way everywhere.
STATUS = {
    "found": {"turnover": ("Not handed in yet", "warn"), "open": ("At the guardhouse", "info"),
              "claimed": ("Claim pending", "warn"), "released": ("Returned to owner", "ok"),
              "closed": ("Closed", "neutral"), "removed": ("Removed", "bad")},
    "lost": {"open": ("Still looking", "warn"), "closed": ("Closed", "neutral"), "removed": ("Removed", "bad")},
    "claim": {"pending": ("Waiting for ID check", "warn"), "released": ("Approved, released", "ok"),
              "rejected": ("Not approved", "bad"), "withdrawn": ("Withdrawn", "neutral")},
    "account": {"pending": ("Waiting for the subdivision office", "warn"), "verified": ("Verified, waiting for activation", "info"),
                "active": ("Active", "ok"),
                "rejected": ("Sent back", "bad"), "inactive": ("Deactivated", "neutral")},
    "task": {"pending": ("Not started", "warn"), "in_progress": ("In progress", "info"),
             "completed": ("Completed", "ok"), "cancelled": ("Cancelled", "neutral")},
    "post": {"draft": ("Draft", "neutral"), "live": ("Live", "ok"), "expired": ("Expired", "neutral"),
             "past": ("Past event", "neutral")},
    "theft": {"open": ("Reported", "warn"), "investigating": ("Being checked by security", "info"),
              "referred": ("Referred to barangay/police", "info"), "resolved": ("Resolved", "ok"), "closed": ("Closed", "neutral")},
    "visitor": {"expected": ("Expected", "info"), "inside": ("Inside", "warn"), "left": ("Left", "neutral"),
                "cancelled": ("Cancelled", "neutral"), "no_show": ("Didn't arrive", "neutral")},
    "priority": {"urgent": ("Urgent", "bad"), "high": ("High", "warn"), "normal": ("Normal", "neutral"),
                 "low": ("Low", "neutral")},
    "stage": {"submitted": ("Submitted", "warn"), "reviewed": ("Reviewed", "info"), "assigned": ("Assigned", "info"),
              "in_progress": ("In progress", "info"), "awaiting": ("Awaiting confirmation", "warn"),
              "resolved": ("Resolved", "ok"), "reopened": ("Reopened", "bad"), "cancelled": ("Cancelled", "neutral")},
}


def status_of(domain, value):
    """(label, tone) for a status; unknown values still render readably."""
    return STATUS.get(domain, {}).get(value, (str(value or "").replace("_", " ").capitalize(), "neutral"))


def post_state(a):
    if not a.get("published"):
        return "draft"
    if a.get("expires_on") and a["expires_on"] < date.today():
        return "expired"
    if a.get("kind") == "activity" and a.get("event_date") and a["event_date"] < date.today():
        return "past"
    return "live"


# ---------- report stages (what residents and staff see as "where is my report?") ----------
STAGES = {
    "submitted": "Submitted", "reviewed": "Reviewed", "assigned": "Assigned", "in_progress": "In progress",
    "awaiting": "Awaiting your confirmation", "resolved": "Resolved", "reopened": "Reopened", "cancelled": "Cancelled",
}
STAGE_TAG = {"submitted": "pending", "reviewed": "info", "assigned": "info", "in_progress": "in_progress",
             "awaiting": "claimed", "resolved": "completed", "reopened": "reopened", "cancelled": "cancelled"}


def report_stage(r):
    """One label for a report, built from status + assignment + review + the resident's answer."""
    if r.get("status") == "cancelled":
        key = "cancelled"
    elif r.get("status") == "completed":
        key = "resolved" if r.get("resident_response") == "confirmed" else "awaiting"
    elif r.get("status") == "in_progress":
        key = "in_progress"
    elif r.get("resident_response") == "reopened":
        key = "reopened"
    elif r.get("assigned_to"):
        key = "assigned"
    elif r.get("reviewed_at"):
        key = "reviewed"
    else:
        key = "submitted"
    return key


# ---------- map pins (locations of reported PROBLEMS, never live tracking of people) ----------
def map_config():
    def num(key, default):
        try:
            return float(get_setting(key, str(default)))
        except ValueError:
            return float(default)
    mode = "osm" if get_setting("map_mode", "plan") == "osm" else "plan"
    custom = get_setting("plan_img", "")
    plan_w, plan_h = (num("plan_w_m", 900), num("plan_h_m", 600)) if custom else (900.0, 600.0)
    radius = int(num("map_radius_m", 1500))
    # pins anywhere on the site plan must pass the server's "inside the subdivision" check
    radius = max(radius, int(math.hypot(plan_w, plan_h) / 2) + 20)
    return dict(lat=num("map_lat", 10.2447), lng=num("map_lng", 123.7964), zoom=int(num("map_zoom", 17)),
                radius=radius, mode=mode, plan_w=plan_w, plan_h=plan_h,
                plan_src="/brand/plan" if custom else "/static/img/site-plan.svg")


def distance_m(lat1, lng1, lat2, lng2):
    """Straight-line distance in meters between two points (haversine)."""
    r = 6371000.0
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lng2) - float(lng1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def parse_pin(lat_raw, lng_raw):
    """Validate a pin from a form. Returns (lat, lng), (None, None) when no pin was set,
    or raises ValueError when it is malformed or outside the subdivision area."""
    lat_raw, lng_raw = (lat_raw or "").strip(), (lng_raw or "").strip()
    if not lat_raw and not lng_raw:
        return None, None
    try:
        lat, lng = round(float(lat_raw), 6), round(float(lng_raw), 6)
    except ValueError:
        raise ValueError("The map pin isn't valid. Tap the map again or clear the pin.")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError("The map pin isn't valid. Tap the map again or clear the pin.")
    cfg = map_config()
    if distance_m(lat, lng, cfg["lat"], cfg["lng"]) > cfg["radius"]:
        raise ValueError("The pin is outside the subdivision. Move it to where the problem is, or clear it.")
    return lat, lng


def nearby_reports(lat, lng, category=None, exclude_id=None, radius=NEARBY_METERS, open_only=True):
    """Open reports pinned within `radius` meters, closest first. Uses a bounding box in SQL, then exact distance."""
    if lat is None or lng is None:
        return []
    dlat = radius / 111320.0
    dlng = radius / (111320.0 * max(math.cos(math.radians(float(lat))), 0.01))
    sql = ("SELECT id, category, status, location, latitude, longitude, created_at, resident_id, assigned_to, "
           "reviewed_at, resident_response, "
           "(SELECT COUNT(*) FROM report_followers f WHERE f.request_id=m.id) AS followers "
           "FROM maintenance_requests m WHERE latitude BETWEEN %s AND %s AND longitude BETWEEN %s AND %s")
    args = [float(lat) - dlat, float(lat) + dlat, float(lng) - dlng, float(lng) + dlng]
    if open_only:
        sql += " AND status IN ('pending','in_progress')"
    if category:
        sql += " AND category=%s"; args.append(category)
    if exclude_id:
        sql += " AND id<>%s"; args.append(exclude_id)
    out = []
    for r in query(sql + " ORDER BY created_at DESC LIMIT 50", args):
        if r["latitude"] is None or r["longitude"] is None:
            continue
        d = distance_m(lat, lng, r["latitude"], r["longitude"])
        if d <= radius:
            r["distance"] = int(round(d))
            out.append(r)
    return sorted(out, key=lambda r: r["distance"])[:8]


# ---------- lost & found timeline ----------
def lf_log(item_id, text, actor_id=None):
    actor = actor_id if actor_id is not None else (g.user["id"] if g.get("user") else None)
    execute("INSERT INTO lost_found_history (item_id, actor_id, text) VALUES (%s,%s,%s)", (item_id, actor, text[:500]))


def lf_history(item_id):
    return query("SELECT h.text, h.created_at, u.full_name AS actor, u.role AS actor_role FROM lost_found_history h "
                 "LEFT JOIN users u ON u.id=h.actor_id WHERE h.item_id=%s ORDER BY h.id", (item_id,))


# ---------- announcements ----------
LIVE_ANN = "a.published=1 AND (a.expires_on IS NULL OR a.expires_on >= CURDATE())"


def notify_all_active(message, link=None, roles=None):
    """In-app notification to every active account (optionally only some roles)."""
    sql = "INSERT INTO notifications (user_id, message, link) SELECT id, %s, %s FROM users WHERE status='active'"
    args = [message[:255], link]
    if roles:
        sql += " AND role IN (" + ",".join(["%s"] * len(roles)) + ")"
        args += list(roles)
    execute(sql, args)


def announce_lost_found(message, exclude_id=None):
    """Tell every active resident and the subdivision office about a Lost & Found post, like an announcement.
    Security is told separately (they handle the item); the person who posted it is skipped."""
    execute("INSERT INTO notifications (user_id, message, link) SELECT id, %s, "
            "CASE role WHEN 'resident' THEN '/resident/lost-found' ELSE '/subdivision/lost-found' END "
            "FROM users WHERE status='active' AND role IN ('resident','subadmin') AND id<>%s",
            (message[:255], exclude_id or 0))


def mask_name(full_name):
    """'Juan Dela Cruz' -> 'Juan D.' for lists other residents can see."""
    parts = (full_name or "").split()
    if not parts:
        return "A resident"
    return parts[0] + (f" {parts[-1][0]}." if len(parts) > 1 else "")
