# Report IT: Integrated Subdivision Management System (Windows + XAMPP)

XAMPP gives you **MySQL/MariaDB** and phpMyAdmin. The Python side is a **Flask** app.

## New install
1. XAMPP Control Panel: **Start MySQL**.
2. http://localhost/phpmyadmin > **Import** > `database.sql` > Go. (It wipes any old `subdivision_db`.)
3. In PowerShell, inside this folder:
   ```
   py -m pip install -r requirements.txt
   py -m pip install -r requirements-optional.txt     # optional, see below
   py create_admin.py        # creates the first System Administrator
   py app.py
   ```
4. Open http://127.0.0.1:5000

### Optional packages (Pillow and reportlab)
The app runs without them. If they can't be installed (slow or blocked internet), skip `requirements-optional.txt`:
- Without **Pillow**: photo uploads still work and still must be real JPG/PNG/GIF/WEBP files, but photos are not shrunk and keep hidden data such as GPS location.
- Without **reportlab** (which needs Pillow): everything works except the PDF downloads, which show a message instead.
You can install them later and just restart `py app.py`.

## Upgrading an existing install (keeps your data)
1. **Back up first:** System administrator > Backup (and copy the `uploads` folder).
2. phpMyAdmin > select `subdivision_db` > **SQL** tab > paste **`upgrade_v6.sql`** > Go, then the same with **`upgrade_v7.sql`**.
   (Older `upgrade_v3`-`v5.sql` files are not in this package. If your database predates v5, run those first.)
3. `py app.py`. The System dashboard shows a red banner if the database is still on an older version.

See `CHANGES_v6.md` for exactly what v6 and v7 add.

**Testing with lots of data:** `py seed_demo.py --maintenance USERNAME --count 40` (remove with `--clean`). Use a test copy of the database.

**Demo for every role:** `py seed_demo.py --all` creates a demo account for each role (password `DemoLogin2026`) and sample data for every module. Remove it all with `py seed_demo.py --clean`.

## Scope (from the study)
Report a Problem (with map pin), Lost & Found, and Community Activities & Announcements, for one subdivision in Minglanilla.
**Not included:** billing/payments, property sales or titles, medical/emergency dispatch, law enforcement, and real-time
tracking of people or vehicles. Map pins mark where a *problem* is. Emergencies go to 911 / the guardhouse (the note is
editable under System settings).

## Who does what
- **System administrator** `/system`: accounts, approvals, roles, password resets, settings, error log, activity log, who is logged in (force logout), login history, database backup.
- **Subdivision administrator** `/subdivision`: verify resident sign-ups (approve / send back with a reason), review reports (new-report queue, map of open problems, nearby-duplicate hints), set category / priority / due date, assign maintenance (locked once work starts), cancel reports or mark duplicates with a message to the resident, verify repairs, announcements and activities (pin / publish), lost & found moderation, summary report with PDF.
- **Applicant** (pending or sent back): can log in but only sees `/account/status` until approved.
- **Resident** `/resident`: report problems with severity, an optional map pin and photos (nearby open reports are suggested to follow instead of filing duplicates), log found items for turnover at the guardhouse, track progress, cancel a report that hasn't started, follow the original when yours was a duplicate, confirm or reopen a repair and rate it, announcements and upcoming activities, lost & found (report lost items, claim found ones), edit profile.
- **Maintenance** `/maintenance`: assigned tasks (urgent first, then due date), update status with notes and completion photos, return a task they can't do, work history.
- **Security** `/security`: confirm items residents bring in, record found items with a staff-only verification detail, per-item timeline, see every claim on an item side by side, verify and release to one person (ID check and notes are required; the other claimants are told), reject claims, refer deadlocks to the administrator, close lost reports.

The System Administrator creates the Subdivision Administrator, Security and Maintenance accounts (Accounts > Add account) and approves resident sign-ups.

## Everyone
Community board `/announcements` (urgent alerts with a banner until acknowledged, notices, activities with RSVP), notification bell, light/dark theme toggle (top right), search and filters on every list, "Forgot password?" on the login page.

## Forgot password and email
With no mail settings, reset emails are **saved in the `outbox` folder** and printed in the PowerShell window, so you can demo it offline. To send real email, set these before `py app.py` (example for Gmail with an app password):
```
$env:SMTP_HOST="smtp.gmail.com"; $env:SMTP_PORT="587"
$env:SMTP_USER="you@gmail.com"; $env:SMTP_PASSWORD="your-app-password"
$env:PUBLIC_URL="http://127.0.0.1:5000"     # the address used in the emailed link
```

## Backup and restore
System administrator > Backup downloads one `.sql` file. Restore with phpMyAdmin > Import. Photos are files, so copy the `uploads` folder as well.

## Security notes
Server-side logins (logout kills copied cookies), 30-minute idle logout, login lockout after 5 failures, password rules (10+ characters, letters and numbers), uploaded photos are re-encoded and only visible to people allowed to see that report, no-cache headers so Back after logout shows nothing.
Debug mode is off. For development with auto-reload: `$env:FLASK_DEBUG="1"; py app.py`. Set `USE_HTTPS=1` once the site is served over HTTPS. Keep `.secret_key` private and never share it in a zip or repository: it is created automatically on first run (or set `SECRET_KEY`).
Database settings can be overridden with `DB_HOST`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`.

## Map
The map uses Leaflet 1.9.4 (jsDelivr, integrity-checked) and OpenStreetMap tiles, so it needs internet. Offline, forms still work with a written location. Set the subdivision center and allowed radius in System settings.

## Not built yet
Visitor log, incident log, vehicle registration, shift reports, resident directory and monthly dues were dropped from the plan (their tables were removed in `upgrade_v4.sql`).
