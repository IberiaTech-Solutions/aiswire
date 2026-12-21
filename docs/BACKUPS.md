# Backups

AISWire's database lives in its own Supabase project. Once a night, a Mac belonging to the operator takes a
data-only dump of its seven tables, encrypts it, and keeps it outside Supabase.

| | |
|---|---|
| What | `public.stations`, `public.stream_keys`, `public.key_usage`, `public.station_minutes`, `public.waitlist`: rows only (the schema is this repository's migrations) |
| How | `supabase db dump --linked`'s short-lived login role and `pg_dump`: no stored database credential |
| Encryption | gpg, symmetric AES-256; the passphrase from the macOS Keychain item `aiswire-backup` |
| Where | `AISWIRE_BACKUP_DIR`, by default iCloud Drive, folder **AISWire backups** |
| Kept | the newest 30 nightly dumps, plus the first dump of each month for 12 months |
| Each dump | `aiswire-<UTC stamp>.sql.gz.gpg` and its manifest: the row count of each table and the file's SHA-256 |
| When | every night at 23:45 local (launchd, `com.aiswire.backup`); a night missed while the Mac slept runs at wake |
| A failure | a macOS notification, and the log at `~/Library/Logs/aiswire/backup.log` |

## The one step that is the operator's

1. **The passphrase.** Create the Keychain item yourself, typing a passphrase of at least 20 characters at the
   prompt (it is never echoed or written anywhere else):

   ```sh
   security add-generic-password -s aiswire-backup -a "$USER" -w
   ```

   Keep a copy **off the Mac** (your password manager, or on paper somewhere safe). Without it no backup can ever be
   read.
2. **The job.** With the Supabase CLI logged in and this repository linked to the AISWire project
   ([DEPLOY.md](DEPLOY.md), step 1), and `pg_dump` installed (`brew install libpq`):

   ```sh
   scripts/backup_nightly.sh install
   scripts/backup_nightly.sh run       # once now, to see it work
   scripts/backup_nightly.sh status    # the job, the passphrase item, the last success, the log
   ```

Until the Keychain item exists, every run stops at that step and says so.

## The commands

```sh
scripts/backup_db.sh dump                     # what the nightly job runs: dump, encrypt, manifest, prune
scripts/backup_db.sh list                     # the tables and their row counts in the project
scripts/backup_db.sh prune                    # the retention alone
scripts/backup_db.sh restore-test <file>      # restore a dump into a scratch local Supabase stack (Docker) built
                                              # from the migrations, compare every table's rows with the manifest
scripts/backup_nightly.sh uninstall           # remove the nightly job
```

To read a dump by hand: `gpg --decrypt <file>.sql.gz.gpg | gunzip`.

`AISWIRE_BACKUP_PASSPHRASE_CMD` overrides where the passphrase comes from (a command that prints it);
`AISWIRE_BACKUP_KEEP_NIGHTLY` and `AISWIRE_BACKUP_KEEP_MONTHLY` the retention.
