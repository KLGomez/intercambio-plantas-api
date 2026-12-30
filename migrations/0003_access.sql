ALTER TABLE memberships ADD COLUMN changed_by TEXT REFERENCES profiles;
ALTER TABLE memberships ADD COLUMN internal_reason TEXT;

CREATE INDEX memberships_queue ON memberships(group_id, status, requested_at);
CREATE INDEX memberships_account ON memberships(uid, group_id);

CREATE TRIGGER audit_join AFTER INSERT ON memberships
WHEN NEW.changed_by IS NOT NULL
BEGIN
  INSERT INTO membership_events(group_id,uid,revision,previous,decision,actor,decided_at,reason)
  VALUES(NEW.group_id,NEW.uid,NEW.revision,NULL,NEW.status,NEW.changed_by,unixepoch(),NEW.internal_reason);
END;

CREATE TRIGGER audit_membership AFTER UPDATE OF revision ON memberships
WHEN NEW.revision != OLD.revision AND NEW.changed_by IS NOT NULL
BEGIN
  INSERT INTO membership_events(group_id,uid,revision,previous,decision,actor,decided_at,reason)
  VALUES(NEW.group_id,NEW.uid,NEW.revision,OLD.status,NEW.status,NEW.changed_by,unixepoch(),NEW.internal_reason);

  INSERT INTO notifications(recipient,event_id,kind,ref,created_at)
  SELECT NEW.uid, 'membership:' || NEW.group_id || ':' || NEW.revision,
         'membership.' || NEW.status, NEW.group_id, unixepoch()
  WHERE NEW.status <> OLD.status AND NEW.changed_by <> NEW.uid;
END;
