-- The application writes a whole proposal in one statement. The normalized
-- lines remain the source of truth for reservations and deliveries.
ALTER TABLE trades ADD COLUMN proposal TEXT;
ALTER TABLE trades ADD COLUMN last_actor TEXT REFERENCES profiles;
ALTER TABLE trades ADD COLUMN request_key TEXT;
ALTER TABLE trades ADD COLUMN initial_request TEXT;
ALTER TABLE trade_lines ADD COLUMN item_version INTEGER;
CREATE UNIQUE INDEX trade_request ON trades(party_a,request_key) WHERE request_key IS NOT NULL;

CREATE VIEW negotiating_pairs AS
SELECT m.id meeting_id,m.revision meeting_revision,m.group_id,m.ends,
       a.uid party_a,b.uid party_b
FROM meetings m JOIN groups g ON g.id=m.group_id
JOIN memberships a ON a.group_id=g.id AND a.status='approved'
JOIN memberships b ON b.group_id=g.id AND b.status='approved' AND a.uid<>b.uid
JOIN profiles pa ON pa.uid=a.uid AND pa.active=1
JOIN profiles pb ON pb.uid=b.uid AND pb.active=1
WHERE g.integrated=1 AND m.load_status='published' AND m.status='confirmed' AND m.ends>unixepoch()
  AND NOT EXISTS(SELECT 1 FROM blocks WHERE actor=a.uid AND target=b.uid)
  AND NOT EXISTS(SELECT 1 FROM blocks WHERE actor=b.uid AND target=a.uid);

CREATE TRIGGER trade_requested AFTER INSERT ON trades WHEN NEW.proposal IS NOT NULL
BEGIN
  UPDATE trades SET initial_request=NEW.proposal WHERE id=NEW.id;
  INSERT INTO trade_lines(trade_id,item_id,name,sender,recipient,quantity,item_version)
    SELECT NEW.id,i.id,i.name,i.owner,NEW.party_a,j.value,i.version
    FROM json_each(NEW.proposal) j JOIN items i ON i.id=j.key;
  INSERT INTO notifications(recipient,event_id,kind,ref,created_at)
    VALUES(NEW.party_b,'request:'||NEW.id,'trade.requested',NEW.id,unixepoch());
END;

CREATE TRIGGER trade_proposed AFTER UPDATE OF proposal ON trades
BEGIN
  DELETE FROM trade_lines WHERE trade_id=NEW.id;
  INSERT INTO trade_lines(trade_id,item_id,name,sender,recipient,quantity,item_version)
    SELECT NEW.id,i.id,i.name,i.owner,
      CASE WHEN i.owner=NEW.party_a THEN NEW.party_b ELSE NEW.party_a END,j.value,i.version
    FROM json_each(NEW.proposal) j JOIN items i ON i.id=j.key;
END;

CREATE TRIGGER trade_notification AFTER UPDATE OF last_actor ON trades
WHEN NEW.last_actor IS NOT NULL
BEGIN
  INSERT INTO notifications(recipient,event_id,kind,ref,created_at)
    VALUES(CASE NEW.last_actor WHEN NEW.party_a THEN NEW.party_b ELSE NEW.party_a END,
      'trade:'||NEW.id||':'||NEW.revision||':'||NEW.status||':'||coalesce(NEW.accepted_a,0)||':'||coalesce(NEW.accepted_b,0),
      CASE WHEN NEW.status='negotiating' AND NEW.revision=OLD.revision
        THEN 'trade.accepted' ELSE 'trade.'||NEW.status END,NEW.id,unixepoch());
END;
