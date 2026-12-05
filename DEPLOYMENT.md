# Deploy ZBattle II

Use a release binary or build with Rust 1.85 or newer and a native C toolchain for the Rustls `ring` provider. The executable serves the directory and manages HTTPS certificates directly.

| Listener | Protocol | Default | Access |
| --- | --- | --- | --- |
| Native directory | TCP and UDP | 7846 | ZSNES over TCP or UDP and VirtuaNES-K over TCP |
| Web, JSON and registration | HTTP over TCP | 8080 | Browsers, API clients, and publishing ZLinker servers |
| Direct HTTPS | TLS over TCP | Configured, typically 443 | Browsers, API clients, and publishing ZLinker servers |

Allow inbound TCP and UDP 7846 for native clients. Choose direct HTTPS with a PEM certificate or built-in ACME, or terminate HTTPS at a reverse proxy. ZBattle II also makes outbound TCP connections to game servers when verifying automatic registrations. A machine running VirtuaNet as well needs distinct native listener addresses or ports for the two directories. Change ZBattle II's native port with `netplay_port` in its JSON config. [HTTPS and ACME configuration](DIRECTORY.md#https)

## Linux

Run from the checkout.

```sh
cargo build --release --locked
sudo install -d /opt/zbattle-ii
sudo install -m 0755 target/release/zbattle-ii /opt/zbattle-ii/
sudo install -m 0644 config.example.json /opt/zbattle-ii/zbattle.json
/opt/zbattle-ii/zbattle-ii --host 127.0.0.1 --port 8080 --config /opt/zbattle-ii/zbattle.json
```

The config binds the native listener on all IPv4 interfaces. Use `--host 0.0.0.0` if you want HTTP to listen on all IPv4 interfaces as well. Preserve your config, optional private registry, and logs when upgrading.

Stop the foreground instance before enabling automatic startup. Save this unit as `/etc/systemd/system/zbattle-ii.service`. If enabling file logs or ACME, configure their writable paths under `/var/lib/zbattle-ii`. For ACME, set `https.acme.state_dir` to `/var/lib/zbattle-ii/acme`.

```ini
[Unit]
Description=ZBattle II game directory
After=network.target

[Service]
Type=simple
DynamicUser=yes
StateDirectory=zbattle-ii
WorkingDirectory=/opt/zbattle-ii
ExecStart=/opt/zbattle-ii/zbattle-ii --host 127.0.0.1 --port 8080 --config /opt/zbattle-ii/zbattle.json
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now zbattle-ii.service
journalctl -u zbattle-ii.service
curl --fail http://127.0.0.1:8080/api/v1
```

## Windows

Use the Rust MSVC toolchain and Visual Studio C++ build tools when building from source. Run these commands from the checkout for an initial installation.

```powershell
$install = 'C:\Servers\ZBattle-II'
cargo build --release --locked
New-Item -ItemType Directory -Force $install | Out-Null
Copy-Item .\target\release\zbattle-ii.exe $install
Copy-Item .\config.example.json "$install\zbattle.json"
& "$install\zbattle-ii.exe" --host 127.0.0.1 --port 8080 --config "$install\zbattle.json"
```

In another PowerShell session, run `Invoke-RestMethod http://127.0.0.1:8080/api/v1`. For clients on other machines, allow inbound TCP and UDP 7846 in Windows Defender Firewall and any upstream firewall. If serving HTTP directly, bind it to the desired network interface and allow TCP 8080.

For startup at boot, use an **At startup** task that runs whether a user is logged on or not. Grant the account read access to the installation and write access to the configured log and ACME state directories. Set **Program/script** to `C:\Servers\ZBattle-II\zbattle-ii.exe`, **Add arguments** to `--host 127.0.0.1 --port 8080 --config "C:\Servers\ZBattle-II\zbattle.json"` and **Start in** to `C:\Servers\ZBattle-II`.

## Verify native browsing and registration

Connect to the native address and port from the ZSNES-N directory browser. The web page and API show registrations as ZLinker servers publish them. Configure publishers to use your reachable `/heartbeat` URL. If a reverse proxy hides a publisher's source address, use registry-backed registration so ZBattle II can identify that publisher. [Registration and API guide](DIRECTORY.md)
