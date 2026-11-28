# Security

_Status (Phase 12): authentication, sessions, authorization, uploads and the audit log are built and covered by
automated tests (`backend/tests/`). Phase 10 added an automated code security review of the whole branch (one High
finding, fixed), a dependency audit and a security test suite (`backend/tests/test_security.py`). **No independent security review or penetration test has been done, and no
certification is claimed.**_

## Implemented controls (Phase 3) and the tests that prove them
| Control | Implementation | Test(s) |
|---|---|---|
| Password hashing | argon2id (`argon2-cffi`), rehash on login when parameters change; dummy hash verified for unknown emails (timing) | `test_password_stored_as_argon2id_never_plaintext` |
| Password policy | 10–128 chars, common-password + low-variety + contains-email-name checks | `test_weak_passwords_rejected` |
| Sessions | 256-bit random token in `cf_session` cookie (httpOnly, SameSite=Lax, Secure when `COOKIE_SECURE=true`); only SHA-256 stored; 14-day expiry; revocable | `test_signup_verify_login_me_logout`, `test_forged_and_expired_session_cookies_rejected` |
| CSRF | Double-submit token (`cf_csrf` cookie must equal `X-CSRF-Token` header) on every authenticated mutating request, plus SameSite=Lax | `test_csrf_required_on_mutations` |
| Brute force | Redis rate limits per IP and per email (login 30/5 min/IP, 10/15 min/email; signup, reset, resend, token use limited); lockout 15 min after 5 failures; **fails closed** (503) if Redis is down | `test_lockout_after_repeated_failures`, `test_login_rate_limited_per_email` |
| Account enumeration | Signup, login, resend and forgot-password give identical responses for existing and unknown emails | `test_signup_does_not_reveal_existing_accounts`, `test_wrong_password_and_unknown_email_look_the_same`, reset test |
| Email verification / reset tokens | Random, SHA-256 at rest, single use, one live token per purpose, 48 h / 30 min expiry; reset revokes all sessions | `test_verification_token_single_use_and_expiry`, `test_password_reset_flow_revokes_sessions` |
| Password change | Requires current password; signs out all other sessions | `test_change_password_signs_out_other_sessions` |
| Google sign-in | OIDC code flow + PKCE (S256) + state + nonce; checks iss, aud, exp, nonce, email_verified; disabled unless configured | `test_google_*` (token exchange mocked) |
| RBAC | `user` / `support` / `admin`; admin routes server-checked; admins can't change their own role/status; suspension kills sessions | `test_admin_rbac` |
| Object-level authorization | Every project/asset query filtered by owner; other users' ids return **404** (no existence leak) | `test_user_isolation` |
| Upload validation | Extension allow-list; declared vs stored size; **magic-byte sniff then forced demuxer** (mov/matroska/avi) so playlists can't trigger SSRF; ffprobe must find a video stream; duration cap; rejected files deleted | `test_upload_validates_real_video`, `test_fake_video_rejected_and_deleted`, `test_playlist_disguised_as_video_rejected`, `test_disallowed_extensions`, `test_size_mismatch_rejected` |
| Path traversal | Storage keys are server-generated `users/<uid>/<kind>/<uuid>.<ext>`; user file name is display-only and stripped of path parts | `test_path_traversal_filename_never_reaches_storage` |
| Private media | Only via presigned S3 URLs, 15-minute expiry | `test_upload_validates_real_video` |
| Account deletion | Re-authentication + typed confirmation; media deleted; hard delete, or anonymisation when payments/credit history must be kept | `test_delete_account_hard`, `test_delete_account_with_credit_history_is_anonymised` |
| Audit log | Append-only (DB trigger); auth, upload, admin, deletion events with actor + IP | `test_ledger_and_audit_are_append_only`, `test_admin_rbac` |
| Error handling | Unhandled errors return a generic 500; health check never shows connection details | `test_health_degraded_hides_details` |
| Headers | nosniff, X-Frame-Options DENY, Referrer-Policy, no-store; HSTS when secure cookies are on; API docs disabled when `ENV=production` | `test_security_headers` |
| Job isolation | Jobs, outputs and transcripts owner-scoped; per-job scratch dirs (UUID) deleted after each job; storage keys under `users/<uid>/` | `test_same_file_two_users_isolated_transcripts` |
| Credit limits can't be bypassed | Hold at submit under a row lock; DB CHECK balance ≥ held; idempotent per hold | `test_concurrent_submissions_cannot_overspend`, `test_insufficient_credits_rejected` |
| Worker failure safety | Any crash marks the job failed and releases credits; internals hidden in production | `test_worker_crash_fails_job_and_releases_credits` |
| AI output trust | Transcript text is untrusted input to the model; nothing the model returns is trusted: sentence ids re-checked, boundaries re-refined, every quote verified against the transcript, numbers checked | `test_llm_moments_verified_refined_and_labelled`, `test_hook_verification` |
| Licensed media only | B-roll/music only from the user's own uploads with a recorded rights confirmation; edits can't reference another user's assets or swap the clip's source | `test_music_upload_needs_rights_and_real_audio`, `test_auto_edit_versions_and_export` |
| Payments | Only verified provider webhooks grant credits (no browser "success" path); raw-body HMAC (Razorpay) / timestamped signature (Stripe, 5-min window); unique event id + processing in one transaction; Razorpay payment re-fetched and amount-checked; ledger key per payment; no card data (provider-hosted checkout); refunds admin-only and confirmed by webhook | `test_billing.py` (12) |
| Every route needs sign-in | Sweep of **every** `/api/v1` route as an anonymous caller → 401, except a fixed public allow-list (health, auth, plans, webhooks) that the test keeps in sync with the app | `test_every_private_route_refuses_anonymous_callers`, `test_public_allowlist_is_current` |
| Every admin route needs a role | Sweep of every `/api/v1/admin/*` route as a normal user → 403; `support` can read admin pages but not change anything | `test_every_admin_route_refuses_normal_users`, `test_support_can_read_but_not_write_admin` |
| Google account pre-hijacking | Linking Google to an existing **unverified** account wipes the password someone else may have set and signs out all its sessions | `test_google_cannot_inherit_an_attackers_unverified_account` |
| Request size | 4 MB cap on API request bodies (declared or streamed/chunked) → 413; uploads go straight to storage | `test_oversized_bodies_are_refused` |
| EDL size | Caps on segments (2,000), words (20,000), framing keys (20,000), effects (500), titles (50), b-roll (100) | `test_edl_size_limits` |
| Active sessions | Users see their signed-in devices (browser, IP, time) and can sign any of them out; other users' session ids → 404; audited | `test_sessions_list_and_revoke`, browser `security.spec.ts` |
| Account deletion order | Database first, media after; if storage fails the account is still gone and the leftover prefix is logged for an admin | `test_account_deletion_survives_storage_failure` |
| Stuck jobs | Reaper fails jobs queued > 60 min or running with no progress for 30 min and returns their credits (admin button + celery beat every 15 min); idempotent | `test_reaper_fails_stuck_jobs_and_returns_credits` |
| Feature switches | Admin-only, audited: pause sign-ups, pause uploads, turn off AI moment detection | `test_feature_flags_enforced_and_audited` |
| Download names | Titles from users/transcripts are stripped of path parts, quotes and control characters before becoming file names | `test_safe_download_name` |
| Web headers | CSP (`default-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`, only Razorpay/storage origins allowed), Permissions-Policy, nosniff, DENY framing | browser `security.spec.ts` |
| Dependencies | `pip-audit` (backend lock file) and `npm audit` (web): no known vulnerabilities on 2026-11-28 | run before each release |
| Worker source cache (Phase 11, off by default) | Keyed by the server-generated storage key (can't serve the wrong video); atomic rename (no half files); size cap + removal after 6 h unused, so a deleted account's media doesn't stay on workers | `test_source_cache_hit_miss_eviction_and_ttl` |
| Editor proxy | Stored under the owner's `users/<id>/` prefix (removed with the account); removed with its project; served only to the owner (others 404), short-lived presigned URL | `test_jobs_reuse_cached_source_and_editor_gets_the_proxy` |
| Deleting projects/accounts with exports | Exports are removed first (a project delete used to hit the same export twice and fail with a 500, which blocked account deletion for anyone with an export) | `test_account_with_clips_and_exports_can_be_deleted` |
| Email transport (Phase 12) | SMTP STARTTLS now **verifies the server certificate** (Python's `starttls()` without a context did not: a network attacker could have read verification/reset links); `SMTP_CA_FILE` for a private CA | `test_smtp_sends_over_verified_starttls`, `test_smtp_refuses_a_certificate_it_cannot_verify` |
| Production deployment (Phase 12) | Only the TLS proxy publishes ports; Postgres/Redis/storage on an internal network without internet; containers run as non-root; HSTS; HTTP→HTTPS redirect; API docs off; `/metrics` not routed by the proxy (optional bearer token); Prometheus/Grafana on 127.0.0.1 only; Grafana sign-up, telemetry and plugin downloads off; secrets only in git-ignored `prod.env`/`s3.json` | staging smoke test (32 checks), `docs/staging-smoke-phase12.json` |
| Presigned URLs (Phase 12) | Browser URLs are signed for the public storage address; the API's own server-side probe uses the internal one, so internal hostnames never reach browsers | staging smoke test |
| Monitoring data | Metric labels are route templates, never ids/emails; error reports collect no user info, cookies, bodies, query strings, frame variables or auth headers (and a scrubber removes them again) | `test_metrics_labels_are_route_templates_…`, `test_unhandled_errors_reach_a_sentry_protocol_server_without_personal_data` |
| Backups | Daily `pg_dump` with SHA-256, optional off-machine bucket, restore verified (`restore-check`: checksum, schema revision, credit balances = ledger) | staging smoke test |
| Secrets | Only from environment / git-ignored `infra/.env`; commits scanned for secret values before each phase commit | manual check per commit |

## Known limitations / open items
| Item | Risk | Plan |
|---|---|---|
| Per-email lockout can be triggered by an attacker to block a victim for 15 min | Low (DoS only) | **Accepted**: the victim can still reset their password (reset clears the lockout path) and Google sign-in is unaffected |
| Google flow never run against real Google (no client credentials yet) | Medium until tested | Test with real credentials before launch |
| SMTP code exercised end to end against a STARTTLS sink in staging, not yet against the real mail provider | Low | Send one test email from production before launch |
| No MFA (active-sessions list is done) | Medium | Before launch, at least for admins |
| Leftover media after a storage failure during account deletion is logged, not retried automatically | Low | Admin sees it under Admin → Problems; automatic retry later |
| CSP allows `'unsafe-inline'` scripts (Next.js inline bootstrap) | Low–medium (XSS impact) | Move to nonces once the app renders those pages dynamically |
| Stuck-job reaper only runs on a schedule if `celery beat` is started | Low | `DEPLOYMENT.md` |
| Behind a reverse proxy, client IPs need `uvicorn --proxy-headers --forwarded-allow-ips` | Rate limits keyed on proxy IP if misconfigured | `DEPLOYMENT.md`, Phase 12 |
| Dependency audit (pip-audit, npm audit) run by hand: clean on 2026-11-28; no CI pipeline exists | Low | Add a CI job when the repository gets CI |
| No external penetration test; no MFA | Medium | Before public launch |

## Still to build
| Control | Phase |
|---|---|
| URL ingest (yt-dlp) — disabled; if enabled: allow-listed hosts, rights confirmation, admin-gated | later |

## Reporting
Until a security contact exists, report issues privately to the project owner.
