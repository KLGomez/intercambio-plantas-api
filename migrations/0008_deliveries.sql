-- Only delivery commands populate these columns. Other operation types remain independent.
ALTER TABLE operations ADD COLUMN item_id TEXT;
ALTER TABLE operations ADD COLUMN previous_total INTEGER;
ALTER TABLE operations ADD COLUMN new_total INTEGER;

CREATE VIEW delivery_lines AS
SELECT t.id AS trade_id, t.revision, t.meeting_revision, t.status,
       m.id AS meeting_id,m.place,m.starts,m.ends,g.timezone,
       l.item_id,l.name,l.sender,l.recipient,l.quantity,l.delivered,l.received,
       i.unit,i.reserved,ps.alias AS sender_alias,pr.alias AS recipient_alias
FROM trades t JOIN trade_lines l ON l.trade_id=t.id
JOIN items i ON i.id=l.item_id AND i.owner=l.sender
JOIN meetings m ON m.id=t.meeting_id AND t.meeting_revision=m.revision
JOIN groups g ON g.id=m.group_id AND g.integrated=1
JOIN memberships s ON s.group_id=g.id AND s.uid=l.sender AND s.status='approved'
JOIN memberships r ON r.group_id=g.id AND r.uid=l.recipient AND r.status='approved'
JOIN profiles ps ON ps.uid=s.uid AND ps.active=1
JOIN profiles pr ON pr.uid=r.uid AND pr.active=1
WHERE t.status IN ('confirmed','partial','completed')
  AND m.status IN ('confirmed','closed') AND m.load_status='published'
  AND l.sender IN (t.party_a,t.party_b) AND l.recipient IN (t.party_a,t.party_b);

-- The unique (actor,id) insert and every inventory change commit together.
CREATE TRIGGER record_delivery AFTER INSERT ON operations
WHEN NEW.item_id IS NOT NULL
BEGIN
  UPDATE items SET reserved=reserved-(NEW.new_total-NEW.previous_total),
                   delivered=delivered+(NEW.new_total-NEW.previous_total)
    WHERE id=NEW.item_id AND owner=NEW.actor;

  UPDATE trade_lines SET
    delivered=CASE WHEN sender=NEW.actor THEN NEW.new_total ELSE delivered END,
    received=CASE WHEN recipient=NEW.actor THEN NEW.new_total ELSE received END
    WHERE trade_id=NEW.trade_id AND item_id=NEW.item_id;

  UPDATE trades SET status=CASE WHEN EXISTS(
      SELECT 1 FROM trade_lines WHERE trade_id=NEW.trade_id AND delivered<quantity
    ) THEN 'partial' ELSE 'completed' END
    WHERE id=NEW.trade_id AND EXISTS(
      SELECT 1 FROM trade_lines WHERE trade_id=NEW.trade_id
      AND item_id=NEW.item_id AND sender=NEW.actor
    );

  UPDATE operations SET result=(
    SELECT json_object('trade_id',l.trade_id,'item_id',l.item_id,'status',t.status,
      'delivered',l.delivered,'received',l.received,'mismatch',l.delivered<>l.received)
    FROM trade_lines l JOIN trades t ON t.id=l.trade_id
    WHERE l.trade_id=NEW.trade_id AND l.item_id=NEW.item_id
  ) WHERE actor=NEW.actor AND id=NEW.id;
END;
