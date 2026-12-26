# Runbook: MCP endpoint exposure

**Do not** publish `:7766` on the public Internet.

**Risk:** the MCP server (`:7766/sse`) has tools that read and change your inventory (`where_is`,
`move_item`, `check_out_item`, …). If a client needs no key, anyone who can reach the port can use
them.

| Install | Key needed by default? |
|---|---|
| Home Assistant add-on (`disable_auth: true`) | No. Only the internal network can reach the port |
| Standalone, authentication on | **Yes**: an API key with the MCP or Full scope |
| Standalone, `HBOX_DISABLE_AUTH=true` | **No** |

## 1. Check exposure
```bash
# Is 7766 published outside the trusted network?
docker port homehoard 7766 2>/dev/null           # standalone: should NOT be public
# From an untrusted host, this must fail or time out:
curl -m 3 http://<host>:7766/sse ; echo "exit=$?"
```
The add-on does not publish `7766` to the host (`7766/tcp: null` in `config.yaml`). If you map the port in
the **Network** tab without `mcp_expose_external` or `mcp_require_key`, the MCP server does not start.
The steps below are for **standalone** installs.

## 2. Require a key
- **Recommended:** keep authentication on, do not set `HBOX_MCP_KEY_REQUIRED=false`, and make one API key
  (scope MCP) for each client.
- **With `HBOX_DISABLE_AUTH=true`:** set `HBOX_MCP_KEY_REQUIRED=true` and use API keys, or set one shared
  token as shown here:

```bash
# Set a token and make the container again so that MCP needs it:
export HBOX_MCP_SERVER_TOKEN="$(openssl rand -base64 32)"
docker rm -f homehoard
docker run -d --name homehoard -p 7745:7745 -p 127.0.0.1:7766:7766 \
  -e HBOX_SECRET_KEY -e HBOX_MCP_SERVER_TOKEN \
  -v homehoard-data:/data ghcr.io/amantux/homehoard:<version>
# Check on this host: no token → 401, correct token → 200
curl -s -m 3 -o /dev/null -w '%{http_code}\n' http://127.0.0.1:7766/sse
curl -s -m 3 -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $HBOX_MCP_SERVER_TOKEN" http://127.0.0.1:7766/sse
```
Give the key or token to each client. The Home Assistant MCP Client cannot send one. For that client,
use an endpoint without a key and let only the Home Assistant network reach `:7766` (firewall).

## 3. Set the exposure in docker-compose (standalone)
`docker-compose.yml` publishes 7766 with `${HBOX_MCP_BIND:-127.0.0.1}:7766:7766`. Set it in `.env`:

```bash
# Loopback only (default): only a client on THIS host can connect.
#   (leave HBOX_MCP_BIND unset)
# Open to the LAN (each client needs an API key), then `docker compose up -d`:
echo 'HBOX_MCP_BIND=0.0.0.0'                                  >> .env
# Do not run MCP:
echo 'HBOX_MCP_ENABLED=false'                                 >> .env
```

`HBOX_MCP_SERVER_TOKEN` in `.env` has an effect only if you also uncomment its line in
`docker-compose.yml`. To check the result, run `docker compose config | grep -A3 'target: 7766'`. It
shows the `host_ip`.
