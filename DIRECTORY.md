# ZBattle II

Run `python3 zbattle.py --host 0.0.0.0 --port 8080 --config config.example.json` with Python 3.7 or later. HTTP serves the directory and heartbeat endpoint. Native netplay uses port 7846 by default.

`/servers` shows servers, `/games` shows waiting games with their connection addresses, and `/both` shows both lists. `/` opens the configured default view. `/api/v1` returns a JSON object containing `servers` and `games`. `/api/v1/servers` and `/api/v1/games` return those arrays individually. Server records include `users`, `user_limit`, `total_games`, and the number of discoverable `waiting` games. Older publishers can leave the limit and total unknown. Totals count the rooms currently held by the server, including full, started and password-protected rooms. Those rooms are excluded from the waiting games list. A waiting game includes its room ID, name, server, host, port, address, player count, limit, version, transport and launch URL. Room IDs are local to each server.

Open the master address and netplay port in ZSNES. The enhanced browser supports double-click, Enter, **Connect**, **Waiting/Servers**, **Refresh** and **Close**. Stock clients use chat commands `SERVERS`, `WAITING`, `R` and `MORE`. Press Space then Enter for the next page on clients that suppress empty lines. `web`, `api`, `enhanced`, `classic`, `tcp`, `udp` and `automatic` independently enable each interface or registration mode.

## Customize the directory

Use `web_pages` to enable or disable `servers`, `games` and `both` individually. Set `default` to the enabled view that should open at `/`. All three views are enabled by default, and `/` opens `both`. Disabling a web view removes its navigation link and leaves the JSON and native interfaces available.

Set `web_notice` in the JSON configuration to show an optional area on both web pages. Its `title`, `paragraphs` and `links` can be used independently. Each link has a `label` and a `url`. Use an `https://` or `http://` URL or a path starting with `/`. The title, paragraphs and link labels are plain UTF-8 text.

Use `web_text` to set the browser title, page heading, navigation labels, table headings and empty messages. Use `classic_text` to set the stock ZSNES greeting, list headings, empty message, page hints and disabled-interface message. Keep classic text in printable ASCII and use 28 characters or fewer per message for the stock chat window. Omitted settings use the built-in defaults. See [the example configuration](config.example.json) for every key.

## Logging

Set `logging` in the JSON config to control log output. `level` accepts `debug`, `info`, `warn`, `error`, or `off`. Use `console` for stderr logging and `file` for a log path relative to the configuration. Leave `file` empty to disable file logging. `max_bytes` and `backup_count` control size-based rollover and the number of backups. Set either to `0` to keep a single append-only file.

The `http` and `native` switches control HTTP access logs and native TCP/UDP session logs independently. Set `include_ip` to `false` to omit client IP addresses. Heartbeats log the status code without their tokens or body. Startup still prints HTTP and native listener addresses to stdout for scripts. [Example configuration](config.example.json)

## Publish a server

Configure zlinker with a name and heartbeat address. The publisher uses curl and refreshes its snapshot on changes and at least every 20 seconds. Entries disappear after 65 seconds without a heartbeat.

```ini
master_enabled=true
master_name=Friday SNES
master_url=https://directory.example.org/heartbeat
```

Automatic registration verifies a random challenge at the observed source IP and advertised game-server TCP port. Forward that port to zlinker. The heartbeat endpoint must see the publisher's actual address. For reverse-proxy deployments that hide it, use the registry option below. The check establishes control of the endpoint. The server supplies the game names and player counts.

For a fixed DNS name, pass a registry file as the positional argument. Generate a unique credential with `python -c "import secrets,hashlib; t=secrets.token_hex(32); print(t,hashlib.sha256(t.encode()).hexdigest())"`. Set `master_token` on the game server and put its digest in the registry.

```json
{"Friday SNES":{"host":"play.example.org","port":7845,"token_sha256":"64 lowercase hexadecimal characters"}}
```

The ZSNES-N project provides a Windows link handler. Run `python3 -B test-directory.py --standalone` for automatic publication, JSON and native browsing. The zlinker-rs checkout provides the registry-token integration test.
