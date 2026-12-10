# ZBattle II v0.1.1

- Run the merged ZSNES and VirtuaNES-K directory as a standalone Rust executable on Windows or Linux. The web and JSON listings can show games from both platforms.
- Serve HTTPS directly with Rustls and AWS-LC. TLS 1.3 prefers X25519MLKEM768 when the client supports it. Use built-in ACME with HTTP-01 for issuance and renewal, or point the server at external PEM files. Renewed certificates take effect while the server is running.
- Publish ZLinker servers using automatic endpoint verification or a registry token. Registry tokens also work when a reverse proxy hides the publisher's peer IP address.
- Verify ZLinker netplay certificates, expose verification status in the JSON API, and enable `require_valid_zlinker_certificate` to list only verified servers and their games. The optional `zlinker_ca_file` setting supports private CAs.

## Upgrade

Replace the Python launcher with `zbattle-ii` or `zbattle-ii.exe`. Keep your JSON configuration, optional registry, and ACME state directory. Existing usable ACME certificates can be loaded at startup. The Rust client creates an ECDSA account key when it first needs to issue or renew. See [Deployment](DEPLOYMENT.md) and [Directory setup](DIRECTORY.md).
