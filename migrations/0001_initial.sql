-- Instantes en segundos Unix UTC. Identificadores opacos generados por la API.
CREATE TABLE profiles (
  uid TEXT PRIMARY KEY, alias TEXT NOT NULL, zone TEXT,
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  admin INTEGER NOT NULL DEFAULT 0 CHECK(admin IN (0,1))
) STRICT;
CREATE TABLE groups (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, zone TEXT NOT NULL,
  timezone TEXT NOT NULL DEFAULT 'America/Argentina/Buenos_Aires',
  recurrence TEXT, integrated INTEGER NOT NULL DEFAULT 0 CHECK(integrated IN (0,1))
) STRICT;
CREATE TABLE memberships (
  group_id TEXT REFERENCES groups, uid TEXT REFERENCES profiles,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','withdrawn','approved','rejected','suspended','revoked')),
  role TEXT NOT NULL DEFAULT 'member' CHECK(role IN ('member','organizer','contributor')),
  can_review INTEGER NOT NULL DEFAULT 0 CHECK(can_review=0 OR (can_review=1 AND role='organizer')),
  requested_at INTEGER NOT NULL, rules_at INTEGER, revision INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(group_id,uid)
) STRICT;
CREATE TABLE membership_events (
  group_id TEXT, uid TEXT, revision INTEGER, previous TEXT, decision TEXT NOT NULL,
  actor TEXT NOT NULL REFERENCES profiles, decided_at INTEGER NOT NULL, reason TEXT,
  PRIMARY KEY(group_id,uid,revision),
  FOREIGN KEY(group_id,uid) REFERENCES memberships
) STRICT;
CREATE TABLE meetings (
  id TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES groups, place TEXT NOT NULL,
  starts INTEGER NOT NULL, ends INTEGER NOT NULL CHECK(ends>starts),
  status TEXT NOT NULL CHECK(status IN ('tentative','confirmed','cancelled','closed')),
  load_status TEXT NOT NULL DEFAULT 'draft' CHECK(load_status IN ('draft','published')),
  previous_start INTEGER, revision INTEGER NOT NULL DEFAULT 1, reconfirm_by INTEGER,
  verified_at INTEGER, internal_source TEXT
) STRICT;
CREATE INDEX calendar ON meetings(group_id,starts);
CREATE TABLE items (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES profiles, name TEXT NOT NULL,
  botanical TEXT, category TEXT NOT NULL CHECK(category IN ('plant','cutting','seeds','pot','supply')),
  unit TEXT NOT NULL, available INTEGER NOT NULL DEFAULT 1 CHECK(available>=0),
  reserved INTEGER NOT NULL DEFAULT 0 CHECK(reserved>=0),
  delivered INTEGER NOT NULL DEFAULT 0 CHECK(delivered>=0),
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','paused','archived')),
  version INTEGER NOT NULL DEFAULT 1, UNIQUE(id,owner),
  CHECK(status!='archived' OR (reserved=0 AND available=0))
) STRICT;
CREATE TABLE item_groups (
  group_id TEXT REFERENCES groups, item_id TEXT REFERENCES items,
  added_at INTEGER NOT NULL, featured_at INTEGER NOT NULL,
  opted_in INTEGER NOT NULL DEFAULT 0 CHECK(opted_in IN (0,1)),
  reviewed_version INTEGER, hidden INTEGER NOT NULL DEFAULT 0 CHECK(hidden IN (0,1)),
  PRIMARY KEY(group_id,item_id)
) STRICT;
CREATE INDEX recent ON item_groups(group_id,added_at DESC);
CREATE TABLE item_terms (
  group_id TEXT, term TEXT, item_id TEXT,
  PRIMARY KEY(group_id,term,item_id),
  FOREIGN KEY(group_id,item_id) REFERENCES item_groups ON DELETE CASCADE
) STRICT;
CREATE TABLE photo_slots (
  owner TEXT REFERENCES profiles, slot INTEGER CHECK(slot BETWEEN 1 AND 20),
  item_id TEXT UNIQUE, version INTEGER NOT NULL DEFAULT 1,
  detail_id TEXT UNIQUE, preview_id TEXT UNIQUE, expires_at INTEGER,
  PRIMARY KEY(owner,slot), FOREIGN KEY(item_id,owner) REFERENCES items(id,owner),
  CHECK((item_id IS NULL AND expires_at IS NOT NULL) OR
        (item_id IS NOT NULL AND detail_id IS NOT NULL AND expires_at IS NULL))
) STRICT;
CREATE TABLE media_cleanup (
  asset_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL DEFAULT 0,
  retry_at INTEGER NOT NULL, last_error TEXT
) STRICT;
CREATE INDEX cleanup_due ON media_cleanup(retry_at);
CREATE TABLE trades (
  id TEXT PRIMARY KEY, meeting_id TEXT NOT NULL REFERENCES meetings,
  meeting_revision INTEGER NOT NULL, party_a TEXT NOT NULL REFERENCES profiles,
  party_b TEXT NOT NULL REFERENCES profiles CHECK(party_b<>party_a),
  kind TEXT NOT NULL CHECK(kind IN ('gift','swap')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN
    ('pending','negotiating','confirmed','partial','completed','rejected','cancelled')),
  revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0),
  accepted_a INTEGER, accepted_b INTEGER, chat_until INTEGER NOT NULL
) STRICT;
CREATE INDEX by_a ON trades(party_a,status);
CREATE INDEX by_b ON trades(party_b,status);
CREATE INDEX by_meeting ON trades(meeting_id);
CREATE TABLE trade_lines (
  trade_id TEXT REFERENCES trades, item_id TEXT, name TEXT NOT NULL,
  sender TEXT NOT NULL, recipient TEXT NOT NULL REFERENCES profiles CHECK(sender<>recipient),
  quantity INTEGER NOT NULL CHECK(quantity>0),
  delivered INTEGER NOT NULL DEFAULT 0 CHECK(delivered BETWEEN 0 AND quantity),
  received INTEGER NOT NULL DEFAULT 0 CHECK(received BETWEEN 0 AND quantity),
  PRIMARY KEY(trade_id,item_id), FOREIGN KEY(item_id,sender) REFERENCES items(id,owner)
) STRICT;
CREATE TABLE messages (
  id TEXT PRIMARY KEY, trade_id TEXT NOT NULL REFERENCES trades, author TEXT NOT NULL REFERENCES profiles,
  body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 300), sent_at INTEGER NOT NULL
) STRICT;
CREATE INDEX conversation ON messages(trade_id,sent_at);
CREATE TABLE notifications (
  recipient TEXT REFERENCES profiles, event_id TEXT, kind TEXT NOT NULL, ref TEXT NOT NULL,
  created_at INTEGER NOT NULL, read_at INTEGER, PRIMARY KEY(recipient,event_id)
) STRICT;
CREATE TABLE operations (
  actor TEXT REFERENCES profiles, id TEXT, trade_id TEXT NOT NULL REFERENCES trades,
  revision INTEGER NOT NULL, request_hash TEXT NOT NULL, result TEXT NOT NULL,
  created_at INTEGER NOT NULL, PRIMARY KEY(actor,id)
) STRICT;
CREATE TABLE blocks (
  actor TEXT REFERENCES profiles, target TEXT REFERENCES profiles CHECK(actor<>target),
  PRIMARY KEY(actor,target)
) STRICT;
CREATE TABLE reports (
  id TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES profiles, group_id TEXT NOT NULL REFERENCES groups,
  resource TEXT NOT NULL, reason TEXT NOT NULL, created_at INTEGER NOT NULL, resolved_at INTEGER
) STRICT;
CREATE TABLE favorites (
  uid TEXT REFERENCES profiles, meeting_id TEXT REFERENCES meetings,
  PRIMARY KEY(uid,meeting_id)
) STRICT;
