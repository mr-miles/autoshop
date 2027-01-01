# Autoshop

Set **claude_key** (at least 32 characters) in the Configuration tab, then start the add-on.

Optionally set **integration_key** (32+ characters, different from claude_key). It lets a person record shopping done without an order session (`POST /api/v1/purchases`), which Claude's key cannot do, and it opens nothing else. Leave it empty and nobody can use that request.
Claude's connector on the home PC uses the same key and the address `http://<this device>:8100`.

- Port 8100 is for the home network only. Never forward it on the router. It is not encrypted.
- Data is stored in the add-on's own folder and included in Home Assistant backups. The add-on is
  stopped briefly during a backup.
- Before an upgrade changes the database, a copy is kept as `autoshop.db.before-v<N>`.
