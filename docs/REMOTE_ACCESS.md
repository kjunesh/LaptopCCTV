# Remote access, DDNS and HTTPS

The safest way to reach the dashboard from outside the house is a VPN. Port
forwarding is supported when you need a plain browser URL, but it exposes the
login page to the internet. HTTPS is strongly recommended in that case.

## 1. Confirm LAN access

1. Set `host` to `0.0.0.0` in `config\config.json` (the default) and restart the
   service.
2. Find the laptop address in **System → Network** or run `ipconfig`.
3. Allow the port through Windows Firewall. The installer creates an inbound
   TCP rule for the configured port on the **Domain** and **Private** profiles.
4. Open `http://<lan-ip>:8080/` from another device on the same network.
5. If it fails, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md#lan-access).

The dashboard shows the LAN URL and a QR code that phones can scan. The default
QR target is the LAN URL; the API can also generate codes for the local or
public URL.

## 2. Choose an access method

| Method | Security | Effort | Notes |
| --- | --- | --- | --- |
| **VPN** (WireGuard, Tailscale, ZeroTier) | Best | Low | No router changes, no public login page. Recommended. |
| **Reverse proxy + HTTPS** | Good | Medium | Caddy/nginx terminates TLS, proxies to `127.0.0.1:8080`. |
| **Direct HTTPS + port forward** | Acceptable | Medium | Requires a certificate and a forwarded port. |
| **Direct HTTP + port forward** | **Not recommended** | Low | Credentials and video travel in clear text. |

Whatever you choose, set **Settings → Security → IP allow-list** to the ranges
you actually use. Loopback is always allowed so you can recover locally.

## 3. VPN access (recommended)

Install a VPN such as Tailscale or WireGuard on the laptop and on the client
device. Connect the client, then browse to the laptop's VPN address:

```text
http://<vpn-ip>:8080/
```

No port forwarding is needed and nothing is exposed to the public internet.

### Tailscale

Tailscale builds an encrypted WireGuard mesh between your devices. It works on
a normal home network, a shared office LAN, or a fully private setup where
only your own machines can talk to each other.

1. Install Tailscale on the CCTV laptop and on every phone or computer that
   should view the dashboard, and sign them into the same tailnet.
2. Check the address with `tailscale status`. MagicDNS gives a stable name such
   as `lycansrvr.tailf4b857.ts.net`.
3. Open `https://<machine>.<tailnet>.ts.net:8080/` (this deployment uses
   `https://lycansrvr.tailf4b857.ts.net:8080`).
4. For HTTPS, run `tailscale cert <machine>.<tailnet>.ts.net`, point
   `tls.certfile` / `tls.keyfile` at the files it creates, set `public_url` to
   the HTTPS name and add that name to `allowed_hosts` (or keep `*`).
5. If you use **Settings → Security → IP allow-list**, include the Tailscale
   range `100.64.0.0/10` so tailnet clients are not locked out.

Nothing listens on the public internet: the dashboard is only reachable from
devices in your tailnet.

#### Closed environments (no internet)

Tailscale normally reaches a coordination server to exchange keys. In an
isolated network:

- Use a self-hosted control server such as **Headscale**, or use plain
  **WireGuard** (no coordination server at all).
- Peers on the same LAN still connect directly. Tailscale falls back to DERP
  relays only when NAT traversal fails; the traffic stays encrypted either
  way.
- To reach cameras on a separate VLAN, enable a **subnet router**:
  `tailscale up --advertise-routes=192.168.50.0/24`, then approve the route in
  the admin console. Advertise only the ranges you need.
- An **exit node** routes a client's internet traffic through another device;
  it is not needed for the dashboard.

#### Personal network

- Use MagicDNS names instead of memorising IPs, and the phone apps for quick
  checks when you are away.
- Share a single device with family (`tailscale share`) instead of adding them
  to the whole tailnet.
- Use **ACLs** to allow only TCP 8080 to the CCTV host for viewer devices.
- Never use **Tailscale Funnel** for the dashboard: Funnel publishes it to the
  whole internet. Plain tailnet access (or Serve) stays private.

#### Scalability

- Tailscale adds no per-camera cost; the work is network bandwidth.
- Direct connections carry video peer-to-peer. Every viewer consumes the CCTV
  host's upload bandwidth, so more viewers need more upstream.
- If `tailscale status` shows a `relay` instead of `direct`, video goes through
  a shared DERP relay and will be slower. Fix NAT/UPnP or place a subnet router
  nearby.
- Disable key expiry on the server device (or re-authenticate when it expires)
  so a remote dashboard does not suddenly disappear.
- Hundreds of tailnet devices are fine. The bottleneck is the laptop's CPU and
  upload, not Tailscale - see the camera scalability table in
  [HARDWARE.md](HARDWARE.md#scalability).


## 4. Port forwarding

1. Give the laptop a **DHCP reservation** or static LAN address.
2. Forward a **different external port** to `192.168.x.x:8080`, for example
   external `8443` → internal `8080`.
3. Create a firewall rule for the external port on the **Public** profile, and
   restrict it to known source addresses if your router supports it.
4. Set `public_url` to the exact URL clients will use, including scheme,
   hostname and external port. This keeps alert links and origin checks correct.
5. Add the hostname to `allowed_hosts` if you set it to anything other than
   `*`.
6. Test from a mobile network **after** enabling HTTPS and the IP allow-list.

Do **not** enable UPnP blindly. Prefer a manual rule and document it.

## 5. Dynamic DNS

The laptop's public IP usually changes. DDNS keeps a hostname pointed at it.

Configure it in **Settings → DDNS**, then press **Update now**. The updater
runs in the background at the chosen interval and only calls the provider when
the public IP changes (or when forced).

### DuckDNS

1. Create a subdomain at <https://www.duckdns.org>.
2. Copy the account token.
3. Set provider `duckdns`, domain `myhome` (or `myhome.duckdns.org`) and the
   token.
4. Enable DDNS, save, then **Update now**. Success reads
   `DuckDNS updated myhome.duckdns.org to <ip>`.
5. Set `public_url` to `https://myhome.duckdns.org:<external-port>`.

### No-IP

1. Create a hostname at <https://www.noip.com>.
2. Set provider `noip`, domain `myhome.ddns.net`, username and password.
3. Enable DDNS and **Update now**. The provider should answer `good` or
   `nochg`.

No-IP free hostnames may require periodic confirmation; a failed update is
logged and retried on the next cycle.

### Custom HTTP endpoint

Set provider `custom` and a URL containing `{ip}` (and optionally `{domain}`):

```text
https://dns.example.net/update?host=myhome.example.net&ip={ip}
```

The URL must use HTTP or HTTPS. Optional Basic auth uses `username` and
`password`. Any 2xx/3xx response counts as success.

### Checking DDNS status

- **System → DDNS** shows the last IP, last update, last error and update count.
- `POST /api/ddns/update` forces an update.
- Logs are under `logs/app.log`, logger `laptopcctv.ddns`.

DDNS only publishes the address. You still need port forwarding or a tunnel.

## 6. HTTPS

### Option A: certificate files on the laptop

Obtain a certificate and key from your CA or a tool such as `win-acme`
(Let's Encrypt). Put them somewhere readable by the service account, then edit
`config\config.json`:

```json
{
  "tls": {
    "enabled": true,
    "certfile": "C:\\ProgramData\\LaptopCCTV\\config\\tls\\fullchain.pem",
    "keyfile": "C:\\ProgramData\\LaptopCCTV\\config\\tls\\privkey.pem"
  },
  "public_url": "https://cctv.example.com:8443",
  "allowed_hosts": ["cctv.example.com", "192.168.1.20", "127.0.0.1", "localhost"]
}
```

Restart the service. Local access changes to `https://127.0.0.1:8080/`.
The app validates at startup that both files exist and refuses to start
otherwise. Certificates are served as provided; renewal is your responsibility.
`win-acme` can run a renewal task that copies the renewed files and restarts
the service.

If you use a self-signed certificate, install the CA on client devices or they
will show a warning. Do not disable certificate validation in a browser.

### Option B: reverse proxy (recommended for TLS)

Run Caddy or nginx on the same laptop and bind the app to loopback:

```json
{
  "host": "127.0.0.1",
  "port": 8080,
  "trust_proxy": true,
  "public_url": "https://cctv.example.com"
}
```

Example Caddyfile:

```caddyfile
cctv.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Caddy obtains and renews certificates automatically. Set `trust_proxy` **only**
when the proxy is local and clients cannot reach port 8080 directly. Add the
proxy's forwarded host to `allowed_hosts` if you restrict it.

Example nginx location:

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 3600s;
    proxy_buffering off;
}
```

WebSocket upgrades and long-lived MJPEG responses need the upgrade headers and
buffering disabled. HLS is not used by this application.

When `public_url` starts with `https://`, session cookies are marked `Secure`
even if uvicorn itself serves HTTP behind the proxy. Origin checks also accept
the hostname in `public_url`.

### Certificate checklist

- Certificate hostname matches the URL clients use.
- Private key is readable by the service account but not by everyone.
- Port 443 (or your external port) is forwarded and firewalled.
- `public_url` includes the external port when it is not 443.
- Session cookie is `Secure` (check browser developer tools).
- HTTPS redirects are handled by the proxy; the app itself does not redirect
  HTTP to HTTPS.

## 7. QR codes

The dashboard uses `/api/system/qr.svg?target=lan|local|public`. The response is
an SVG and includes an `X-QR-Target` header with the encoded URL. Scanned codes
open the login page; the user still needs credentials.

## 8. Remote access checklist

- [ ] HTTPS enabled or a trusted VPN in use.
- [ ] `public_url` and `allowed_hosts` set to the real external names.
- [ ] IP allow-list restricted to known ranges.
- [ ] Default/weak passwords removed; each person has their own account.
- [ ] Login lockout tested (five bad attempts by default).
- [ ] Firewall rule limited to the required profile and port.
- [ ] Router firmware current; no unused port forwards.
- [ ] Backups of the data directory tested.
- [ ] Alerts configured so you notice unexpected motion or logins.

## Troubleshooting remote access

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| LAN works, internet does not | Port not forwarded or ISP uses CGNAT | Check the router; compare the WAN IP with the IP reported by the app. CGNAT requires a VPN/tunnel. |
| Connection times out | Firewall profile/port mismatch | Check the Windows rule and router rule; test the external port from a mobile network. |
| `400 Bad Request` / bad host | `allowed_hosts` missing the hostname | Add the exact hostname, including port if non-default. |
| Login works, video does not | Proxy blocks WebSocket | Enable Upgrade/Connection headers and disable buffering. |
| Cookie not sent over HTTPS | `public_url` wrong or mixed HTTP/HTTPS | Use one scheme consistently; set `public_url` to the HTTPS URL. |
| DDNS shows old IP | Update failed or TTL | Press **Update now**, check the error, wait for DNS TTL. |
| Certificate error | Hostname mismatch or self-signed CA | Reissue for the right name or trust the CA on clients. |
