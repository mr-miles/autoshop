# Connecting Claude desktop to the add-on (Windows)

Claude desktop starts a small program that turns the add-on's API into tools. We use
[`api-mcp`](https://github.com/rosaldo/api-mcp) for this: one `.exe`, nothing else to install. It
reads the add-on's OpenAPI description (`/api/v1/openapi.json`, public like `/health`; it holds no household data) and makes one
tool per endpoint, named as in `addon/autoshop/api.py` (`start_order`, `record_approval`, ...).
The PC must be on, and on the home network, while an order is being prepared.

Tested with api-mcp v1.15.0 against the API on Linux, driving a full order cycle over MCP. Not yet
tried on Windows with Claude desktop. Needs add-on 0.1.3 or later (earlier versions do not serve
the spec, or serve it only with the key).

1. **Download** `api-mcp_v1.15.0_windows_amd64.exe` and `SHA256SUMS` from
   https://github.com/rosaldo/api-mcp/releases/tag/v1.15.0 and save the `.exe` as
   `C:\Users\<you>\AppData\Local\Programs\api-mcp\api-mcp.exe` (create the folder; no admin
   needed). Claude desktop has no default tool folder: it runs exactly the path you give it in step 4.
2. **Check it** in PowerShell. The result must be exactly this line:
   ```
   (Get-FileHash "$env:LOCALAPPDATA\Programs\api-mcp\api-mcp.exe" -Algorithm SHA256).Hash.ToLower()
   3d25c24ebcc9a9cd99991692ba9332ed5012476d58ffc9c92fa55285a3e3da59
   ```
3. **Find the Green's IP address** (for example `192.168.1.50`); `homeassistant.local` often does
   not resolve on Windows. Open `http://<address>:8100/api/v1/health` in a browser. It should show
   the version.
4. **Register it.** Use your real user name in the path, with doubled backslashes (JSON does not
   expand `%LOCALAPPDATA%`). In Claude desktop: Settings, Developer, Edit Config
   (`%APPDATA%\Claude\claude_desktop_config.json`). Add:

```json
{
  "mcpServers": {
    "autoshop": {
      "command": "C:\\Users\\<you>\\AppData\\Local\\Programs\\api-mcp\\api-mcp.exe",
      "args": [
        "--spec", "http://192.168.1.50:8100/api/v1/openapi.json",
        "--base-url", "http://192.168.1.50:8100",
        "--auth", "bearer", "--bearer", "env:AUTOSHOP_KEY"
      ],
      "env": {
        "AUTOSHOP_KEY": "<the claude_key from the add-on's configuration>"
      }
    }
  }
}
```

5. **Restart Claude desktop.** The `autoshop` tools should be listed (21 of them).
6. **Load the history once.** Loading a workbook is not a tool (it is a file upload), so run this
   in PowerShell, with the path of `grocery-usuals-and-orders.xlsx`. It is safe to repeat:
   ```
   Invoke-RestMethod -Method Post -Uri http://192.168.1.50:8100/api/v1/imports/history `
     -Headers @{Authorization="Bearer <key>"} -ContentType "application/octet-stream" `
     -InFile C:\path\grocery-usuals-and-orders.xlsx
   ```

The key sits in that config file in plain text, so keep the file private and never commit it. To
change the key, change it in the add-on's configuration and in this file. `--base-url` is needed
because the API's description does not say where it lives.

## Fallback

`connector/server.py` is a Python version of the same tools (run with `uv`). It is kept until the
setup above has been proven on the PC, then it can be deleted.

## If the tools do not appear

Claude desktop writes logs to `%APPDATA%\Claude\logs` (`mcp.log` and `mcp-server-autoshop.log`).
The usual causes are a wrong path to the `.exe`, single backslashes in the JSON, or an address
that cannot be reached from the PC.
