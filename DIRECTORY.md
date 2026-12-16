# ZBattle II

Build and run the directory from the checkout:

```sh
cargo build --release --locked
target/release/zbattle-ii --host 0.0.0.0 --port 8080 --config config.example.json
```

On Windows, run `target/release/zbattle-ii.exe` with the same arguments. ZBattle II serves the ZSNES directory and the VirtuaNES-K, FCEUXK and Snes9x++ waiting-game protocols on native port 7846 by default. The directory executable runs without Python.

`/servers` shows servers, `/games` shows waiting games, and `/` opens the configured default view. Each page has a **Refresh** link. `/api/v1` returns the `servers` and `games` arrays. `/api/v1/servers` and `/api/v1/games` return them individually. Game entries identify their `platform` as `zsnes`, `virtuanes` or `fceuxk`. ZSNES games include a server-local room ID. The web listing includes games with open seats and excludes started or password-protected ZSNES games. Set `web_split_games=true` to give each platform its own waiting-game table. Use [config.example.json](config.example.json) to customize the text. Set `"web_template": "index.example.html"` to try the [sample HTML template](index.example.html).

Open the master address and netplay port in ZSNES. The enhanced browser supports double-click, Enter, **Connect**, **Waiting/Servers**, **Refresh** and **Close**. Stock clients use chat commands `SERVERS`, `WAITING`, `R` and `MORE`. Press Space then Enter for the next page on clients that suppress empty lines. `web`, `api`, `enhanced`, `classic`, `tcp`, `udp` and `automatic` independently enable each interface or registration mode.

In VirtuaNES-K open **Waiting games…** and enter the directory host and native port. **List my game** advertises the host, and **Refresh** lists VirtuaNES games. In FCEUXK open **Netplay > Waiting Games...**, enter the same address, check **List my game** before hosting, and press **Refresh** to list FCEUXK games. The emulators use separate verbs and port checks, so each one lists only its own games and a host of one cannot be listed as the other. ZSNES clients receive ZSNES games and servers. Set `zsnes=false`, `virtuanes=false`, `fceuxk=false` or `snes9xpp=false` to turn off one platform's native directory and remove its entries from the web. Install the protocol handlers supplied with the respective emulators to open `zsnes://`, `virtuanes://`, `fceuxk://` and `snes9xpp://` links from a browser.

## HTTPS

ZBattle II can serve HTTPS directly with Rustls and TLS 1.2 or 1.3. Merge these settings into the JSON configuration to use an existing certificate and private key. Set `http` to `true` to keep the separate HTTP listener on `--port`. Paths are relative to the configuration file unless absolute. ZBattle II checks for updated PEM files every 15 seconds and keeps the last working certificate if a reload fails.

```json
{
  "http": false,
  "https": {"port": 443, "certificate": "fullchain.pem", "key": "privkey.pem"}
}
```

### Shared TLS listener

Set `"virtuanes_tls_port": 7847` inside the `https` object to serve the VirtuaNES-K, FCEUXK and Snes9x++ waiting-game protocols over TLS on `netplay_host`. The listener runs while any hosted platform is enabled. It uses the same certificate and reloads as HTTPS, including ACME renewals. In a wolfSSL-enabled VirtuaNES-K build or in FCEUXK or Snes9x++, enter `directory.example.org` and check **TLS directory** in the waiting-games dialog. Include the port if it differs from 7847. The certificate must match the directory name and be trusted by the client.

The TLS list includes the host's preferred encryption level, whether the host forces it, the public certificate fingerprint, and the game's TCP or UDP transport. VirtuaNES-K, FCEUXK and Snes9x++ check the fingerprint when joining. Encrypted games are listed only over TLS, and the plain list omits fingerprints. Publication verifies the advertised port over the game's transport. UDP links include `?transport=udp`. The native directory connection remains TCP for both game transports. Game traffic goes directly between players.

### FCEUXK protocol

FCEUXK requests are tab-separated lines that start with `F`, so they share the native port and the TLS listener with VirtuaNES-K. Titles and nicknames are hexadecimal UTF-8, encryption is `0` (none), `1` (data) or `2` (all), and a missing fingerprint is `-`.

| Request | Reply |
| --- | --- |
| `FKLIST1` | `GAME address players limit transport encryption force fingerprint version title nick` rows, then `END` |
| `FKHOST1 port limit transport encryption force fingerprint version title nick` | `VERIFY proof` for TCP or `VERIFY proof cookie` for UDP, then `OK`, `ERR_PORT` or `ERR` |

For the port check, the directory sends `FKPROBE1` on a TCP connection to the game port, or `FKPROBE1 cookie` in a UDP datagram, and the host answers `FKPROOF1 proof`. While listed, the host sends `PING` or `COUNT players` at least every 20 seconds and receives `OK`. Closing the connection removes the game. The port must be 1024 or higher and the limit 2 to 4 players. The version is 1 to 16 letters, digits or `._+-`. Encrypted games and fingerprints are accepted only over TLS. Other `FKHOST` and `FKLIST` versions receive `ERR_VERSION`.

### Snes9x++ 0.3

The `snes9xpp` configuration switch defaults to true. Snes9x++ uses the same
native and TLS listeners and field sequence as FCEUXK, with its own verbs
`S9HOST1`, `S9LIST1`, `S9PROBE1` and `S9PROOF1`. The two platforms have
independent registries. The server checks the selected TCP or UDP game port
and returns encrypted listings and fingerprints only over TLS. Level 2
corresponds to **Game** in Snes9x++.

The web and JSON listings use platform `snes9xpp` and version `Snes9x++ 0.3`.
The URL is `snes9xpp://host:port` for TCP, with `?transport=udp` for UDP.
Use `snes9xpp_games_heading` to customize the split web table. In Snes9x++,
open **Netplay → Waiting Games** and enter this directory's address.

### Built-in ACME

ZBattle II can obtain and renew a certificate for one DNS name using its Rust ACME client and the [HTTP-01 challenge](https://www.rfc-editor.org/rfc/rfc8555.html#section-8.3). The default CA is Let's Encrypt. Review the CA's terms before enabling `accept_terms`.

```json
{
  "http": false,
  "https": {
    "port": 443,
    "acme": {
      "domain": "directory.example.org",
      "email": "operator@example.org",
      "accept_terms": true,
      "state_dir": "acme"
    }
  }
}
```

Point the DNS name at the server and make public TCP port 80 reach ZBattle II. If the regular HTTP listener uses the challenge port, it also serves challenges. Otherwise, ZBattle II opens a temporary listener on the configured `--host` during validation. Set `acme.http_port` when a router or proxy forwards public port 80 to a different local port. With `http=false`, the temporary listener serves only the active challenge.

Keep `state_dir` private and writable by ZBattle II. Relative paths are resolved from the JSON configuration file. The service stores the account key and issued certificate there, reuses a valid certificate on restart, and loads renewed certificates without a restart. Set `acme.directory` to use another HTTPS ACME directory, such as Let's Encrypt staging. The CA must support HTTP-01 and allow account registration without external account binding. The client verifies the CA endpoint with the system root store or the PEM bundle specified by `SSL_CERT_FILE`.

### Reverse proxy

You can also let a reverse proxy obtain the certificate and terminate HTTPS. Enable `http`, omit `https`, bind the web listener to loopback, and forward the site and `/heartbeat` with the original paths and a Content-Length for heartbeat requests. Configure `netplay_host` separately for emulator access. Native emulator clients connect directly to the native TCP and UDP listeners.

## Publish a server

Configure zlinker with a name and the ZBattle II HTTPS heartbeat URL. The server opens the connection directly and refreshes the snapshot on changes and at least every 20 seconds. Entries disappear after 65 seconds without a heartbeat.

```ini
master_enabled=true
master_name=Friday SNES
master_url=https://directory.example.org/heartbeat
```

Rustls verifies the certificate chain and endpoint name and requires TLS 1.2 or newer. It uses the Windows root store or the system CA bundle on Linux. Set `master_ca_file` to a PEM file for a private CA or a self-signed server certificate. Relative paths start in the directory containing `zlinker.conf`. `SSL_CERT_FILE` can supply a default PEM bundle when the configuration omits `master_ca_file`. Plain HTTP is available at `127.0.0.1` for local testing.

Automatic registration verifies a random challenge at the observed source IP and advertised game-server TCP port. Forward that port to zlinker. ZBattle II uses the socket peer address for this check. For a reverse proxy that hides the publisher address, use the registry option below. The check establishes control of the endpoint. The server supplies the game names and player counts.

For a fixed DNS name, pass a registry file as the positional argument. Generate a unique credential with `python -c "import secrets,hashlib; t=secrets.token_hex(32); print(t,hashlib.sha256(t.encode()).hexdigest())"`. Set `master_token` on the game server and put its digest in the registry.

```json
{"Friday SNES":{"host":"play.example.org","port":7845,"token_sha256":"64 lowercase hexadecimal characters"}}
```

### Verify ZLinker netplay certificates

ZBattle II can verify the certificate on the advertised ZLinker TCP netplay port. ZLinker uses the same certificate for TLS and DTLS. The directory performs a TLS 1.3 handshake and checks the certificate chain, dates, and DNS name or IP address. The ZSNES server and game records in the JSON API include a `certificate_verified` boolean. With the default permissive policy, servers can still be listed when they use plaintext or fail verification.

Set `"require_valid_zlinker_certificate": true` in the ZBattle II JSON configuration to publish only verified ZLinker servers and their games. A failed verification rejects the heartbeat and removes any existing listing for that publisher. The policy applies to both automatic and registry registration and to web, API, and native ZSNES listings. Netplay clients still negotiate and verify their own connections. ZLinker controls whether it accepts plaintext connections through its `force` setting.

For an automatically registered ZLinker server with a DNS certificate, set `master_hostname` in `zlinker.conf`. Its DNS records must include the observed publisher IP. ZBattle II connects to that IP for the probe and lists the verified name. With no `master_hostname`, the certificate must contain the observed IP in its subject alternative names. For a registered server, the registry's `host` supplies the verification name.

The directory uses the Windows root store or the Linux system CA bundle by default. To trust a private CA, set `"zlinker_ca_file": "game-server-ca.pem"`. This PEM bundle is resolved relative to the JSON configuration. If it is omitted or null, `SSL_CERT_FILE` can supply a bundle before the directory tries the system roots. Restart the directory after changing the trust bundle.

The regression drivers use Python and launch the Rust executable. Run `python -B test-directory.py --standalone` for automatic publication with a fixture publisher, native browsing, and separate VirtuaNES-K, FCEUXK and Snes9x++ listings. With the OpenSSL CLI installed, run `python -B test-https.py` for HTTPS, all three TLS waiting-game protocols and PEM reload, and `python -B test-acme.py` for issuance and renewal against a local test CA. Pass `--server PATH` to `test-https.py` or replace `--standalone` with `--server PATH` in `test-directory.py` to exercise the ZLinker release executable.

Run `python -B test-https.py --server PATH --zlinker-certificates` to test the directory's verification of an actual ZLinker netplay listener in permissive and strict modes.
