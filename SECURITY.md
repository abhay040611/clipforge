# Security

_Status (Phase 9): authentication, sessions, authorization, uploads and the audit log are built and covered by
automated tests (`backend/tests/`). **No independent security review or penetration test has been done, and no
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
| Secrets | Only from environment / git-ignored `infra/.env`; commits scanned for secret values before each phase commit | manual check per commit |

## Known limitations / open items
| Item | Risk | Plan |
|---|---|---|
| Per-email lockout can be triggered by an attacker to block a victim for 15 min | Low (DoS only) | Phase 10: CAPTCHA-free alternative such as email unlock link |
| Google flow never run against real Google (no client credentials yet) | Medium until tested | Test with real credentials before launch |
| SMTP backend not exercised against a real mail server | Low | Test with provider in Phase 12 |
| No MFA, no "active sessions" list in the UI | Medium | Phase 10 |
| Account deletion removes media before the DB commit; a DB failure afterwards leaves an account without media | Low | Move deletion to a background job with retry (Phase 10) |
| A job whose queue message is lost stays `queued` (credits held) until cancelled | Low | Phase 10: stuck-job reaper |
| Behind a reverse proxy, client IPs need `uvicorn --proxy-headers --forwarded-allow-ips` | Rate limits keyed on proxy IP if misconfigured | `DEPLOYMENT.md`, Phase 12 |
| Dependency vulnerability audit not yet automated | Unknown | Phase 10 (pip-audit, npm audit) |

## Still to build
| Control | Phase |
|---|---|
| URL ingest (yt-dlp) — disabled; if enabled: allow-listed hosts, rights confirmation, admin-gated | later |

## Reporting
Until a security contact exists, report issues privately to the project owner.
