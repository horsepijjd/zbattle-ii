# Deploy ZBattle II

Install Python 3.7 or newer on the server. The project uses the Python standard library.

| Listener | Protocol | Default | Access |
| --- | --- | --- | --- |
| Native directory | TCP and UDP | 7846 | ZSNES clients |
| Web, JSON and registration | HTTP over TCP | 8080 | Browsers, API clients, and publishing ZLinker servers |

Allow inbound TCP and UDP 7846 for native clients. Choose whether to serve HTTP directly or through an HTTPS reverse proxy. ZBattle II also makes outbound TCP connections to game servers when verifying automatic registrations. A machine running VirtuaNet as well needs distinct native listener addresses or ports for the two directories. Change ZBattle II's native port with `netplay_port` in its JSON config.

## Linux

Run from the checkout.

```sh
sudo install -d /opt/zbattle-ii
sudo install -m 0644 zbattle.py native.py presentation.py directory_log.py /opt/zbattle-ii/
sudo install -m 0644 config.example.json /opt/zbattle-ii/zbattle.json
python3 -B /opt/zbattle-ii/zbattle.py --host 127.0.0.1 --port 8080 --config /opt/zbattle-ii/zbattle.json
```

The config binds the native listener on all IPv4 interfaces. Use `--host 0.0.0.0` if you want HTTP to listen on all IPv4 interfaces as well. Preserve your config, optional private registry, and logs when upgrading.

Stop the foreground instance before enabling automatic startup. Save this unit as `/etc/systemd/system/zbattle-ii.service`. If enabling file logs, use an absolute log file path under `/var/lib/zbattle-ii`.

```ini
[Unit]
Description=ZBattle II game directory
After=network.target

[Service]
Type=simple
DynamicUser=yes
StateDirectory=zbattle-ii
WorkingDirectory=/opt/zbattle-ii
ExecStart=/usr/bin/python3 -B /opt/zbattle-ii/zbattle.py --host 127.0.0.1 --port 8080 --config /opt/zbattle-ii/zbattle.json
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

Install Python and use `python.exe` from PowerShell. From the checkout, run these commands for an initial installation.

```powershell
$install = 'C:\Servers\ZBattle-II'
New-Item -ItemType Directory -Force $install | Out-Null
Copy-Item .\zbattle.py,.\native.py,.\presentation.py,.\directory_log.py $install
Copy-Item .\config.example.json "$install\zbattle.json"
python -B "$install\zbattle.py" --host 127.0.0.1 --port 8080 --config "$install\zbattle.json"
```

In another PowerShell session, run `Invoke-RestMethod http://127.0.0.1:8080/api/v1`. For clients on other machines, allow inbound TCP and UDP 7846 in Windows Defender Firewall and any upstream firewall. If serving HTTP directly, bind it to the desired network interface and allow TCP 8080.

For startup at boot, stop the foreground process and create a Task Scheduler task with an **At startup** trigger and **Run whether user is logged on or not**. Use an account with read access to the installation and write access to the configured log directory. Use the full path to the installed `python.exe` for **Program/script**. Set **Add arguments** to `-B "C:\Servers\ZBattle-II\zbattle.py" --host 127.0.0.1 --port 8080 --config "C:\Servers\ZBattle-II\zbattle.json"` and **Start in** to `C:\Servers\ZBattle-II`.

## Verify native browsing and registration

Connect to the native address and port from the ZSNES-N directory browser. The web page and API show registrations as ZLinker servers publish them. Configure publishers to use your reachable `/heartbeat` URL. If a reverse proxy hides a publisher's source address, use registry-backed registration so ZBattle II can identify that publisher. [Registration and API guide](DIRECTORY.md)
