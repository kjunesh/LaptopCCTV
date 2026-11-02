# Alerts

Laptop CCTV Server can send a notification when motion is detected. Two
channels are supported independently:

- **Telegram** — a bot sends a message or photo to a chat, group or channel.
- **Email** — SMTP with STARTTLS, implicit SSL or no encryption, with an
  optional inline snapshot.

Alerts are dispatched from a background thread after the motion event is
created, so a slow provider does not block camera capture or recording.

## How alerts are triggered

1. Motion detection creates a `MotionEvent` and, if snapshots are enabled,
   saves a JPEG.
2. `AlertService.handle_motion` checks whether at least one channel is enabled.
3. A **global cooldown** (`alerts.cooldown_seconds`, default 300 s) suppresses
   additional alerts. It is shared by all channels and resets only after an
   alert attempt.
4. For each enabled channel, the service sends the message and attaches the
   snapshot if `attach_snapshot` is true.
5. Success marks the event's `alert_sent` flag. Failures are counted and the
   last error is shown under **System → Alerts** and in the logs.

The cooldown is intentionally conservative. A busy scene can generate many
events; without it, providers would rate-limit or block the account.

## Configure Telegram

1. In Telegram, message **@BotFather** and run `/newbot`.
2. Choose a name and username. Copy the HTTP API token.
3. Start a chat with your bot (or add it to a group/channel with permission to
   post). Send it any message.
4. Get the chat ID:
   - Personal chat: open
     `https://api.telegram.org/bot<TOKEN>/getUpdates` after messaging the bot
     and read `message.chat.id`.
   - Group: add the bot to the group, send a message, and use the negative ID
     from `getUpdates`.
   - Channel: add the bot as an administrator and use the channel ID
     (`-100...`).
5. In **Settings → Alerts → Telegram**, enable it, paste the token and chat ID,
   save, then press **Send test**.
6. If the test succeeds, enable **Attach snapshot** and trigger motion (or wait
   for a real event).

The token looks like `123456789:AA...` and is masked after saving. Sending the
masked value back leaves it unchanged. To replace it, enter a new token; to
clear it, use `clear_secrets` as described in
[CONFIGURATION.md](CONFIGURATION.md#secrets).

**How it sends:** if a snapshot is available and attachments are enabled, the
service calls `sendPhoto` with the caption. If Telegram rejects the image, it
falls back to `sendMessage`. Messages are capped at 1024 characters for captions
and 4000 for text.

**Privacy note:** the bot token grants control of the bot. Use a dedicated bot,
do not reuse the token elsewhere, and revoke it with BotFather if leaked.
Snapshots leave the laptop and are stored by Telegram.

## Configure email

1. Obtain SMTP settings from your provider. Common examples:

   | Provider | Host | Port | Security |
   | --- | --- | --- | --- |
   | Gmail | `smtp.gmail.com` | 587 | STARTTLS |
   | Microsoft 365 | `smtp.office365.com` | 587 | STARTTLS |
   | Fastmail | `smtp.fastmail.com` | 465 | SSL |
   | Local relay | your server | 25 | none (trusted LAN only) |

2. For Gmail or Microsoft 365, create an **app password**; normal account
   passwords usually fail when MFA is enabled.
3. Fill in **SMTP host**, **port**, **security**, **username**, **password**,
   **from** and **to**. Multiple recipients are comma-separated.
4. Save and press **Send test**.
5. Check spam/junk and the provider's "sent" folder if the test reports success
   but no message arrives.

`from` must be a valid address and is usually the same as the SMTP username.
Some providers reject a `from` address they do not own. `to` is validated as a
comma-separated list.

**How it sends:** the message is multipart (plain text + HTML). If a snapshot is
attached, it is embedded as a `cid:motion-snapshot` image. The SMTP connection
times out after 25 seconds. STARTTLS uses the system CA store; SSL uses
`SMTP_SSL`.

**Privacy note:** snapshots and dashboard links are sent through your mail
provider. Use a mailbox you control and consider the retention policy of the
provider.

## Message contents

Both channels receive:

```text
Motion detected
Camera: Front Door
Time: 2026-11-02T22:01:17Z
Motion area: 3.42%
Dashboard: http://192.168.1.20:8080/events
```

The dashboard link uses `public_url` from `config\config.json` when set,
otherwise the local bind address. Set `public_url` if alerts are read outside
the LAN; a `127.0.0.1` link is useless on a phone.

For email, the subject is always `Laptop CCTV: motion detected`. For Telegram,
the same text is the caption or message body.

## Testing

The **Send test** buttons in Settings call:

```text
POST /api/settings/test-alert
{"channel": "telegram"}
{"channel": "email"}
```

The response is `{"ok": true|false, "channel": ..., "message": "..."}`. Tests
are audited. They do **not** respect the motion cooldown and do **not** include
a snapshot.

You can also test from the command line after signing in and obtaining a CSRF
token:

```powershell
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/api/auth/login `
  -WebSession $session -ContentType "application/json" `
  -Body '{"username":"admin","password":"your-password"}'
$headers = @{ "X-CSRF-Token" = $login.csrf_token }
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/api/settings/test-alert `
  -WebSession $session -Headers $headers -ContentType "application/json" `
  -Body '{"channel":"telegram"}'
```

## Cooldown tuning

| Situation | Suggested value |
| --- | --- |
| Quiet front door | 120-300 s |
| Busy street / trees moving | 600-1800 s |
| One alert per event desired | 30-60 s, with a higher `min_area_percent` |

The cooldown starts when an alert is dispatched, even if delivery fails. This
prevents hammering a broken provider. Check **System → Alerts** for `last_error`
and the `sent`/`failed` counters.

## Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| No alerts at all | Both channels disabled, motion disabled, or no events | Check Events, enable a channel, verify motion. |
| Telegram `401 Unauthorized` | Bad or revoked bot token | Regenerate with BotFather and re-enter. |
| Telegram `400 chat not found` | Wrong chat ID or bot never started | Send `/start` to the bot; use the numeric ID from `getUpdates`. |
| Telegram `403 bot was blocked` | User blocked the bot or bot lacks channel admin rights | Unblock or grant posting rights. |
| Telegram photo rejected, text works | Unsupported image or size | The service falls back to text; check logs. |
| Email authentication failed | Normal password instead of app password, or wrong port/security | Use an app password and the provider's exact settings. |
| Email sent but not received | Spam filtering or `from` mismatch | Check spam, SPF/DKIM, and use an allowed sender. |
| `SMTP timeout` | Firewall blocks outbound 587/465 | Allow outbound SMTP or use a relay. |
| Alerts delayed | Cooldown + provider latency | Check `cooldown_seconds`; delivery is asynchronous. |
| `alert_sent` false after success | Event row update failed or both channels failed | Check counters and logs; success on one channel sets the flag. |
| Snapshot missing | `save_snapshots` disabled or event-only mode | Enable snapshots; alerts still send text. |

Provider status pages are the first stop for widespread outages. Alert
credentials are stored in SQLite and masked in the API but not encrypted; see
[SECURITY.md](SECURITY.md#secrets-at-rest).
