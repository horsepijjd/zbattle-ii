"""ZBattle II server and waiting-game directory. Standard library only."""
import argparse
import hashlib
import hmac
import html
import ipaddress
import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from directory_log import configure as configure_logging, log
from presentation import CLASSIC_TEXT, WEB_TEXT, notice_options, page_options, text_options

TTL = 65


def load_registry(path):
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    for name, item in entries.items():
        host = item["host"]
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"(?=.{1,253}$)(?:[a-zA-Z0-9-]+\.)*[a-zA-Z0-9-]+", host):
                raise ValueError("invalid registered host")
        if not name or not 1 <= item["port"] <= 65535 or not re.fullmatch("[a-f0-9]{64}", item["token_sha256"]):
            raise ValueError("invalid registry entry")
    if len({v["token_sha256"] for v in entries.values()}) != len(entries):
        raise ValueError("each registered server needs its own token")
    return entries


class Directory(BaseHTTPRequestHandler):
    snapshots = {}
    lock = threading.Lock()
    registry = {}
    modes = dict(web=True, api=True, classic=True, enhanced=True, tcp=True, udp=True, automatic=True)
    web_text = WEB_TEXT
    web_pages, web_default = page_options({})
    classic_text = CLASSIC_TEXT
    web_notice = ("", [], [])
    probes = threading.BoundedSemaphore(12)

    @classmethod
    def listing(cls):
        now = time.monotonic()
        with cls.lock:
            expired = [k for k,v in cls.snapshots.items() if now-v[0] >= TTL]
            for k in expired:
                del cls.snapshots[k]
            live = sorted(cls.snapshots.values(), key=lambda v: (v[3].lower(), v[4], v[5]))
        servers, waiting = [], []
        for seen, users, games, name, host, port, user_limit, total_games in live:
            addr = ("["+host+"]" if ":" in host else host)+":"+str(port)
            link = "zsnes://"+addr
            servers.append(dict(name=name,host=host,port=port,address=addr,users=users,
                                user_limit=user_limit,total_games=total_games,waiting=len(games),url=link))
            for ident,(game,players,limit,version,transport,details) in sorted(games.items()):
                waiting.append(dict(id=ident,name=game,server=name,host=host,port=port,address=addr,
                                    users=users,user_limit=user_limit,total_games=total_games,waiting=len(games),
                                    players=players,limit=limit,version=version[0]+"."+version[1:],
                                    details=details,transport=transport,url=link+"/game/"+str(ident)+("/udp" if transport=="UDP" else "")))
        return dict(servers=servers,games=waiting)

    def setup(self):
        self.request.settimeout(8)
        super().setup()

    def log_request(self, code="-", size="-"):
        if self.log_settings["http"]:
            path = getattr(self, "path", "").partition("?")[0]
            known = ("/", "/servers", "/games", "/both", "/heartbeat", "/api/v1", "/api/v1/servers", "/api/v1/games")
            peer = " from "+self.client_address[0] if self.log_settings["include_ip"] else ""
            method = self.command if self.command in ("GET", "POST", "HEAD") else "(other)"
            log.info("HTTP %s %s %s%s", method, path if path in known else "(other)", code, peer)

    def log_message(self, format, *args):
        # Request bodies, query strings and raw request lines can contain credentials.
        pass

    def respond(self, code, data=b"", mime="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path != "/heartbeat":
            return self.respond(404)
        self.connection.settimeout(6)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024 * 1024:
                return self.respond(413)
            body = self.rfile.read(size)
            token, sep, payload = body.partition(b"\n")
            digest = hashlib.sha256(token).hexdigest()
            server = next((k for k, v in self.registry.items()
                           if hmac.compare_digest(digest, v["token_sha256"])), None)
            if not sep:
                return self.respond(400)
            automatic = token.startswith(b"AUTO\t")
            if automatic:
                if not self.modes["automatic"]:
                    return self.respond(403)
                _, port, name, nonce, key = token.decode("ascii").split("\t")
                port, host = int(port), self.client_address[0]
                if not 1 <= port <= 65535 or not name.isprintable() or not 1 <= len(name) <= 60 or not all(re.fullmatch("[0-9a-f]{32}", x) for x in (nonce,key)):
                    return self.respond(400)
                server = (host,port)
            elif server is None:
                return self.respond(403)
            else:
                name = server
                host,port = self.registry[name]["host"],self.registry[name]["port"]
            lines = payload.decode("utf-8").splitlines()
            users = int(lines[0])
            if not 0 <= users <= 4096 or len(lines)-1 > users:
                raise ValueError()
            games = {}
            for line in lines[1:]:
                fields=line.split("\t")
                ident, count, limit, version, transport, game_name = fields[:6]
                details=fields[6:]
                if len(details)>24 or any(not d.isprintable() or len(d)>160 for d in details):
                    raise ValueError()
                ident, count, limit = int(ident), int(count), int(limit)
                if (ident in games or not 0 <= ident < 2**32 or not 0 < count < limit <= 5
                        or not re.fullmatch(r"[0-9]{3}[nN]?", version)
                        or transport not in ("ANY", "UDP", "TCP") or not 0 < len(game_name) <= 127
                        or not game_name.isprintable()):
                    raise ValueError()
                games[ident] = (game_name, count, limit, version, transport, details)
            if sum(g[1] for g in games.values()) > users:
                raise ValueError()
            user_limit, total_games = None, None
            stats = self.headers.get("X-ZBattle-Stats")
            if stats is not None:
                user_limit, total_games = map(int, stats.split())
                if not max(1, users) <= user_limit <= 4096 or not len(games) <= total_games <= 4096:
                    raise ValueError()
        except (ValueError, IndexError, OSError):
            return self.respond(400)
        if automatic:
            if not self.probes.acquire(False):
                return self.respond(503)
            try:
                with socket.create_connection((host, port), 2) as probe:
                    probe.settimeout(2)
                    probe.sendall(("ZB2?"+nonce+"\n").encode("ascii"))
                    with probe.makefile("rb") as f:
                        if not hmac.compare_digest(f.read(32), key.encode("ascii")):
                            return self.respond(403)
            except OSError:
                return self.respond(403)
            finally:
                self.probes.release()
        with self.lock:
            self.snapshots[server] = (time.monotonic(), users, games, name, host, port, user_limit, total_games)
        self.respond(204)

    def do_GET(self):
        if self.path in ("/api/v1", "/api/v1/servers", "/api/v1/games") and self.modes["api"]:
            data = self.listing()
            if self.path != "/api/v1":
                data = data[self.path.rsplit("/",1)[1]]
            return self.respond(200,json.dumps(data).encode(),"application/json; charset=utf-8")
        view = self.web_default if self.path == "/" else self.path[1:]
        if view not in self.web_pages or not self.modes["web"]:
            return self.respond(404)
        data = self.listing()
        escape = html.escape
        labels = {key: escape(value) for key, value in self.web_text.items()}
        servers = ['<tr><td><a href="{}">{}</a><td>{}<td>{}<td>{}'.format(
            escape(s["url"]),escape(s["name"]),escape(s["address"]),
            "{users}/{user_limit}".format(**s) if s["user_limit"] is not None else s["users"],
            s["total_games"] if s["total_games"] is not None else "—") for s in data["servers"]]
        waiting = ['<tr><td><a href="{}">{}</a><td>{}<td>{}<td>{}/{}<td>{}<td>{}'.format(
            escape(g["url"]),escape(g["name"]),escape(g["server"]),escape(g["address"]),
            g["players"],g["limit"],g["version"],g["transport"]) for g in data["games"]]
        def table(title, headings, rows, empty):
            if rows:
                cells = "".join('<th scope="col">'+labels[h] for h in headings)
                content = "<table><thead><tr>"+cells+"</thead><tbody>"+"".join(rows)+"</tbody></table>"
            else:
                content = "<p>"+labels[empty]+"</p>"
            return "<section><h2>"+labels[title]+"</h2>"+content+"</section>"

        body = ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>{title}</title>'
                '<style>'
                'body{{font:16px Inter,system-ui,sans-serif;background:#111a28;color:#e9eff8;max-width:68rem;margin:4rem auto;padding:0 1rem}}'
                'h1,h2{{font-weight:600}}section{{margin:2.5rem 0;overflow:auto}}'
                'table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:.65rem;border-bottom:1px solid #37465a}}'
                'a{{color:#86d9ff}}nav a{{margin-right:1em}}'
                '.notice{{background:#1b293b;border:1px solid #37465a;border-radius:.5rem;padding:1rem 1.25rem}}'
                '.notice h2{{font-size:1.125rem;margin:0}}.notice p{{line-height:1.5}}'
                '.notice ul{{display:flex;flex-wrap:wrap;gap:.5rem 1.25rem;list-style:none;padding:0}}'
                '.notice :last-child{{margin-bottom:0}}.notice :first-child{{margin-top:0}}'
                '</style>'
                '<h1>{heading}</h1>').format(**labels)
        if len(self.web_pages) > 1:
            body += '<nav>'+''.join('<a href="{}"{}>{}</a>'.format(
                path, ' aria-current="page"' if name == view else "", labels["nav_"+name])
                for name, path in self.web_pages.items())+'</nav>'
        title, paragraphs, links = self.web_notice
        if title or paragraphs or links:
            body += '<section class="notice">'
            if title:
                body += '<h2>'+escape(title)+'</h2>'
            body += ''.join('<p>'+escape(p)+'</p>' for p in paragraphs)
            if links:
                body += '<ul>'+''.join('<li><a href="{}">{}</a></li>'.format(escape(link["url"]), escape(link["label"])) for link in links)+'</ul>'
            body += '</section>'
        if view in ("servers", "both"):
            body += table("servers_heading", ["server", "endpoint", "users", "total_games"], servers, "empty_servers")
        if view in ("games", "both"):
            body += table("games_heading", ["game", "server", "endpoint", "players", "version", "transport"], waiting, "empty_games")
        self.respond(200, body.encode(), "text/html; charset=utf-8")


class HTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        if self.RequestHandlerClass.log_settings["http"]:
            log.error("HTTP request handler failed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("registry", nargs="?", help="JSON file of approved server endpoints and SHA-256 token digests")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--config", help="ZBattle II JSON configuration")
    args = parser.parse_args()
    try:
        config = json.loads(Path(args.config).read_text(encoding="utf-8")) if args.config else {}
        if not isinstance(config, dict):
            raise ValueError("configuration must be an object")
        Directory.web_text = text_options("web_text", config.get("web_text", {}), WEB_TEXT)
        Directory.classic_text = text_options("classic_text", config.get("classic_text", {}), CLASSIC_TEXT, classic=True)
        Directory.web_notice = notice_options(config.get("web_notice", {}))
        Directory.web_pages, Directory.web_default = page_options(config.get("web_pages", {}), config.get("web", True))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    for key in config:
        if key not in set(Directory.modes) | {"netplay_host","netplay_port","web_text","classic_text","web_notice","web_pages","logging"}:
            parser.error("unknown option "+key)
    for key in Directory.modes:
        if key in config:
            if type(config[key]) is not bool:
                parser.error(key+" requires true or false")
            Directory.modes[key] = config[key]
    Directory.registry = load_registry(args.registry) if args.registry else {}
    try:
        Directory.log_settings = configure_logging(config.get("logging", {}), args.config)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    http_class = HTTPServer
    if ":" in args.host:
        http_class = type("HTTP6", (HTTPServer,), {"address_family": socket.AF_INET6})
    with http_class((args.host, args.port), Directory) as server:
        from native import listen
        listeners = listen(Directory, config.get("netplay_host",args.host),config.get("netplay_port",7846))
        url = "http://{}:{}".format("["+args.host+"]" if ":" in args.host else args.host,server.server_address[1])
        print("ZBattle II listening at "+url, flush=True)
        log.info("ZBattle II listening at %s", url)
        if listeners:
            print("Netplay port {}".format(listeners[0].server_address[1]), flush=True)
            log.info("Native directory port %s", listeners[0].server_address[1])
        try:
            server.serve_forever()
        finally:
            for listener in listeners:
                listener.shutdown()
                listener.server_close()


if __name__ == "__main__":
    main()
