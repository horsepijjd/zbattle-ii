# ZBattle II

ZBattle II is a directory for ZSNES servers and waiting games. It serves a web page, JSON APIs, and the ZSNES lobby protocol over TCP and reliable UDP. It runs on Python 3.7 or newer with the standard library.

```sh
python3 zbattle.py --host 0.0.0.0 --port 8080 --config config.example.json
```

Native clients connect on port `7846` by default. The enhanced browser displays server details for a selected server and server and room details for a selected waiting game. [Registration and API guide](DIRECTORY.md)

See the [Linux and Windows deployment guide](DEPLOYMENT.md) for setup, firewall ports, and automatic startup.

See [Benchmarks](BENCHMARKS.md) for measured CPU, RAM, latency, and throughput over native TCP, native UDP, and HTTP.

Edit `web_notice` to add community text and links. Use `web_text` and `classic_text` to customize the web pages and stock ZSNES messages. `web_pages` controls the servers-only, waiting-games-only, and combined views and selects the homepage. [Example configuration](config.example.json)

Run `python3 -B test-directory.py --standalone` on Linux or Windows to exercise HTTP, TCP and UDP with a local fixture publisher. Pass `--server PATH` instead to exercise automatic registration using a real zlinker-rs build. The optional `test-windows.py` exercises the graphical ZSNES-N browser when the other two checkouts are available.

The `logging` section controls console output, HTTP and native session events, and rotating log files. [Logging settings](DIRECTORY.md#logging)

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
