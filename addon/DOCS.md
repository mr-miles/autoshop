# Autoshop

Set **claude_key** (at least 32 characters) in the Configuration tab, then start the add-on.
Claude's connector on the home PC uses the same key and the address `http://<this device>:8100`.

- Port 8100 is for the home network only. Never forward it on the router. It is not encrypted.
- Data is stored in the add-on's own folder and included in Home Assistant backups. The add-on is
  stopped briefly during a backup.
- Before an upgrade changes the database, a copy is kept as `autoshop.db.before-v<N>`.
