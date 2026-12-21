# Deploying

AISWire runs on its own: its own Supabase project (the database), its own Fly app (the server), and stations that
post to it directly. It reads no other project's code, database or network.

The server runs as one small always-on machine on [Fly.io](https://fly.io) (`fly.toml`: app `aiswire`, region `iad`,
`shared-cpu-1x`, 256 MB). Every value below in angle brackets is a placeholder: real values go only into Fly secrets,
your password manager or your own terminal, never into a file in this repository.

## Before deploying

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -t . -v
```

That one command runs everything: the decoder, the protocol, the rules, the keys, the intake, the admin page, the
database interface, the migration's grants, the server, the end-to-end run with an AISStream-style client and a
station posting as AIS-catcher does, the docs check and the secret scan (gitleaks if it is installed, a built-in scan
otherwise). It must pass before any deploy.

The database tests run against a real throwaway Postgres when one is reachable (Docker running with the image
`postgres:17-alpine` already pulled, or `AISWIRE_TEST_DATABASE_URL` pointing at a scratch Postgres on 127.0.0.1), and
against an in-process stand-in otherwise. The run says which.

## 1. The database: a Supabase project of its own

1. In the Supabase dashboard, create a **new project** for AISWire alone. Pick a region near Fly's `iad` (US East).
   Supabase asks for a database password: generate a long one and keep it in your password manager. It belongs to the
   project's owner role (`postgres`), is used here for setup only, and the server never holds it.
2. Apply the schema from this repository (the Supabase CLI, logged in once with `supabase login`):

   ```sh
   supabase init                                  # once; writes supabase/config.toml (git-ignored)
   supabase link --project-ref <project-ref>      # the link is kept in supabase/.temp (git-ignored)
   supabase db push                               # applies supabase/migrations
   ```

   The migrations create the seven tables (stations, station_minutes, stream_keys, key_usage, waitlist, station_hours, station_days), row level
   security on each, and the server's role `aiswire_server`, created without the right to log in.
3. Give `aiswire_server` its password and the right to log in, **by hand**, so the password is never in a file, a
   migration or the SQL editor's history. Generate a password of letters and digits (no URL escaping needed), for
   example `openssl rand -hex 32`, then connect as `postgres` with the connection string from the project's
   **Connect** page and type it at the prompt:

   ```sh
   psql "<connection string for postgres>"
   ```

   ```
   \password aiswire_server
   alter role aiswire_server login;
   \q
   ```

   `\password` sends the password already hashed; it never appears in a log. `aiswire_server` can read and write only
   what the server needs on the seven tables, and delete nothing ([KEYS.md](KEYS.md)).
4. The server's connection string, `STREAM_DATABASE_URL`, is one of these (hosts from the project's Connect page):

   ```
   postgresql://aiswire_server:<password>@<direct host>:5432/postgres?sslmode=require
   postgresql://aiswire_server.<project-ref>:<password>@<session pooler host>:5432/postgres?sslmode=require
   ```

   The direct connection is IPv6, which Fly machines have; the session pooler also takes IPv4. TLS is required
   (`sslmode=require`, or `verify-full`); the server refuses a URL that would turn it off.
5. The waitlist form writes with the project's **publishable key**, which may insert a row into `waitlist` (email,
   port, plan, can_host) and do nothing else: no reads, no other table. An address already on the list is refused by
   the unique email (HTTP 409 from the API), which the form shows as the same quiet success. The form's own host holds
   that key and the project URL; nothing here does.

## 2. The admin password

```sh
.venv/bin/python -m aiswire hash-password     # type the password twice, never echoed; prints scrypt:...
openssl rand -base64 48                       # the session secret
```

The printed `scrypt:<N>:<r>:<p>:<salt>:<hash>` is `ADMIN_PASSWORD_HASH`; the random line is `ADMIN_SESSION_SECRET`.
Keep the password in your password manager. Neither value goes in a file.

## 3. Fly

```sh
fly apps create aiswire --org <org>
fly secrets import --app aiswire --stage
```

`fly secrets import` reads `NAME=value` lines from standard input, so nothing lands in your shell history: paste the
three lines, then Ctrl-D.

```
STREAM_DATABASE_URL=<the connection string>
ADMIN_PASSWORD_HASH=<the scrypt:... line>
ADMIN_SESSION_SECRET=<the random line>
```

```sh
fly deploy --ha=false
fly ips list --app aiswire                     # a shared IPv4 and an IPv6
curl -s https://stream.aiswire.com/status
```

If `fly.toml`'s `app` is not your app's name, pass `--app <app-name>` to `fly deploy`.

## Configuration

| Variable | Where | What |
|---|---|---|
| `STREAM_DATABASE_URL` | Fly secret | The Postgres connection string for `aiswire_server` (step 1). Required; there is no default. |
| `ADMIN_PASSWORD_HASH` | Fly secret | The admin password's scrypt hash (step 2). Unset: no `/admin` at all (404). |
| `ADMIN_SESSION_SECRET` | Fly secret | Signs the admin session cookie and its form tokens; at least 32 characters. Set with `ADMIN_PASSWORD_HASH`, or neither. |
| `PORT` | `fly.toml` | 8080, the one listener behind Fly's proxy. |
| `TRUST_FLY_CLIENT_IP` | optional | `1` to read the client address from `Fly-Client-IP`. On by default on a Fly machine (`FLY_APP_NAME` set); off elsewhere, where a client could set the header itself. |

The server refuses to start without `STREAM_DATABASE_URL`, with only one of the two admin variables, or with either
malformed.

## 4. A station

1. Open `https://stream.aiswire.com/admin`, log in, go to **Stations**, and add the station: its public name (what
   subscribers see in `MetaData.Station`) and its area.
2. The next page shows the station's line once, with its token in it:

   ```
   -H https://<token>@stream.aiswire.com/v1/station gzip on interval 15 response off
   ```

   Put it in the station's AIS-catcher configuration beside any outputs it already has, and restart AIS-catcher
   ([STATIONS.md](STATIONS.md)).
3. Its minutes show on the Stations page within a minute or two. Turn its **stream on** when the host has agreed to
   the stream use; until then what it hears is counted and never streamed.

Keys are issued on the same page's **Keys** tab ([KEYS.md](KEYS.md)).

## Checking it as a client

```sh
python -c 'import asyncio, json, websockets
async def main():
    async with websockets.connect("wss://stream.aiswire.com/v0/stream") as ws:
        await ws.send(json.dumps({"APIKey": input("key: "), "BoundingBoxes": [[[32.5, -80.2], [33.0, -79.5]]]}))
        for _ in range(3): print(await ws.recv())
asyncio.run(main())'
```

The key is typed in, never saved.

## Stopping

`fly scale count 0 --app aiswire` stops the stream. A station's stream switch on `/admin` takes one station out; a
key revoked on `/admin` closes its connections at once.

## Backups

A nightly encrypted dump of the seven tables, on the operator's Mac: [BACKUPS.md](BACKUPS.md).
