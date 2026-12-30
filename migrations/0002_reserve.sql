-- La API identifica al actor y escribe su aceptación antes de esta transición.
-- Una sola sentencia modifica el acuerdo y todas las fichas o revierte todo.
CREATE TRIGGER reserve_trade BEFORE UPDATE OF status ON trades
WHEN NEW.status='confirmed' AND OLD.status IN ('pending','negotiating')
BEGIN
  SELECT RAISE(ABORT,'revision') WHERE NEW.accepted_a IS NOT NEW.revision
    OR NEW.accepted_b IS NOT NEW.revision OR OLD.revision<>NEW.revision;
  SELECT RAISE(ABORT,'meeting_or_membership') WHERE NOT EXISTS (
    SELECT 1 FROM meetings m JOIN groups g ON g.id=m.group_id
    JOIN memberships a ON a.group_id=g.id AND a.uid=NEW.party_a
    JOIN memberships b ON b.group_id=g.id AND b.uid=NEW.party_b
    JOIN profiles pa ON pa.uid=a.uid JOIN profiles pb ON pb.uid=b.uid
    WHERE m.id=NEW.meeting_id AND m.revision=NEW.meeting_revision
      AND m.status='confirmed' AND m.load_status='published' AND m.ends>unixepoch()
      AND g.integrated=1 AND a.status='approved' AND b.status='approved'
      AND pa.active=1 AND pb.active=1
  );
  SELECT RAISE(ABORT,'invalid_sides') WHERE
    (SELECT count(DISTINCT sender) FROM trade_lines WHERE trade_id=NEW.id)
      <> CASE NEW.kind WHEN 'gift' THEN 1 ELSE 2 END;
  SELECT RAISE(ABORT,'invalid_line') WHERE EXISTS (
    SELECT 1 FROM trade_lines l JOIN items i ON i.id=l.item_id
    JOIN meetings m ON m.id=NEW.meeting_id
    LEFT JOIN item_groups ig ON ig.item_id=i.id AND ig.group_id=m.group_id
    WHERE l.trade_id=NEW.id AND (ig.item_id IS NULL OR ig.hidden=1 OR i.status<>'active'
      OR l.sender NOT IN (NEW.party_a,NEW.party_b) OR l.recipient NOT IN (NEW.party_a,NEW.party_b)
      OR i.available<l.quantity OR l.delivered<>0 OR l.received<>0)
  );
  UPDATE items SET
    available=available-(SELECT quantity FROM trade_lines WHERE trade_id=NEW.id AND item_id=items.id),
    reserved=reserved+(SELECT quantity FROM trade_lines WHERE trade_id=NEW.id AND item_id=items.id)
    WHERE id IN (SELECT item_id FROM trade_lines WHERE trade_id=NEW.id);
END;
