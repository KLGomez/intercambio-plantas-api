-- A temporary slot owns an opaque upload key, never a client-supplied path.
ALTER TABLE items ADD COLUMN initial_groups TEXT;
ALTER TABLE items ADD COLUMN search_terms TEXT;
ALTER TABLE items ADD COLUMN public_opt_in INTEGER NOT NULL DEFAULT 0;

CREATE TRIGGER replace_album_photo AFTER UPDATE OF detail_id ON photo_slots
WHEN OLD.item_id IS NOT NULL AND NEW.detail_id<>OLD.detail_id
BEGIN
  UPDATE items SET version=version+1 WHERE id=OLD.item_id;
  UPDATE item_groups SET reviewed_version=NULL WHERE item_id=OLD.item_id;
  INSERT INTO media_cleanup(asset_id,retry_at) VALUES(OLD.detail_id,unixepoch());
  INSERT INTO media_cleanup(asset_id,retry_at)
    SELECT OLD.preview_id,unixepoch() WHERE OLD.preview_id IS NOT NULL;
END;

CREATE TRIGGER publish_album_item AFTER INSERT ON items
WHEN NEW.initial_groups IS NOT NULL
BEGIN
  UPDATE photo_slots SET item_id=NEW.id,expires_at=NULL
    WHERE owner=NEW.owner AND detail_id=NEW.id AND item_id IS NULL;
  SELECT RAISE(ABORT,'missing_slot') WHERE changes()<>1;
  INSERT INTO item_groups(group_id,item_id,added_at,featured_at,opted_in)
    SELECT value,NEW.id,unixepoch(),unixepoch(),NEW.public_opt_in FROM json_each(NEW.initial_groups);
  INSERT INTO item_terms(group_id,item_id,term)
    SELECT g.value,NEW.id,t.value FROM json_each(NEW.initial_groups) g CROSS JOIN json_each(NEW.search_terms) t;
END;

CREATE TRIGGER retire_album_item AFTER UPDATE OF status ON items
WHEN NEW.status='archived' AND OLD.status!='archived'
BEGIN
  DELETE FROM photo_slots WHERE item_id=NEW.id;
  DELETE FROM item_groups WHERE item_id=NEW.id;
END;

CREATE TRIGGER enqueue_old_photo AFTER DELETE ON photo_slots
BEGIN
  INSERT OR IGNORE INTO media_cleanup(asset_id,retry_at)
    SELECT OLD.detail_id,unixepoch() WHERE OLD.detail_id IS NOT NULL;
  INSERT OR IGNORE INTO media_cleanup(asset_id,retry_at)
    SELECT OLD.preview_id,unixepoch() WHERE OLD.preview_id IS NOT NULL;
END;

CREATE TRIGGER archive_after_delivery AFTER UPDATE OF delivered ON items
WHEN NEW.delivered>OLD.delivered AND NEW.available=0 AND NEW.reserved=0
BEGIN
  UPDATE items SET status='archived',version=version+1 WHERE id=NEW.id;
END;
