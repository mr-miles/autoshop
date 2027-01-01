# Connector on the home PC (Windows)

The connector lets the Claude desktop app reach the add-on. It holds no logic. The PC must be on,
and on the home network, while an order is being prepared. Not yet tried on Windows.

1. **Install uv** (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. **Get the code**: `git clone https://github.com/mr-miles/autoshop C:\autoshop` (or download the
   zip from GitHub and unpack it there), then `cd C:\autoshop` and `uv sync --extra connector`.
3. **Find the Green's address**. Use its IP address (for example `192.168.1.50`); the name
   `homeassistant.local` often does not resolve on Windows. Check
   `http://<address>:8100/api/v1/health` in a browser. It should show `{"status":"ok",...}`.
4. **Register the connector**. In Claude desktop: Settings, Developer, Edit Config. This opens
   `%APPDATA%\Claude\claude_desktop_config.json`. Add:

```json
{
  "mcpServers": {
    "autoshop": {
      "command": "C:\\Users\\<you>\\.local\\bin\\uv.exe",
      "args": ["run", "--directory", "C:\\autoshop", "python", "connector/server.py"],
      "env": {
        "AUTOSHOP_URL": "http://192.168.1.50:8100",
        "AUTOSHOP_KEY": "<the claude_key set in the add-on's configuration>"
      }
    }
  }
}
```

5. **Restart Claude desktop**. The `autoshop` tools should be listed.
6. **Load the history once**: ask Claude to run `import_history` with the path of
   `grocery-usuals-and-orders.xlsx` on this PC. It is safe to repeat.

The key sits in that file in plain text, so keep the file private and never commit it. To change
the key, change it in the add-on's configuration and in this file.
