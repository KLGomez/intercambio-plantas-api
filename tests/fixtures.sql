INSERT INTO profiles(uid,alias) VALUES ('a','Ana'),('b','Bea'),('c','Ceci');
    INSERT INTO groups(id,name,zone,integrated) VALUES ('g','Uno','Sur',1),('h','Dos','Sur',1);
    INSERT INTO memberships(group_id,uid,status,requested_at)
      VALUES ('g','a','approved',1),('g','b','approved',1),('h','a','approved',1),('h','c','approved',1);
    INSERT INTO meetings(id,group_id,place,starts,ends,status,load_status)
      SELECT id,id,'Plaza',unixepoch()+100,unixepoch()+200,'confirmed','published' FROM groups;
    INSERT INTO items(id,owner,name,category,unit) VALUES ('p','a','Potus','cutting','gajo'),('m','b','Maceta','pot','unidad');
    INSERT INTO item_groups(group_id,item_id,added_at,featured_at) VALUES ('g','p',1,1),('h','p',1,1),('g','m',1,1);
    INSERT INTO trades(id,meeting_id,meeting_revision,party_a,party_b,kind,accepted_a,accepted_b,chat_until)
      VALUES ('x','g',1,'a','b','swap',1,1,unixepoch()+173000),('y','h',1,'a','c','gift',1,1,unixepoch()+173000);
    INSERT INTO trade_lines(trade_id,item_id,name,sender,recipient,quantity)
      VALUES ('x','p','Potus','a','b',1),('x','m','Maceta','b','a',1),('y','p','Potus','a','c',1);
