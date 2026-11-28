# Runbook: backups and restore

`C` = `docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env`

## What is backed up
| Data | How | Where |
|---|---|---|
| Postgres (accounts, jobs, clips/EDLs, credits ledger, payments, invoices, audit log) | `backup` service: `pg_dump -Fc` every `BACKUP_EVERY_HOURS` (24), SHA-256 next to each dump, `BACKUP_KEEP_DAYS` (14) kept | `backups` volume, and `s3://$BACKUP_BUCKET/db/` when set |
| Media (uploads, renders, proxies) | **not** by the backup service: they live in object storage | use the storage provider's versioning/replication, or `aws s3 sync` to another account; the SeaweedFS `s3data` volume must be snapshotted at the disk level |
| Redis | not needed: queue + rate limits only; the database is the source of truth (stuck jobs are reaped) | — |
| Secrets (`prod.env`, `s3.json`) | keep in your password manager | — |

Set `BACKUP_BUCKET` to a bucket in a **different** account/provider than the media: a backup on the same disk is not a backup.

## Check that backups work (do this monthly, and after every upgrade)
```
C exec backup python -m app.cli backup          # a fresh dump now
C exec backup python -m app.cli restore-check   # restores the newest dump into a scratch DB, compares, drops it
```
`restore-check` verifies the checksum, restores (stopping on any SQL error), and reports `ok: true` only if the schema
revision matches the live database and every credit account's balance equals its latest ledger row.

## Restore after data loss
1. Stop writers: `C stop api worker-gpu worker-cpu beat web`.
2. Pick the dump: `C exec backup ls -l /backups` (or download it from `BACKUP_BUCKET`), check its `.sha256`.
3. Restore into the real database (this **replaces** it). Use the backup container's tools for both steps: the image's
   client is Postgres 17 and `pg_restore` 16 cannot read its archives; `app.cli restore` also drops the one session
   setting a 16 server doesn't know, and stops on any other error.
   ```
   C exec postgres dropdb -U clipforge clipforge
   C exec postgres createdb -U clipforge clipforge
   C cp ./clipforge-<stamp>.dump backup:/backups/      # only if it came from the bucket
   C exec backup python -m app.cli restore /backups/clipforge-<stamp>.dump --into clipforge
   ```
4. `C up -d --wait` (migrate is a no-op if the dump is current).
5. Afterwards: jobs that were running at backup time are failed by the reaper (credits returned); payments made after
   the backup: re-deliver their webhooks from the Razorpay/Stripe dashboard (idempotent, they credit once).
