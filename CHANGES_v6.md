# v6: Workflow & operational flow (Section 1)

Run `upgrade_v6.sql` once on an existing database (fresh installs: `database.sql` already includes it).
Everything is **additive**: new columns, tables and ENUM values. Nothing is dropped and no URL was removed.

## Database changes
| Table | Change | Why |
|---|---|---|
| `users` | `status` adds `rejected`; new `phase`, `block`, `lot`, `street`, `residency`, `review_note`, `reviewed_by`, `reviewed_at`, `submitted_at` | Phase/Block/Lot verification, send-back with a reason |
| `maintenance_requests` | new `severity` (resident's view), `latitude`/`longitude` (problem pin), `reviewed_by`/`reviewed_at` | Severity, map pin, review stage |
| `maintenance_requests` | two category names renamed: Streetlights → Damaged streetlight, Garbage collection → Garbage accumulation | Matches the study's categories; other old names stay valid |
| `lost_found` | `status` adds `turnover`; new `received_by`, `received_at`, `hidden_detail`, `close_note`, `referred`, `admin_decision` | Resident-found items, chain of custody, office decisions |
| `lost_found_history` | new table | Per-item audit timeline |
| `announcements` | `kind` becomes `alert`/`notice`/`activity` (old `announcement` rows become `notice`); new `event_time`, `venue`, `expires_on`, `requires_ack`, `rsvp_enabled`, `updated_at` | Urgent vs routine, expiry, acknowledgment, RSVP |
| `announcement_acks`, `announcement_rsvps` | new tables | Acknowledgments and RSVPs |
| `settings` | `map_lat`, `map_lng`, `map_zoom`, `map_radius_m`, `emergency_note`, `schema_version=6` | Map and emergency guidance, editable in System settings |

## New routes
- `/account/status` (applicants), `/subdivision/residents` and `/subdivision/residents/<id>/review`
- `/resident/reports/nearby` (JSON), `/resident/reports/<id>/follow`, `/subdivision/reports/<id>/review`, `/subdivision/reports/map`
- `/resident/lost-found/found`, `/security/items/<id>`, `/security/found/<id>/receive`, `/security/found/<id>/hidden`, `/security/found/<id>/close-found`, `/subdivision/lost-found/<id>`, `/subdivision/lost-found/<id>/decide`
- `/announcements` (every role), `/announcements/<id>/ack`, `/announcements/<id>/rsvp`, `/subdivision/announcements/<id>`
- `/resident/announcements` still works and now redirects to `/announcements`.

## Behaviour changes to know about
- **Pending and rejected accounts can now log in**, but every page except their status page redirects there. Inactive accounts are still blocked.
- Subdivision Administrators can approve residents (not staff). System Administrators can approve anyone.
- Emails go out on sign-up received, approved, and sent back (saved to `outbox/` when SMTP isn't set). Mail failures are written to the error log and never break the page.
- Maintenance must write a completion note (plus a photo, as before) to mark a task Completed.
- Deactivating a maintenance account returns their unfinished tasks to the office and notifies it.
- A found item a resident logs isn't listed for claims until security confirms receipt.
- CSP now allows `cdn.jsdelivr.net` (Leaflet) and `tile.openstreetmap.org`. `geolocation=(self)` is allowed only for the "Use my current location" button on the report form.

## Bugs fixed
- "Reports I'm following" was rendered inside the page `<title>` and never showed.
- `[cite: …]` text was visible on the sign-in and sign-up pages.
- 405 and other HTTP errors now get the friendly error page.
- The theme toggle didn't persist inside the app (`theme.js` and `app.js` used different keys), and both icons showed. This is patched now; the full theme unification is part of Section 2.
- Elements hidden with the `hidden` attribute could still display because CSS `display:` overrode it.

# v6.1: UI/UX & design layout (Section 2, desktop/browser first)

No database or route changes. Two extra filters were added to an existing page: `/maintenance/tasks?status=overdue|soon|reopened`.

## One theme system
- Sign-in and sign-up now use the same layout and light/dark palette as every other page. `static/css/theme.css` and the 3-way Light/Nature/Dark switch were removed.
- `theme.js` sets the theme before the page draws (no flash). A first visit follows the computer's light/dark setting, and a saved "nature" choice from older versions carries over as dark.
- Text colors were checked against WCAG AA (4.5:1) on page, panel and badge backgrounds in both themes. One light-theme green was darkened to pass.

## One status vocabulary
- `STATUS` in `common.py` defines the label and tone for report stages, task status, found items, lost reports, claims, accounts, posts and priority. Templates use the `status()`, `stage()`, `lf_status()` and `post_status()` macros, so a state reads the same on every page.
- Badges combine text, color and a shape (✓, ◆, !, ○), so they never rely on color alone. Priority is shown as text with a side rule ("High priority"), so it can't be mistaken for a status.

## Role landing pages
- Each dashboard opens with **Needs your attention**: only items with work waiting, each linking to the filtered list, or an "all caught up" note. After that come the role's main actions, its work queues, and an at-a-glance strip.
- System health adds a reminder when no backup has been downloaded in 7 days.
- The admin sidebars are grouped (Operations / Community / Insights; People / Records / System).

## Lists, forms, dialogs
- Every filtered list shows a result count, the filters in use (with "Clear all"), and a note when it reaches the 200-row cap.
- Every list and panel has an empty state that explains why it's empty and offers the next step.
- Table headers stay visible while scrolling; dialogs keep their buttons in view; the post dialog is wider.
- The report form shows the details on the left and the map with nearby reports on the right on wide screens. On narrow windows it stacks.

# v6.2: Glass design (sign-in now, whole system on standby)

No database changes are required. Two optional settings rows (`ui_style`, `auth_bg`) were added to `upgrade_v6.sql` and `database.sql` for reference; the app uses defaults when they are missing.

- **Sign-in, sign-up, forgot/reset password, account status:** a full-screen background photo, softly blurred, behind a see-through frosted card. This works in both the light and dark themes.
- **Background photo:** a default image ships in `static/img/auth-bg.jpg`. The System Administrator can upload a real photo of the subdivision under Settings > Look and feel; it's checked, its location data is removed, and it's stored in `uploads/`. There is also an option to go back to the default. The photo is served at `/brand/background`, which is public on purpose so the sign-in page can show it.
- **Whole-system glass (standby):** Settings > Look and feel > **Glass** makes every page use the same blurred photo with frosted panels. The default is **Classic**, so nothing changes until someone switches it.
- **Readability:** card opacity and overlay strength were calculated so every text colour meets WCAG AA (4.5:1) even over a pure-white or pure-black photo (`tests/glass_contrast.py`). Browsers without blur support, and people whose computer asks for reduced transparency, get near-solid cards instead.

# v7: Changes from the professor's review

Run **`upgrade_v7.sql`** once, after `upgrade_v6.sql` (phpMyAdmin > SQL tab). It's additive only. Fresh installs: `database.sql` already includes it.

| Professor's note | What changed |
|---|---|
| *Unsaon pag kahibaw nga resident jud ang nag register?* | **Residents' masterlist.** The subdivision office keeps the HOA list (Subdivision Admin > Resident verification > Residents' masterlist). It can be imported by pasting rows from Excel or uploading a CSV, and downloaded again as CSV. Every sign-up is compared with it automatically: *On the residents' list* / *Lot listed, name differs* / *Lot not on the list*. No ID photos are stored. |
| *System admin part sa new register account, dapat mo agi pa ni subdivision admin* | **Two-step approval.** (1) The Subdivision Admin verifies residency → status `verified`. (2) The System Admin activates → `active`. The System Admin cannot activate a resident the office hasn't verified; either step can send the sign-up back with a reason. The applicant's status page shows both steps. |
| *Name sa ni report makita sa maintenance staff* | Maintenance task pages and lists show **Reported by** (name only), plus how many neighbours reported the same problem. Address and phone stay hidden. |
| *Automatic assign (Report a problem & Lost and found)* | **Automatic assignment by workload.** New reports go to the active maintenance staff member with the fewest open tasks, with a due date set from the severity (serious 2 days, moderate 5, minor 10). Possible duplicates wait for the office instead. New lost reports, items residents found, claims and theft reports go to the least busy security guard, and any guard can "Take it". When maintenance staff are deactivated, their tasks are reassigned automatically. Each kind can be switched off in System Settings, and the Subdivision Admin can still reassign anything. |
| *Gikawatan* | **Theft reports.** Residents report a theft to the security desk (what was taken, what happened, where/when, optional photo and blotter number). Security updates the status (*Reported → Being checked → Referred to barangay/police → Resolved / Closed*) with notes the resident sees, or staff-only notes. An outcome is required to resolve or close. Items handed in to lost & found are matched against open theft reports, and the subdivision office has a read-only overview. Every screen tells residents to call 911 or the guardhouse if it's happening now. |
| *Ibalik ang visitor log* | **Visitor log.** Guards log walk-ins (who, visiting whom, purpose, plate, party size) with time in/out, and see *Expected today* and *Inside now*. Residents pre-register expected visitors (up to 30 days ahead) and get a notification when they arrive. The office has a read-only log. It records time in/out at the gate only; nothing tracks where visitors go. |
| *Try ug daghan nga report ang specific maintenance personnel* | **`seed_demo.py`** loads demo reports for testing: `py seed_demo.py --maintenance USERNAME --count 40`, or `--spread` to divide them by workload, and `--clean` to remove them. Demo reports start with "[DEMO]". Use it on a test copy, not the live database. |
| *Arrange ang design* | Covered by the Section 2 redesign (v6.1/v6.2). |

New pages: `/subdivision/masterlist`, `/subdivision/theft`, `/subdivision/visitors`, `/security/visitors`, `/security/theft`, `/resident/visitors`, `/resident/theft`.

# v8: Layout refresh and clearer menu

No database or route changes.

- **Sign-in pages:** the light/dark switch was removed from sign-in, sign-up, forgot/reset password and account status. They always use the dark glass look. To use light instead, change `data-theme="dark"` in `templates/auth.html`.
- **More room, calmer look:** one spacing scale (4/8/12/16/24/32/48 px) is used throughout, and page content is capped at 1320 px and centred on wide screens. Headings are a little smaller without the glowing underline, and panels, cards, tables and forms have more padding. Urgent alerts are compact one-line banners.
- **Tabs:** underlined like a tab bar, so they no longer look like buttons or filter chips.
- **Filters:** one row of same-height controls, with the search box given priority width.
- **Subdivision dashboard:** "Needs assigning" is full width, with "Ready to verify" and "Upcoming activities" side by side below it.
- **Menu:**
  - Every link has an icon, a 44 px tall hover area and a clear active state (gold background and edge bar).
  - Section labels (Operations, Community, …) are small dimmed dividers with a rule, and can't be clicked.
  - There's more space between items. Security, maintenance and residents now get section labels too.
  - The bottom of the sidebar shows the user's initials and role, with icon links for Change password and Log out.
- On narrow windows the menu becomes rows of icon + text links and the section labels hide.

# v9: Map that works without internet

No database changes. New settings are created the first time they're saved: `map_mode`, `plan_img`, `plan_w_m`, `plan_h_m`.

- **Site plan map (default):** a drawing of the subdivision (`static/img/site-plan.svg`) replaces the internet map. It shows the streets, Phase 1 and 2, numbered blocks with lots, the gate and guardhouse, clubhouse, park, chapel, court, hall, water tank and drainage canal. It needs no internet.
  - Residents tap the plan to pin a problem, with + / − zoom and drag to move.
  - Staff see pins on the same plan; clicking a pin opens the report.
  - Pins are still saved as coordinates (the plan is drawn to a 900 × 600 m scale around the centre set in Settings), so "already reported nearby" and duplicate checks work as before.
- **Real site plan:** the System Administrator can upload a scan or photo of the actual subdivision plan (north up) under Settings > Map, and enter its real width in metres; the height follows the picture. There's also an option to go back to the built-in plan. The built-in one is marked *illustrative, not to survey accuracy*.
- **Online map:** still available under Settings > Map > Online map. If it can't load (no internet), the site plan appears automatically.
- In site-plan mode the "Use my current location" button and the "Open in Google Maps" link are hidden, because GPS positions don't line up with a drawn plan.
- `seed_demo.py` now places demo pins inside the plan area.

## v9.1 — Lost & Found: neighbors can see lost reports
- Residents now see a "Lost by neighbors" section on Lost & found (open lost reports from other residents, name shortened e.g. "Juan D.").
- Found items by residents were already public only after security confirms receipt at the guardhouse (Turnover → Open). No database change.

## v9.2 — Lost & Found posts are announced to everyone
- A new lost report, and a found item once it is listed at the guardhouse (security receives it or logs it), now sends a notification to every active resident and the subdivision admin, like an announcement. The poster is skipped. No database change.

## v9.3 — Full demo data: `py seed_demo.py --all`
- Creates one account for every role (sysadmin, subadmin, 2 security, 2 maintenance, 5 residents) and 3 sign-up applicants (waiting, verified, rejected). Password for all: `DemoLogin2026`.
- Fills every module: problem reports in every status with map pins, Lost & Found at every stage (turnover, open, claimed with 2 competing claims, referred, released, closed), an alert/notice/activity with acknowledgements and RSVPs, theft reports, the visitor log, masterlist entries and notifications.
- Safe to run twice. `py seed_demo.py --clean` removes all demo accounts and everything they own. No schema change; needs v6 and v7 applied.
