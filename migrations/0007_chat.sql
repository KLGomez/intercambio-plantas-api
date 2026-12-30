ALTER TABLE messages ADD COLUMN request_key TEXT;
CREATE UNIQUE INDEX message_retry ON messages(trade_id,author,request_key);
CREATE INDEX message_frequency ON messages(author,sent_at);
CREATE INDEX chat_expiry ON trades(chat_until);
CREATE INDEX inbox ON notifications(recipient,created_at DESC,event_id DESC);

-- Both participants must remain eligible. A closed meeting still permits the
-- 48-hour follow-up period. A cancellation or expired chat always wins.
CREATE VIEW open_chats AS
SELECT t.id,t.party_a,t.party_b,min(t.chat_until,m.ends+172800) AS expires_at
FROM trades t JOIN meetings m ON m.id=t.meeting_id
JOIN groups g ON g.id=m.group_id AND g.integrated=1
JOIN memberships a ON a.group_id=g.id AND a.uid=t.party_a AND a.status='approved'
JOIN memberships b ON b.group_id=g.id AND b.uid=t.party_b AND b.status='approved'
JOIN profiles pa ON pa.uid=t.party_a AND pa.active=1
JOIN profiles pb ON pb.uid=t.party_b AND pb.active=1
WHERE t.status NOT IN ('rejected','cancelled') AND m.status!='cancelled'
  AND t.chat_until>unixepoch() AND m.ends+172800>unixepoch()
  AND NOT EXISTS(SELECT 1 FROM blocks WHERE actor=t.party_a AND target=t.party_b)
  AND NOT EXISTS(SELECT 1 FROM blocks WHERE actor=t.party_b AND target=t.party_a);

CREATE TRIGGER message_notice AFTER INSERT ON messages
BEGIN
  INSERT INTO notifications(recipient,event_id,kind,ref,created_at)
  SELECT CASE WHEN party_a=NEW.author THEN party_b ELSE party_a END,
         'message:'||NEW.id,'chat.message',NEW.trade_id,NEW.sent_at
  FROM trades WHERE id=NEW.trade_id;
END;
