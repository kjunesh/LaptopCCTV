# Security

Lycandrone Server is designed for a trusted LAN first and for carefully
controlled remote access second. It is not a hardened internet-facing appliance.
This page describes the controls that are implemented, what they do not cover,
and how to operate the system safely.

## Threat model

The main risks are:

- Someone on the LAN or internet discovers the dashboard and tries default or
  weak credentials.
- Credentials or video are intercepted on an untrusted network (HTTP).
- A stolen browser session is replayed.
- A cross-site request performs a state-changing action while an administrator
  is signed in.
- The setup token or database file is read by another local user.
- Disk exhaustion stops recording.
- A compromised laptop exposes the camera, recordings and stored alert
  credentials.

The application mitigates the first five with the controls below. Physical and
OS-level security, full-disk encryption, patching and network segmentation are
your responsibility.

## Authentication

- Passwords are hashed with **bcrypt** (cost 12 by default) after a SHA-256
  pre-hash. Pre-hashing removes bcrypt's 72-byte truncation and still uses a
  per-password salt.
- Password policy: 10-128 characters, at least one letter and one digit, and
  the password must not contain the username. Usernames are 1-64 characters
  (letters, digits, `.`, `_`, `-`).
- The first administrator is created only through `/setup` with the one-time
  token. The setup endpoint returns `409` after any user exists.
- The setup token is generated with `secrets.token_urlsafe(24)` and stored in
  `<data_dir>\config\setup_token.txt`. It is deleted after successful setup.
- Unknown usernames and inactive users are checked against a dummy bcrypt hash,
  so response timing does not reveal whether an account exists.
- Roles are `admin` and `viewer`:
  - **admin**: settings, users, logs, system information, camera restart,
    cleanup, alert tests and DDNS updates.
  - **viewer**: live view, recordings, events, snapshot/download, personal
    password change and logout.
- The last active administrator cannot be demoted, deactivated or deleted.
  Users cannot deactivate or delete themselves.
- Login failures are audited with a truncated username and source IP; the
  password is never logged.

## Sessions

- Sessions are stored in SQLite, not in a signed cookie. The browser receives a
  random 256-bit token; the database stores only its SHA-256 hash.
- The session cookie is `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` when
  TLS is enabled **or** `public_url` starts with `https://`.
- Expiration is sliding (`session_hours`, default 12) and capped at 7 absolute
  days. Inactive and expired rows are cleaned up periodically.
- Each user keeps at most 20 recent sessions; older rows are removed on login.
- Logout revokes the row. Changing a password revokes all other sessions for
  that user. Deactivating a user or changing their role revokes their sessions.
- A WebSocket authenticates with the same cookie and revalidates the session
  when the connection starts. It does not accept tokens in the URL.

## CSRF and origin checks

- Every state-changing API call requires the `X-CSRF-Token` header matching the
  session's CSRF token. GET/HEAD endpoints are read-only.
- `SameSite=Lax` blocks cross-site cookies on most unsafe requests, and the
  explicit header check blocks the rest.
- Mutating requests with an `Origin` header are rejected unless the origin
  matches `Host`, the `X-Forwarded-Host` (when `trust_proxy` is true), or the
  host in `public_url`. Requests without an `Origin` (for example `curl`) are
  allowed only if they also pass CSRF and authentication.
- The WebSocket handshake performs the same origin check.
- WebSocket close codes: `4401` for no/invalid session, `4403` for a blocked IP
  or origin.

The dashboard reads the CSRF token from `/api/auth/session` at startup and adds
it to fetch requests. Do not disable this header in a custom client.

## Login rate limiting

- Failed logins are counted per source IP in a sliding window
  (`login_window_minutes`, default 15).
- After `login_max_attempts` failures (default 5), further attempts get `429`
  with `Retry-After` until the oldest failure leaves the window.
- A successful login clears the failure history for that IP.
- Attempts older than 30 days are pruned.
- If `trust_proxy` is enabled, the first address in `X-Forwarded-For` is used.
  **Only trust this header when a proxy you control overwrites it.** Otherwise a
  client can spoof its IP and evade the limit or the allow-list.

## IP allow-list

- **Settings → Security → IP allow-list** accepts IP addresses and CIDR ranges,
  one per entry, up to 100.
- Empty means allow all.
- Loopback (`127.0.0.1`, `::1`, `localhost`) is **always** allowed so a local
  administrator can recover access.
- The check runs in HTTP middleware before authentication and again during the
  WebSocket handshake. A blocked HTTP request gets `403`; a blocked WebSocket
  closes with `4403`.
- The list applies to the whole app, including `/healthz`.
- IPv4-mapped IPv6 addresses are normalized before matching.

Test changes from a second device before saving if you are remote; a bad list
can lock you out except from the laptop itself.

## Security headers

All responses include:

| Header | Value |
| --- | --- |
| `Content-Security-Policy` | `default-src 'self'`, scripts only from self (no inline JS), images `self/data/blob`, media `self/blob`, WebSocket `ws/wss`, inline styles allowed, `frame-ancestors 'none'` |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `no-referrer` |
| `X-Robots-Tag` | `noindex, nofollow, noarchive` |
| `Permissions-Policy` | camera, microphone, geolocation and payment disabled for the page |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Strict-Transport-Security` | Added only when HTTPS is detected; 1 year, includeSubDomains |

Static assets are cached; authenticated pages and media are `no-store`.
The frontend uses vendored Bootstrap and icon assets, not a CDN, so the CSP
does not need external script or style origins.

## TLS

Direct TLS is configured in `config\config.json` with a certificate chain and
private key. When `public_url` is HTTPS, cookies become `Secure` and HSTS is
sent even if a reverse proxy terminates TLS. See
[REMOTE_ACCESS.md](REMOTE_ACCESS.md) for certificate and proxy options.

The application does not redirect HTTP to HTTPS. If both schemes reach the
same port, use a proxy that redirects. Do not run plain HTTP on the internet.

## Secrets at rest

- The setup token file is restricted to the current user where the filesystem
  supports it.
- Alert and DDNS secrets are stored in the SQLite `settings` table. They are
  masked in API responses but **not encrypted at rest**. Anyone who can read
  the database file can read them.
- Protect `C:\ProgramData\LaptopCCTV` with NTFS permissions. The installer
  grants the service account access; remove unnecessary user access.
- Use a dedicated Telegram bot and an SMTP app password rather than a primary
  account password.
- Full-disk encryption (BitLocker) protects the database and recordings if the
  laptop is stolen. It is strongly recommended.

## Audit trail

`audit_logs` records authentication, setup, settings changes, user management,
password changes, recording/event deletion, camera restarts, alert tests,
manual DDNS updates and retention cleanup. Each row includes the time, user (if
authenticated), username, source IP, action and a short detail string.

View it under **Logs → Audit** or via `GET /api/audit`. Administrators can
filter by action, username, IP and date. Audit rows are not editable through
the API. Application logs are separate files with a rotating retention policy.

## Data protection

- Media paths are resolved under `data_dir`; `..`, absolute paths and symlink
  escapes are rejected before serving or deleting files. Recording directory
  settings accept only relative paths under the data directory.
- Uploads are not accepted by the application; request bodies are limited to
  2 MB.
- Download responses use `Content-Disposition` and `nosniff`.
- Recordings, snapshots and logs are retained according to the retention
  settings. Deleting a recording removes its file and thumbnail; motion events
  may remain with a missing snapshot until their own retention expires.
- Backups contain credentials and video. Store them encrypted and test restore.

## Hardening checklist

- [ ] Use HTTPS or a VPN; never expose HTTP to the internet.
- [ ] Replace the default port if it helps avoid noise, but do not rely on
      obscurity.
- [ ] Set an IP allow-list for the networks you actually use.
- [ ] Use unique, long passwords and one account per person.
- [ ] Keep `trust_proxy` off unless a trusted reverse proxy fronts the app.
- [ ] Restrict `allowed_hosts` to your real hostnames and IPs.
- [ ] Keep Windows, Python and dependencies patched.
- [ ] Run the service as LocalSystem only if you accept its broad privileges;
      otherwise use a dedicated account with access to the data directory and
      devices.
- [ ] Enable BitLocker and lock the laptop when not in use.
- [ ] Back up the data directory and store the backup encrypted.
- [ ] Review audit logs and failed logins periodically.
- [ ] Remove the setup token file after setup (the app does this automatically;
      verify it is gone).
- [ ] Do not install untrusted USB cameras or drivers.

## Known limitations

- No built-in two-factor authentication. Put the dashboard behind a VPN or an
  identity-aware proxy if you need MFA.
- No automatic Let's Encrypt issuance or renewal; use a reverse proxy or
  `win-acme`.
- Alert secrets are masked in the API but not encrypted in SQLite.
- Settings are global; there is no per-user camera or recording scope.
- Up to four cameras are supported. Each has its own recorder and motion
  events; live audio and talkback stay with the primary camera. All cameras
  share the same access controls.
- `/healthz` is unauthenticated (it exposes only status and version).
- Python dependencies are installed from PyPI unless the offline bundle is
  used; verify wheel sources for high-security deployments.

## Incident response

If you suspect compromise:

1. Stop the service: `.\service\stop_service.bat`.
2. Disconnect the laptop from the network or block the forwarded port.
3. Change the dashboard passwords and revoke all sessions by restarting after
   changing the database or by using user management (role changes and password
   resets revoke sessions).
4. Rotate the Telegram bot token, SMTP password and DDNS credentials.
5. Review `audit_logs`, `logs\app.log` and `logs\service.log`.
6. Inspect recordings and snapshots for unexpected access or deletion.
7. Rebuild the virtual environment from `requirements-runtime.txt` and patch
   Windows/Python.
8. Restore data from a known-good backup if files were modified.

For reporting a vulnerability in this project, do not publish exploit details
with live credentials or recordings. Provide a minimal reproduction and the
version from `/api/status`.
