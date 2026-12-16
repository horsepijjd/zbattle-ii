# ZBattle II

ZBattle II is a shared directory for ZSNES servers, VirtuaNES-K, FCEUXK and Snes9x++ games. The Rust executable serves the web listings, JSON API, and the native directory protocols of all four platforms. It supports direct HTTPS using Rustls, with automatic ACME issuance and renewal or external PEM certificates.

```sh
cargo build --release --locked
target/release/zbattle-ii --host 0.0.0.0 --port 8080 --config config.example.json
```

Use Rust 1.85 or newer and a native C toolchain for AWS-LC when building from source. On Windows the executable ends in `.exe`. Native clients connect on port `7846` by default. [Registration and API guide](DIRECTORY.md)

If you downloaded a release archive, run the executable directly from the extracted directory with `--config config.example.json`.

See the [Linux and Windows deployment guide](DEPLOYMENT.md) for setup, firewall ports, and automatic startup.

See [Benchmarks](BENCHMARKS.md) for the loopback benchmark and its historical baseline.

Edit `web_notice` to add community text and links. Use `web_text` and `classic_text` to customize the web pages and stock ZSNES messages. `web_pages` controls the servers-only, waiting-games-only, and combined views and selects the homepage. [Example configuration](config.example.json)

Run `python3 -B test-directory.py --standalone` on Linux or Windows to exercise HTTP, TCP and UDP with a local fixture publisher. Pass `--server PATH` instead to exercise automatic registration using a real zlinker-rs build. The optional `test-windows.py` exercises the graphical ZSNES-N browser when the other two checkouts are available.

The [example configuration](config.example.json) includes logging controls for console output, HTTP and native session events, and rotating log files.

ZBattle II is available under the [GNU General Public License, version 2 or later](LICENSE).

## Screenshots

**Web directory**

![ZBattle II web directory with a custom How to join notice, online servers, and waiting games](docs/screenshots/web-directory.png)

**Servers only**

![ZBattle II web page with server addresses, user limits, and total games](docs/screenshots/web-servers.png)

**Waiting games**

![ZBattle II web page listing waiting games with connection addresses, player counts, versions, and transports](docs/screenshots/web-waiting-games.png)

**ZSNES-N directory browser**

![ZSNES-N servers list with details for the selected server](docs/screenshots/zsnes-servers.png)

![ZSNES-N waiting games list with details for the selected game and server](docs/screenshots/zsnes-waiting-games.png)
