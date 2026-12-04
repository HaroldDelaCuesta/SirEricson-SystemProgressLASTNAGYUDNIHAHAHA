-- FRESH INSTALL. Import in phpMyAdmin (Import tab).
-- WARNING: the next line wipes any old subdivision_db. If you already have data you want to keep,
-- do NOT import this file; run upgrade_v6.sql instead (it keeps your data).
DROP DATABASE IF EXISTS subdivision_db;
CREATE DATABASE subdivision_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE subdivision_db;

CREATE TABLE users (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  full_name     VARCHAR(120) NOT NULL,
  username      VARCHAR(40)  NOT NULL UNIQUE,
  email         VARCHAR(120) NOT NULL UNIQUE,
  phone         VARCHAR(30)  DEFAULT NULL,
  address       VARCHAR(160) DEFAULT NULL,        -- display text built from phase/block/lot/street
  phase         VARCHAR(20)  DEFAULT NULL,
  block         VARCHAR(20)  DEFAULT NULL,
  lot           VARCHAR(20)  DEFAULT NULL,
  street        VARCHAR(80)  DEFAULT NULL,
  residency     ENUM('owner','tenant','household') DEFAULT NULL,
  password_hash VARCHAR(255) NOT NULL,
  role          ENUM('sysadmin','subadmin','security','maintenance','resident') NOT NULL,
  status        ENUM('pending','verified','active','inactive','rejected') NOT NULL DEFAULT 'pending',  -- verified = Subdivision Admin checked residency; System Admin activates
  must_change_password TINYINT(1) NOT NULL DEFAULT 0,
  review_note   VARCHAR(500) DEFAULT NULL,        -- why a sign-up was rejected (shown to the applicant)
  reviewed_by   INT DEFAULT NULL,
  reviewed_at   DATETIME DEFAULT NULL,
  submitted_at  DATETIME DEFAULT NULL,            -- first sign-up or latest resubmission
  verified_by   INT DEFAULT NULL,                 -- Subdivision Admin who confirmed residency (step 1 of 2)
  verified_at   DATETIME DEFAULT NULL,
  verify_note   VARCHAR(300) DEFAULT NULL,
  created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  last_login    TIMESTAMP NULL DEFAULT NULL,
  INDEX idx_users_lot (phase, block, lot)
) ENGINE=InnoDB;

CREATE TABLE settings (
  key_name VARCHAR(60) PRIMARY KEY,
  value    VARCHAR(255) NOT NULL
) ENGINE=InnoDB;
INSERT INTO settings (key_name, value) VALUES ('allow_registration','1'), ('site_name','Report IT'),
  ('ui_style','classic'), ('auth_bg',''),
  ('map_lat','10.2447'), ('map_lng','123.7964'), ('map_zoom','17'), ('map_radius_m','1500'),
  ('emergency_note','For emergencies (fire, crime, medical, or anyone in danger) call 911 or go to the guardhouse right away. Reports here are not monitored around the clock.'),
  ('schema_version','7'), ('auto_assign_reports','1'), ('auto_assign_lostfound','1');

CREATE TABLE system_errors (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  user_id    INT DEFAULT NULL,
  path       VARCHAR(255),
  message    TEXT,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- ---------- security ----------
CREATE TABLE user_sessions (
  token      VARCHAR(64) PRIMARY KEY,
  user_id    INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_seen  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  ip         VARCHAR(45),
  user_agent VARCHAR(255),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE login_attempts (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  identifier VARCHAR(120) NOT NULL,
  ip         VARCHAR(45) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (identifier, created_at),
  INDEX (ip, created_at)
) ENGINE=InnoDB;

CREATE TABLE login_history (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  user_id    INT DEFAULT NULL,
  identifier VARCHAR(120) NOT NULL,
  success    TINYINT(1) NOT NULL,
  reason     VARCHAR(40) NOT NULL,
  ip         VARCHAR(45),
  user_agent VARCHAR(255),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (user_id, created_at),
  INDEX (created_at)
) ENGINE=InnoDB;

CREATE TABLE audit_log (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  user_id    INT DEFAULT NULL,
  action     VARCHAR(60) NOT NULL,
  detail     VARCHAR(255) DEFAULT NULL,
  ip         VARCHAR(45),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (created_at),
  INDEX (action, ip, created_at)
) ENGINE=InnoDB;

CREATE TABLE password_resets (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  user_id    INT NOT NULL,
  token_hash CHAR(64) NOT NULL UNIQUE,
  expires_at DATETIME NOT NULL,
  used_at    DATETIME DEFAULT NULL,
  ip         VARCHAR(45),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE notifications (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  user_id    INT NOT NULL,
  message    VARCHAR(255) NOT NULL,
  link       VARCHAR(255) DEFAULT NULL,
  is_read    TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (user_id, is_read, created_at),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- ---------- resident problem reports ----------
CREATE TABLE maintenance_requests (
  id                INT AUTO_INCREMENT PRIMARY KEY,
  resident_id       INT NOT NULL,
  assigned_to       INT DEFAULT NULL,
  category          VARCHAR(60) NOT NULL DEFAULT 'Uncategorized',
  priority          ENUM('low','normal','high','urgent') NOT NULL DEFAULT 'normal',   -- set by the office
  severity          ENUM('low','medium','high') NOT NULL DEFAULT 'medium',          -- as reported by the resident
  location          VARCHAR(160),
  latitude          DECIMAL(9,6) DEFAULT NULL,    -- map pin of the PROBLEM (never a person's live location)
  longitude         DECIMAL(9,6) DEFAULT NULL,
  description       TEXT NOT NULL,
  status            ENUM('pending','in_progress','completed','cancelled') NOT NULL DEFAULT 'pending',
  cancel_reason     VARCHAR(20) DEFAULT NULL,
  cancel_message    TEXT,
  duplicate_of      INT DEFAULT NULL,
  cancelled_by      INT DEFAULT NULL,
  cancelled_at      DATETIME DEFAULT NULL,
  work_notes        TEXT,
  verified          TINYINT(1) NOT NULL DEFAULT 0,
  due_date          DATE DEFAULT NULL,
  resident_response ENUM('none','confirmed','reopened') NOT NULL DEFAULT 'none',
  reopen_note       TEXT,
  rating            TINYINT DEFAULT NULL,
  feedback          TEXT,
  reviewed_by       INT DEFAULT NULL,
  reviewed_at       DATETIME DEFAULT NULL,
  created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  assigned_at       DATETIME DEFAULT NULL,
  auto_assigned     TINYINT(1) NOT NULL DEFAULT 0,
  completed_at      DATETIME DEFAULT NULL,
  updated_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  INDEX (status), INDEX (assigned_to, status), INDEX (resident_id),
  INDEX idx_mr_geo (latitude, longitude), INDEX idx_mr_cat (category, status),
  FOREIGN KEY (resident_id) REFERENCES users(id),
  FOREIGN KEY (assigned_to) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE report_photos (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  request_id  INT NOT NULL,
  file        VARCHAR(64) NOT NULL UNIQUE,
  kind        ENUM('report','completion') NOT NULL,
  uploaded_by INT NOT NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (request_id) REFERENCES maintenance_requests(id) ON DELETE CASCADE,
  FOREIGN KEY (uploaded_by) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE report_history (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  request_id INT NOT NULL,
  actor_id   INT DEFAULT NULL,
  text       VARCHAR(500) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (request_id, created_at),
  FOREIGN KEY (request_id) REFERENCES maintenance_requests(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- residents who also reported the same problem follow the original report and get its updates
CREATE TABLE report_followers (
  request_id INT NOT NULL,
  user_id    INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (request_id, user_id),
  FOREIGN KEY (request_id) REFERENCES maintenance_requests(id) ON DELETE CASCADE,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- ---------- lost and found ----------
CREATE TABLE lost_found (
  id                 INT AUTO_INCREMENT PRIMARY KEY,
  reported_by        INT NOT NULL,                 -- who logged it: a guard, or a resident (lost report, or found item to turn over)
  handled_by         INT DEFAULT NULL,
  assigned_to        INT DEFAULT NULL,             -- security personnel responsible (auto-assigned)
  released_by        INT DEFAULT NULL,             -- the guard who handed the item back
  received_by        INT DEFAULT NULL,             -- found items: the guard who has it at the guardhouse
  received_at        DATETIME DEFAULT NULL,
  kind               ENUM('lost','found') NOT NULL,
  item_name          VARCHAR(120) NOT NULL,
  description        TEXT,
  location           VARCHAR(160),
  finder_name        VARCHAR(120) DEFAULT NULL,
  photo              VARCHAR(64) DEFAULT NULL,
  status             ENUM('turnover','open','claimed','released','closed','removed') NOT NULL DEFAULT 'open',
  hidden_detail      VARCHAR(300) DEFAULT NULL,    -- staff only: a detail kept back to test claims
  close_note         VARCHAR(300) DEFAULT NULL,
  referred           TINYINT(1) NOT NULL DEFAULT 0,
  admin_decision     VARCHAR(500) DEFAULT NULL,
  verification_notes TEXT,
  id_checked         VARCHAR(80) DEFAULT NULL,
  released_to        VARCHAR(120) DEFAULT NULL,
  released_at        DATETIME DEFAULT NULL,
  created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  INDEX (kind, status),
  FOREIGN KEY (reported_by) REFERENCES users(id),
  FOREIGN KEY (handled_by)  REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE lost_found_history (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  item_id    INT NOT NULL,
  actor_id   INT DEFAULT NULL,
  text       VARCHAR(500) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (item_id, created_at),
  FOREIGN KEY (item_id) REFERENCES lost_found(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- one row per person claiming a found item, so several people can claim the same one
CREATE TABLE lost_found_claims (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  item_id       INT NOT NULL,
  claimant_id   INT NOT NULL,
  details       TEXT NOT NULL,
  status        ENUM('pending','rejected','released','withdrawn') NOT NULL DEFAULT 'pending',
  decision_note VARCHAR(500) DEFAULT NULL,
  decided_by    INT DEFAULT NULL,
  decided_at    DATETIME DEFAULT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (item_id, status), INDEX (claimant_id),
  FOREIGN KEY (item_id) REFERENCES lost_found(id) ON DELETE CASCADE,
  FOREIGN KEY (claimant_id) REFERENCES users(id)
) ENGINE=InnoDB;

-- ---------- announcements and activities ----------
CREATE TABLE announcements (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  author_id  INT NOT NULL,
  kind       ENUM('alert','notice','activity') NOT NULL DEFAULT 'notice',
  title      VARCHAR(160) NOT NULL,
  body       TEXT NOT NULL,
  event_date DATE DEFAULT NULL,
  event_time TIME DEFAULT NULL,
  venue      VARCHAR(160) DEFAULT NULL,
  expires_on DATE DEFAULT NULL,                    -- hidden from residents after this day
  published  TINYINT(1) NOT NULL DEFAULT 0,
  pinned     TINYINT(1) NOT NULL DEFAULT 0,
  requires_ack TINYINT(1) NOT NULL DEFAULT 0,
  rsvp_enabled TINYINT(1) NOT NULL DEFAULT 0,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  FOREIGN KEY (author_id) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE announcement_acks (
  announcement_id INT NOT NULL,
  user_id         INT NOT NULL,
  created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (announcement_id, user_id),
  FOREIGN KEY (announcement_id) REFERENCES announcements(id) ON DELETE CASCADE,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE announcement_rsvps (
  announcement_id INT NOT NULL,
  user_id         INT NOT NULL,
  response        ENUM('going','interested') NOT NULL,
  updated_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (announcement_id, user_id),
  INDEX (announcement_id, response),
  FOREIGN KEY (announcement_id) REFERENCES announcements(id) ON DELETE CASCADE,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- ---------- v7: masterlist, theft reports, visitor log ----------
CREATE TABLE resident_masterlist (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  phase      VARCHAR(20)  DEFAULT NULL,
  block      VARCHAR(20)  NOT NULL,
  lot        VARCHAR(20)  NOT NULL,
  full_name  VARCHAR(120) NOT NULL,
  note       VARCHAR(160) DEFAULT NULL,
  phase_key  VARCHAR(20)  NOT NULL DEFAULT '',     -- normalized copies used for matching ('Blk 04' -> '4')
  bl_key     VARCHAR(45)  NOT NULL,
  added_by   INT DEFAULT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_ml_key (bl_key, phase_key)
) ENGINE=InnoDB;

CREATE TABLE theft_reports (
  id           INT AUTO_INCREMENT PRIMARY KEY,
  resident_id  INT NOT NULL,
  assigned_to  INT DEFAULT NULL,                     -- security personnel handling it
  stolen_items VARCHAR(200) NOT NULL,                -- what was taken (not 'items': that name clashes in templates)
  description  TEXT NOT NULL,
  location     VARCHAR(160) DEFAULT NULL,
  latitude     DECIMAL(9,6) DEFAULT NULL,
  longitude    DECIMAL(9,6) DEFAULT NULL,
  occurred_at  DATETIME DEFAULT NULL,                -- when the resident thinks it happened
  photo        VARCHAR(64) DEFAULT NULL,
  status       ENUM('open','investigating','referred','resolved','closed') NOT NULL DEFAULT 'open',
  police_ref   VARCHAR(80) DEFAULT NULL,             -- barangay / police blotter number, if the resident filed one
  outcome      VARCHAR(500) DEFAULT NULL,
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   TIMESTAMP NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  INDEX (status), INDEX (assigned_to, status), INDEX (resident_id),
  FOREIGN KEY (resident_id) REFERENCES users(id)
) ENGINE=InnoDB;

CREATE TABLE theft_history (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  report_id  INT NOT NULL,
  actor_id   INT DEFAULT NULL,
  text       VARCHAR(500) NOT NULL,
  internal   TINYINT(1) NOT NULL DEFAULT 0,          -- 1 = staff-only note, hidden from the resident
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (report_id, created_at),
  FOREIGN KEY (report_id) REFERENCES theft_reports(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE visitors (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  host_id        INT DEFAULT NULL,                   -- resident being visited (NULL = office / common area)
  host_label     VARCHAR(160) DEFAULT NULL,          -- e.g. "Clubhouse" when there's no resident host
  visitor_name   VARCHAR(120) NOT NULL,
  party_size     TINYINT UNSIGNED NOT NULL DEFAULT 1,
  purpose        VARCHAR(160) DEFAULT NULL,
  vehicle_plate  VARCHAR(20)  DEFAULT NULL,
  expected_date  DATE DEFAULT NULL,                  -- set when a resident pre-registers
  status         ENUM('expected','inside','left','cancelled') NOT NULL DEFAULT 'inside',
  time_in        DATETIME DEFAULT NULL,
  time_out       DATETIME DEFAULT NULL,
  pre_registered TINYINT(1) NOT NULL DEFAULT 0,
  created_by     INT NOT NULL,                       -- the resident who pre-registered, or the guard
  logged_in_by   INT DEFAULT NULL,                   -- guard who let them in
  logged_out_by  INT DEFAULT NULL,
  notes          VARCHAR(300) DEFAULT NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX (status, expected_date), INDEX (host_id), INDEX (time_in)
) ENGINE=InnoDB;
