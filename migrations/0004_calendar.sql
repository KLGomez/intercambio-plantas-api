ALTER TABLE groups ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE groups ADD COLUMN zone_key TEXT;
CREATE INDEX group_zone ON groups(zone_key);
ALTER TABLE trades ADD COLUMN reconfirm_a INTEGER NOT NULL DEFAULT 0;
ALTER TABLE trades ADD COLUMN reconfirm_b INTEGER NOT NULL DEFAULT 0;

-- One transition owns stock release, including cancellation after a partial delivery.
CREATE TRIGGER release_cancelled AFTER UPDATE OF status ON trades
WHEN NEW.status='cancelled' AND OLD.status IN ('confirmed','partial')
BEGIN
  UPDATE items SET
    available=available+(SELECT quantity-delivered FROM trade_lines WHERE trade_id=NEW.id AND item_id=items.id),
    reserved=reserved-(SELECT quantity-delivered FROM trade_lines WHERE trade_id=NEW.id AND item_id=items.id)
  WHERE id IN (SELECT item_id FROM trade_lines WHERE trade_id=NEW.id);
END;

CREATE TRIGGER calendar_notice AFTER UPDATE OF revision ON meetings
WHEN NEW.starts<>OLD.starts OR NEW.ends<>OLD.ends OR NEW.status='cancelled'
BEGIN
  INSERT INTO notifications(recipient,event_id,kind,ref,created_at)
  SELECT uid,'meeting:'||NEW.id||':'||NEW.revision,
         CASE NEW.status WHEN 'cancelled' THEN 'meeting.cancelled' ELSE 'meeting.rescheduled' END,
         NEW.id,unixepoch()
  FROM (
    SELECT party_a AS uid FROM trades WHERE meeting_id=NEW.id AND status IN ('pending','negotiating','confirmed','partial')
    UNION
    SELECT party_b FROM trades WHERE meeting_id=NEW.id AND status IN ('pending','negotiating','confirmed','partial')
    UNION
    SELECT uid FROM favorites WHERE meeting_id=NEW.id
  );

  UPDATE trades SET
    status=CASE WHEN NEW.status='cancelled' THEN 'cancelled' ELSE status END,
    meeting_revision=CASE WHEN status IN ('pending','negotiating') THEN NEW.revision ELSE meeting_revision END,
    revision=revision+1,accepted_a=NULL,accepted_b=NULL,reconfirm_a=0,reconfirm_b=0,
    chat_until=CASE WHEN NEW.status='cancelled' THEN min(chat_until,unixepoch())
                    WHEN chat_until>unixepoch() THEN NEW.ends+172800 ELSE chat_until END
  WHERE meeting_id=NEW.id AND status IN ('pending','negotiating','confirmed','partial');
END;
