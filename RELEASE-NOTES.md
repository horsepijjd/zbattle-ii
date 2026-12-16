# ZBattle II v0.3.0

- Host a Snes9x++ waiting-game directory on the shared native and TLS ports. Separate registration, listing and TCP/UDP verification keep games isolated by emulator.
- Show Snes9x++ players, transport, encryption and version on the web and in the JSON API. Open games through snes9xpp:// links. The TLS directory carries encrypted listings and certificate fingerprints.
- Set `snes9xpp_games_heading` in `web_text` to customize the split table heading.

## Upgrade

Replace the executable and keep your configuration. Snes9x++ listings are enabled by default. Set `snes9xpp` to `false` if you want to disable them, including on installations that previously disabled every native listener.

## Earlier release v0.2.0

- List FCEUXK waiting games as a third platform. FCEUXK uses its own `FKHOST1` and `FKLIST1` verbs on the shared native port and TLS listener, and proves its game port with `FKPROBE1` and `FKPROOF1`. VirtuaNES-K and FCEUXK lists never contain each other's games, and a host cannot pass the other platform's port check. [FCEUXK protocol](DIRECTORY.md#fceuxk-protocol)
- FCEUXK listings carry the player limit (2 to 4), the TCP or UDP transport, the host's encryption level, whether it is forced, the certificate fingerprint, and the FCEUXK version. Encrypted games and fingerprints are published and listed only over TLS.
- The web pages and JSON API show FCEUXK games with `platform` `fceuxk`, `fceuxk://` join links (`?transport=udp` for UDP games) and the encryption level. `web_split_games` adds an FCEUXK table with the `fceuxk_games_heading` label.
- Set `fceuxk` to `false` to turn off the FCEUXK directory. The `virtuanes_tls_port` listener now serves both VirtuaNES-K and FCEUXK and runs while either platform is enabled. The startup line for it reads `Native TLS port`.

## Upgrade

Replace the executable and keep your configuration. FCEUXK listings are on by default. A configuration that turned off ZSNES and VirtuaNES-K to run without a native listener now opens one for FCEUXK unless it also sets `fceuxk` to `false`.

## Earlier release: v0.1.1

- Run the merged ZSNES and VirtuaNES-K directory as a standalone Rust executable on Windows or Linux. The web and JSON listings can show games from both platforms.
- Serve HTTPS directly with Rustls and AWS-LC. TLS 1.3 prefers X25519MLKEM768 when the client supports it. Use built-in ACME with HTTP-01 for issuance and renewal, or point the server at external PEM files. Renewed certificates take effect while the server is running.
- Publish ZLinker servers using automatic endpoint verification or a registry token. Registry tokens also work when a reverse proxy hides the publisher's peer IP address.
- Verify ZLinker netplay certificates, expose verification status in the JSON API, and enable `require_valid_zlinker_certificate` to list only verified servers and their games. The optional `zlinker_ca_file` setting supports private CAs.

### Upgrade

Replace the Python launcher with `zbattle-ii` or `zbattle-ii.exe`. Keep your JSON configuration, optional registry, and ACME state directory. Existing usable ACME certificates can be loaded at startup. The Rust client creates an ECDSA account key when it first needs to issue or renew. See [Deployment](DEPLOYMENT.md) and [Directory setup](DIRECTORY.md).
