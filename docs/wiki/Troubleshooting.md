# Troubleshooting

Find the text that describes your problem. Start with two quick checks:

- **The log.** Add-on: the **Log** tab. Docker: `docker compose logs --tail 100 homehoard`.
- **The health page.** Open `http://<your server>:7745/api/v1/ready` (Docker). It must show `"ready": true`.

## Start and sign-in

### HomeHoard does not start

Read the last lines of the log.

| The log says | Do this |
|---|---|
| `HBOX_SECRET_KEY is …` | Use at least 32 characters, or remove the setting. HomeHoard then makes a key itself. |
| `is not writable by the 'app' user` | Give user id 1000 write access to the data folder, or use a Docker volume. |
| `address already in use` | Another program uses the port. Change `"7745:7745"` to, for example, `"7750:7745"`. |
| `Can't locate revision identified by` | The image is older than your data. Use the newer version again. |
| `database disk image is malformed` | [Restore a backup](Backup-and-Restore.md). Do not delete the old files. |

More: [The container does not start](../runbooks/container-wont-start.md).

### I cannot find the setup code

It exists only until the first account exists.

```bash
docker compose logs homehoard | grep "setup code"
docker compose exec homehoard cat /data/.setup_code
```

If there is no file, an account already exists or registration is off. Sign in, or ask an owner for an invitation.

### I forgot my password

See [Forgotten passwords](People-and-Sign-In.md#forgotten-passwords).

### "Too many failed attempts"

Wait for some minutes. If everyone is blocked at the same time and you use a reverse proxy, set
`HBOX_PROXY_HOPS`. See [Settings and security](Settings-and-Security.md).

### Everyone must sign in again after each restart

The data folder is not kept. Check that `/data` is a volume, as in [Installation](Installation.md#docker).
**Your items are at risk too:** they are in the same folder.

### The app is empty, but I had items

- **After you changed the database settings:** HomeHoard started with a new, empty database. Your old data is
  still in the old one. Remove the new setting, or
  [move your data](Installation.md#use-postgresql).
- **After you registered a second time without an invitation code:** this is possible only with
  `HBOX_ALLOW_REGISTRATION=true`. You made a new household. Sign in with the
  first account and [invite](People-and-Sign-In.md#add-a-person) the second person.

## Home Assistant

### Home Assistant does not discover HomeHoard

1. Check that the add-on runs and that you installed the integration. With HACS, also restart Home Assistant.
2. Restart the add-on. It announces itself each time it starts.
3. If that does not help, go to **Settings → Devices & Services → Add Integration → HomeHoard**. Enter the
   hostname from the add-on's info page and the port `7745`.

### The sensors are unavailable

Check that HomeHoard runs. If the log of Home Assistant mentions `401` or "valid API key", make a new key and
add the integration again. The add-on does not need a key: restart it.

### Assist does not know my items

1. Open **Home Assistant** in HomeHoard. An owner sees there if the MCP server runs, and how to correct it.
2. Check that the assistant uses an **LLM** as its conversation agent. The built-in agent cannot use MCP.
3. Check that the agent may use the HomeHoard tools. See [Voice and Assist](Voice-and-Assist.md).
4. If the log shows `MCP server gave up after 5 restarts`, read the lines above it, then restart the add-on.

### Home Assistant does not offer the Model Context Protocol entry

It needs Home Assistant 2026.11 or newer. In the add-on options, `enable_mcp` must be on, and `mcp_require_key` and
`mcp_expose_external` must be off. You can always
[add it by hand](Voice-and-Assist.md#with-an-llm-the-mcp-server).

### Assist cannot find an item that exists

Is it [hidden](The-Vault.md)? While the vault is locked, Assist does not know it. If not, ask with the name as you
saved it. Strong abbreviations do not work.

## Scanning and printing

### The camera does not start

- Browsers allow the camera only with **HTTPS**. Use an `https://` address, or enter the code by hand.
- Give the browser permission to use the camera. In the Home Assistant app, give the permission to that app in
  the settings of your phone.

### Printed labels do not fit the sheet

Print at 100% scale and not "Fit to page". Check that you selected the
[correct label size](QR-Codes-and-Scanning.md#print-labels).

### A printed code opens the wrong address

The code contains the address from when you printed it. Scan it with the scanner inside HomeHoard, or print it
again.

## Items and the vault

### An item disappeared

Look in this order: **Trash**; the filters on the Items page (select **Clear filters**); **Include archived**; and the
[vault](The-Vault.md), if you use it.

### I forgot the vault passphrase

Nobody can recover it. A reset **deletes the hidden items**. Read [this first](The-Vault.md#forgot-the-passphrase--the-reset).

### I cannot save: "A Home Assistant backup is in progress"

Wait until the backup is complete. If a backup was interrupted, restart the add-on.

## AI

| Problem | Do this |
|---|---|
| "No AI provider is set" | Set one in **Tools → AI provider**. |
| HomeHoard cannot reach Ollama or LM Studio | Use the IP address of that computer, not `localhost`, and let the server accept connections from the network. |
| The service has no such model | Select **List models** and choose one. |
| A key worked before and now does not | A saved key goes only to the address that you entered it for. Enter it again for the new address. |
| The Review page is empty | Run **Tools → AI organize** first. |

More: [all AI errors](../ai-troubleshooting.md).

## Nothing here helped

[Ask a question or report a bug](../../.github/SUPPORT.md).
