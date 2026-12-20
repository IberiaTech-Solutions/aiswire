# Deploying

The server runs as one small always-on machine on [Fly.io](https://fly.io) (`fly.toml`: region `iad`,
`shared-cpu-1x`, 256 MB). Every value below in angle brackets is a placeholder: real values go only into Fly secrets
or your shell, never into a file in this repository.

## Before deploying

```sh
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -t . -v
```

That one command runs everything: the decoder, the protocol, the rules, the keys, the server, the end-to-end run
with an AISStream client, the docs check and the secret scan (gitleaks if it is installed, a built-in scan
otherwise). It must pass before any deploy.

## Configuration

| Variable | Where | What |
|---|---|---|
| `STREAM_FEED_SECRET` | Fly secret | The shared secret the intake sends in `X-Stream-Feed-Secret`. Generate it: `openssl rand -hex 32`. |
| `STREAM_DB_URL` | Fly secret | The base URL of the PostgREST API that serves the two key functions (https only). |
| `STREAM_DB_KEY` | Fly secret | A low-privilege key for that API that can call the two functions and nothing more ([KEYS.md](KEYS.md)). Never an admin or service key. |
| `PORT`, `INTERNAL_PORT`, `INTERNAL_HOST` | `fly.toml` | 8080 public, 8081 private feed bound on `::`. |
| `TRUST_FLY_CLIENT_IP` | optional | `1` to read the client address from `Fly-Client-IP`. On by default on a Fly machine (`FLY_APP_NAME` set); off elsewhere, where a client could set the header itself. |

The server refuses to start if any of the three secrets is missing. There are no defaults.

## First deploy

The app must be in the same Fly organization as the intake that feeds it: `.internal` names only reach apps in one
organization.

```sh
fly apps create <app-name> --org <org>
fly secrets set --app <app-name> --stage \
  STREAM_FEED_SECRET=<feed secret> STREAM_DB_URL=<https URL> STREAM_DB_KEY=<low-privilege key>
fly deploy --ha=false
fly ips list --app <app-name>                  # a shared IPv4 and an IPv6 for the public websocket
curl -s https://<app-name>.fly.dev/status
```

If `fly.toml`'s `app` is not your app's name, pass `--app <app-name>` to `fly deploy`.

## Feeding it

The intake posts each station's raw sentences to the private port, never the public one:

```
POST http://<app-name>.internal:8081/internal/feed
X-Stream-Feed-Secret: <feed secret>
Content-Type: application/json

{"messages": [{"station": "<public station name>", "nmea": "<one raw !AIVDM sentence>", "rx": <epoch seconds>}]}
```

Up to 5,000 sentences a post. The answer is `202` with `{"ok": true, "queued": n, "dropped": n, "bad": n}`; `401`
without the right secret. A station's multi-sentence messages must arrive in order, each sentence as its own item;
the server keeps one decoder per station name.

## Checking it as a client

```sh
python -c 'import asyncio, json, websockets
async def main():
    async with websockets.connect("wss://<app-name>.fly.dev/v0/stream") as ws:
        await ws.send(json.dumps({"APIKey": input("key: "), "BoundingBoxes": [[[32.5, -80.2], [33.0, -79.5]]]}))
        for _ in range(3): print(await ws.recv())
asyncio.run(main())'
```

The key is typed in, never saved.

## Stopping

`fly scale count 0 --app <app-name>` stops the stream. The intake's forward is the intake's own switch.
