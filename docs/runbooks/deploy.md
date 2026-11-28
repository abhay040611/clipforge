# Runbook: deploy, upgrade, roll back

All commands from the repository root on the server. `C` below means:
`docker compose -f infra/compose.prod.yml --env-file infra/prod/prod.env`

## First deploy (clean machine)
1. Install Docker Engine + the NVIDIA Container Toolkit (GPU servers). Check: `docker run --rm --gpus all <any cuda image> nvidia-smi`.
2. DNS: `APP_HOST` and `STORAGE_HOST` point at the server; ports 80 and 443 reachable (Let's Encrypt).
3. `cp infra/prod/prod.env.example infra/prod/prod.env` and `cp infra/prod/s3.json.example infra/prod/s3.json`;
   replace every `CHANGE_ME` (same storage keys in both files). Never commit them (git-ignored).
4. Build and tag the images with a version (git describe): see `DEPLOYMENT.md` → Images.
5. `C up -d --wait` — `migrate` runs the schema migrations, seeds the plans and creates the bucket, then the rest
   starts. `C ps` must show every service healthy and `migrate` exited 0.
6. Create the first admin: sign up in the browser, verify the email, then `C exec api python -m app.cli make-admin you@example.com`.
7. Check: Admin → Overview shows every health check green and both workers (`gpu@…`, `cpu@…`).

## Upgrade
1. Read the release's migration notes (`backend/migrations/versions/`). Migrations are forward-only in production.
2. **Back up first:** `C exec backup python -m app.cli backup` (note the file name).
3. Build/tag the new images, set `BACKEND_IMAGE`/`BACKEND_GPU_IMAGE`/`WEB_IMAGE` to the new tag in `prod.env`.
4. `C up -d --wait`. `migrate` applies new migrations before the API starts; running jobs on old workers finish or
   are redelivered (`acks_late`) to new workers.
5. Smoke: `/api/v1/health` shows the new `schema_revision`; open a clip in the editor; Grafana error rate flat.

## Roll back
- **No migration in the release:** set the previous image tags in `prod.env`, `C up -d --wait`.
- **With a migration:** the old code may not understand the new schema. Either fix forward, or restore the backup
  taken in step 2 of the upgrade (`backup-restore.md`), then start the previous images. Jobs and payments after the
  backup are lost from the database (payments stay in the provider's dashboard: re-deliver their webhooks).

## Maintenance mode
Admin → Overview → "Allow new uploads" off (and sign-ups if needed). Running jobs continue; users see a clear message.
