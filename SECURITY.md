# Security

_Status (Phase 1): **no web-facing code exists yet**, so there is nothing to certify. This file records the threat
model and the controls each later phase must implement and test. No security certification is claimed._

## Findings in existing code relevant to a multi-user service
| # | Finding | Status |
|---|---|---|
| E1 | Engine work dir + transcript cache keyed by file name → cross-user transcript leak if reused as-is | Open — fix in Phase 4 adapter (per-job dirs, content-hash cache) |
| E2 | Engine outputs to shared `output/<type>/` by file name → cross-user overwrite | Open — Phase 4 |
| E7 | `safe_name()` strips `/ \ ..` (path traversal blocked), but distinct names collide | Traversal covered by unit test; internal names will be UUIDs |
| — | yt-dlp URL ingest can fetch arbitrary URLs (SSRF / rights risk) | SaaS: disabled by default, allow-listed hosts, admin-gated |

## Required controls (tracked per phase)
| Control | Phase | Tested by |
|---|---|---|
| argon2id password hashing, no plaintext anywhere (incl. logs) | 3 | unit + log scan |
| Session cookies httpOnly / Secure / SameSite=Lax, CSRF token on mutating routes | 3 | API tests |
| Rate limiting (IP + account) and login lockout with backoff | 3 | API tests |
| Email verification, password reset tokens: random, hashed at rest, single-use, short TTL | 3 | API tests |
| RBAC on every route; admin routes deny non-admins | 3, 10 | API tests |
| Object-level authorization (owner check on every project/asset/job/clip) | 3 | **isolation tests** |
| Upload validation: ffprobe content check, type allow-list, size + duration caps, UUID storage keys | 3, 4 | API tests |
| Private media only via short-TTL presigned URLs | 3 | API tests |
| Secrets only from environment / secret store; never sent to the browser | 3 | config tests + repo scan |
| Webhook signature verification + idempotent processing; never trust frontend payment success | 9 | replay tests |
| No card data stored (provider-hosted checkout only) | 9 | schema review |
| Audit log for auth, billing, admin and data-deletion events | 3, 9, 10 | API tests |
| Account deletion removes user data and media (with billing records retained as legally required) | 3 | API tests |
| Dependency vulnerability audit (pip-audit, npm audit) | 10 | CI |

## Reporting
Until a security contact exists, report issues privately to the project owner.
