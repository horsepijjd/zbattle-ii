"""Automatic endpoint verification, JSON API, native TCP and reliable UDP directory."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from contextlib import ExitStack
from test_support import directory_binary

base=Path(__file__).resolve().parent
server_dir=base.parent/"zlinker-rs"
def until(s,marker):
    data=bytearray()
    while marker not in data:
        chunk=s.recv(4096)
        if not chunk: raise AssertionError("connection closed before "+repr(marker))
        data.extend(chunk)
    return bytes(data)


def exchange(sock, seq, payload, marker):
    sock.send(bytes([1, seq])+payload)
    out = bytearray()
    while marker not in out:
        data = sock.recv(2048)
        if data[0] == 1:
            sock.send(bytes([2, data[1]]))
            out.extend(data[2:])
    return out


def mixed_clients_keep_their_native_lists(start, folder, url, port):
    with socket.socket() as callback, socket.create_connection(("127.0.0.1", port), 3) as publisher:
        callback.bind(("127.0.0.1", 0))
        callback.listen()
        callback.settimeout(3)
        game_port = callback.getsockname()[1]
        publisher.sendall(b"HOST4\t" + str(game_port).encode() + b"\t3\t")
        publisher.sendall(b"NES FIXTURE".hex().encode() + b"\t" + b"NES HOST".hex().encode() + b"\n")
        challenge = until(publisher, b"\n")
        assert challenge.startswith(b"VERIFY\t")
        conn, _ = callback.accept()
        with conn:
            assert until(conn, b"\n") == b"VNPROBE\n"
            conn.sendall(challenge.replace(b"VERIFY", b"VNPROOF", 1))
        assert until(publisher, b"\n") == b"OK\n"
        publisher.sendall(b"COUNT\t2\n")
        assert until(publisher, b"\n") == b"OK\n"
        with socket.create_connection(("127.0.0.1", port), 3) as browser:
            browser.sendall(b"LIST3\n")
            rows = until(browser, b"END\n")
            assert rows.startswith(f"GAME\t127.0.0.1:{game_port}\t2\t3\t".encode())
            assert rows.count(b"GAME\t") == 1
        with socket.create_connection(("127.0.0.1", port), 3) as browser:
            browser.sendall(b"ID\xde138n\x01F")
            until(browser, b"\x38E\0")
            browser.sendall(b"\2>WAITING\0")
            rows = until(browser, b"\x38E\0")
            assert b"GAME 0" in rows and b"NES FIXTURE" not in rows
        with ExitStack() as fceuxk:
            fceuxk_rows = fceuxk_games_are_separate(fceuxk, port, game_port)
            games = json.load(urlopen(url + "/api/v1/games", timeout=3))
            assert {game["platform"] for game in games} == {"zsnes", "virtuanes", "fceuxk"}
            listed = {game["port"]: game for game in games if game["platform"] == "fceuxk"}
            assert len(listed) == 2, games
            udp = fceuxk.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            udp.bind(("127.0.0.1", 0))
            udp.settimeout(3)
            snes_port = udp.getsockname()[1]
            publisher = fceuxk.enter_context(socket.create_connection(("127.0.0.1", port), 3))
            publisher.sendall(fceuxk_host(snes_port, "udp", version="0.3").replace(b"FKHOST1", b"S9HOST1"))
            verb, proof, cookie = until(publisher, b"\n").split()
            assert verb == b"VERIFY"
            probe, addr = udp.recvfrom(64)
            assert probe == b"S9PROBE1\t" + cookie + b"\n"
            udp.sendto(b"S9PROOF1\t" + proof + b"\n", addr)
            assert until(publisher, b"\n") == b"OK\n"
            for word, count in ((b"S9LIST1", 1), (b"FKLIST1", 2)):
                with socket.create_connection(("127.0.0.1", port), 3) as browser:
                    rows = until_after_send(browser, word + b"\n", b"END\n")
                    assert rows.count(b"GAME\t") == count
                    assert (b"\t0.3\t" in rows) == (word == b"S9LIST1")
            snes, = [g for g in json.load(urlopen(url + "/api/v1/games", timeout=3)) if g["platform"] == "snes9xpp"]
            assert snes["version"] == "Snes9x++ 0.3"
            assert snes["url"] == f"snes9xpp://127.0.0.1:{snes_port}?transport=udp"
            assert snes["url"].encode() in urlopen(url + "/games", timeout=3).read()
            for fk_port, transport in fceuxk_rows:
                game = listed[fk_port]
                suffix = "?transport=udp" if transport == "udp" else ""
                assert game["url"] == f"fceuxk://127.0.0.1:{fk_port}{suffix}", game
                assert game["version"] == "FCEUXK 0.1" and game["encryption"] == "None", game
                assert game["transport"] == transport.upper() and game["name"] == "FK FIXTURE", game
            page = urlopen(url + "/games", timeout=3).read()
            assert f'virtuanes://127.0.0.1:{game_port}'.encode() in page and b">Refresh</a>" in page
            assert all(f'fceuxk://127.0.0.1:{fk_port}'.encode() in page for fk_port, _ in fceuxk_rows)
            assert b"<td>FCEUXK 0.1<td>" in page
            with socket.create_connection(("127.0.0.1", port), 3) as browser:
                browser.sendall(b"ID\xde138n\x01F")
                until(browser, b"\x38E\0")
                browser.sendall(b"\2>WAITING\0")
                assert b"FK FIXTURE" not in until(browser, b"\x38E\0")

    for disabled in ("zsnes", "virtuanes", "fceuxk", "snes9xpp"):
        config = folder / f"no-{disabled}.json"
        config.write_text(json.dumps({"netplay_port": 0, disabled: False}))
        server = start(["--port", "0", "--config", str(config)])
        server.stdout.readline()
        native = int(server.stdout.readline().split()[-1])
        for verb, refused in ((b"LIST3\n", "virtuanes"), (b"FKLIST1\n", "fceuxk"), (b"S9LIST1\n", "snes9xpp")):
            with socket.create_connection(("127.0.0.1", native), 3) as browser:
                reply = b"ERR\n" if disabled == refused else b"END\n"
                assert until_after_send(browser, verb, reply) == reply, (disabled, verb)


def fceuxk_host(game_port, transport="tcp", limit=4, encryption=0, force=0, fingerprint="-", version="0.1"):
    return (f"FKHOST1\t{game_port}\t{limit}\t{transport}\t{encryption}\t{force}\t{fingerprint}\t{version}\t"
            f"{b'FK FIXTURE'.hex()}\t{b'FK HOST'.hex()}\n").encode()


def fceuxk_games_are_separate(stack, port, virtua_port):
    """Lists an FCEUXK TCP and UDP game next to the VirtuaNES-K game and checks the native lists."""
    def request(line, reply):
        with socket.create_connection(("127.0.0.1", port), 3) as conn:
            return until_after_send(conn, line, reply)

    for refused in (fceuxk_host(9000, limit=5), fceuxk_host(9000, transport="sctp"), fceuxk_host(80),
                    fceuxk_host(9000, encryption=1), fceuxk_host(9000, fingerprint="ab" * 32),
                    fceuxk_host(9000, version="0.1 beta"), b"FKHOST1\t9000\t2\ttcp\n"):
        assert request(refused, b"\n") == b"ERR\n", refused
    assert request(b"FKHOST2\t9000\n", b"\n") == b"ERR_VERSION\n"
    assert request(b"FKLIST2\n", b"\n") == b"ERR_VERSION\n"

    # Each platform's host answers only its own port check.
    for platform, answer in (("fceuxk", b"VNPROOF"), ("virtuanes", b"FKPROOF1")):
        with socket.socket() as callback, socket.create_connection(("127.0.0.1", port), 3) as publisher:
            callback.bind(("127.0.0.1", 0))
            callback.listen()
            callback.settimeout(3)
            wrong_port = callback.getsockname()[1]
            if platform == "fceuxk":
                line = fceuxk_host(wrong_port)
            else:
                line = b"HOST4\t%d\t2\t%s\t%s\n" % (wrong_port, b"WRONG".hex().encode(), b"HOST".hex().encode())
            publisher.sendall(line)
            proof = until(publisher, b"\n").split(b"\t")[1].strip()
            conn, _ = callback.accept()
            with conn:
                assert until(conn, b"\n") == (b"FKPROBE1\n" if platform == "fceuxk" else b"VNPROBE\n")
                conn.sendall(answer + b"\t" + proof + b"\n")
            assert until(publisher, b"\n") == b"ERR_PORT\n", line

    rows = []
    listener = stack.enter_context(socket.socket())
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(3)
    tcp_port = listener.getsockname()[1]
    publisher = stack.enter_context(socket.create_connection(("127.0.0.1", port), 3))
    publisher.sendall(fceuxk_host(tcp_port, limit=3))
    verify = until(publisher, b"\n")
    assert verify.startswith(b"VERIFY\t") and len(verify) == 40, verify
    conn, _ = listener.accept()
    with conn:
        assert until(conn, b"\n") == b"FKPROBE1\n"
        conn.sendall(verify.replace(b"VERIFY", b"FKPROOF1", 1))
    assert until(publisher, b"\n") == b"OK\n"
    publisher.sendall(b"COUNT\t2\n")
    assert until(publisher, b"\n") == b"OK\n"
    publisher.sendall(b"COUNT\t4\n")
    assert until(publisher, b"\n") == b"ERR\n"
    deadline = time.monotonic() + 3
    while f"127.0.0.1:{tcp_port}\t".encode() in request(b"FKLIST1\n", b"END\n"):
        assert time.monotonic() < deadline, "a refused COUNT kept the game listed"
        time.sleep(.05)
    publisher = stack.enter_context(socket.create_connection(("127.0.0.1", port), 3))
    publisher.sendall(fceuxk_host(tcp_port, limit=3))
    proof = until(publisher, b"\n").split(b"\t")[1].strip()
    conn, _ = listener.accept()
    with conn:
        assert until(conn, b"\n") == b"FKPROBE1\n"
        conn.sendall(b"FKPROOF1\t" + proof + b"\n")
    assert until(publisher, b"\n") == b"OK\n"
    rows.append((tcp_port, "tcp"))

    game = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    game.bind(("127.0.0.1", 0))
    game.settimeout(3)
    udp_port = game.getsockname()[1]
    publisher = stack.enter_context(socket.create_connection(("127.0.0.1", port), 3))
    publisher.sendall(fceuxk_host(udp_port, transport="udp", limit=2))
    verb, proof, cookie = until(publisher, b"\n").split()
    assert verb == b"VERIFY" and len(proof) == len(cookie) == 32 and proof != cookie
    probe, callback = game.recvfrom(64)
    assert probe == b"FKPROBE1\t" + cookie + b"\n"
    game.sendto(b"FKPROOF1\t" + proof + b"\n", callback)
    assert until(publisher, b"\n") == b"OK\n"
    rows.append((udp_port, "udp"))

    title, nick = b"FK FIXTURE".hex(), b"FK HOST".hex()
    expected = sorted([
        f"GAME\t127.0.0.1:{tcp_port}\t1\t3\ttcp\t0\t0\t-\t0.1\t{title}\t{nick}",
        f"GAME\t127.0.0.1:{udp_port}\t1\t2\tudp\t0\t0\t-\t0.1\t{title}\t{nick}",
    ])
    listing = request(b"FKLIST1\n", b"END\n").decode().splitlines()
    assert listing == expected + ["END"], listing
    for verb in (b"LIST2\n", b"LIST3\n", b"LISTUDP\n"):
        listing = request(verb, b"END\n")
        assert listing.count(b"GAME\t") == 1 and f"127.0.0.1:{virtua_port}\t".encode() in listing, (verb, listing)
    return rows


def until_after_send(sock, request, marker):
    sock.sendall(request)
    return until(sock, marker)


def custom_text(start, directory):
    config = directory/"custom.json"
    config.write_text(json.dumps(dict(
        netplay_port=0,
        enhanced=False,
        web_text=dict(title="Community <Directory>", heading="Play & Chat", nav_servers="Hosts",
                      empty_servers="No hosts yet", games_heading="Find a match", game="Room"),
        web_notice=dict(title="News <today>", paragraphs=["Café & chat <b>tonight</b>"], links=[
            dict(label="Rules & FAQ", url="https://example.org/rules?a=1&b=2"),
            dict(label="All games", url="/games"),
        ]),
        classic_text=dict(greeting="WELCOME FRIENDS", servers_heading="ACTIVE HOSTS",
                          games_heading="OPEN ROOMS", empty="NOTHING AVAILABLE",
                          more="MORE ROOMS", end="PRESS R TO REFRESH", disabled="INTERFACE DISABLED"),
    )), encoding="utf-8")
    process = start(["--port", "0", "--config", str(config)])
    url = process.stdout.readline().decode().split()[-1]
    address = ("127.0.0.1", int(process.stdout.readline().split()[-1]))
    page = urlopen(url, timeout=3).read().decode()
    assert all(fragment in page for fragment in (
        "<title>Community &lt;Directory&gt;</title>", "<h1>Play &amp; Chat</h1>",
        '<a href="/servers">Hosts</a>', "<h2>Find a match</h2>", "<p>No hosts yet</p>",
        "<h2>News &lt;today&gt;</h2>", "Café &amp; chat &lt;b&gt;tonight&lt;/b&gt;",
        '<a href="https://example.org/rules?a=1&amp;b=2">Rules &amp; FAQ</a>',
    ))
    assert "<b>tonight</b>" not in page
    greeting = b"ID\xde136 \x01\x01"
    end = b"PRESS R TO REFRESH\0"
    with socket.create_connection(address, 3) as sock:
        sock.sendall(greeting)
        page = until(sock, end)
        assert all(label in page for label in (b"WELCOME FRIENDS", b"ACTIVE HOSTS", b"NOTHING AVAILABLE"))
    fixture_publisher(url)
    page = urlopen(url+"/games", timeout=3).read().decode()
    assert '<th scope="col">Room' in page and "GAME 2" in page and "No hosts yet" not in page
    assert len(json.load(urlopen(url+"/api/v1/games", timeout=3))) == 3
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(address)
        sock.settimeout(3)
        exchange(sock, 0, b"\1N", b"\1")
        assert b"ACTIVE HOSTS" in exchange(sock, 1, greeting, end)
        page = exchange(sock, 2, b"\2>WAITING\0", b"MORE ROOMS\0")
        assert b"OPEN ROOMS" in page and b"GAME 2" not in page
        assert b"GAME 2" in exchange(sock, 3, b"\2>MORE\0", end)
    with socket.create_connection(address, 3) as sock:
        sock.sendall(b"ID\xde138n\x01F")
        assert until(sock, b"\0") == b"!INTERFACE DISABLED\0"
    for unsafe in ("javascript:alert(1)", "//example.org", "/\\example.org", "https:///missing-host"):
        config.write_text(json.dumps(dict(web_notice=dict(links=[dict(label="Unsafe link", url=unsafe)]))))
        process = start(["--port", "0", "--config", str(config)])
        assert process.wait(timeout=3) != 0, ("accepted URL", unsafe)


def web_views(start, directory):
    paths = {"servers": "/servers", "games": "/games", "both": "/both"}
    for enabled, default in (({"servers", "games", "both"}, "games"), ({"servers", "both"}, "servers"),
                             ({"games"}, "games"), ({"both"}, "both")):
        config = directory/"views.json"
        pages = {name: name in enabled for name in paths}
        config.write_text(json.dumps(dict(web_pages=dict(pages, default=default), classic=False,
                                          enhanced=False, virtuanes=False, fceuxk=False, snes9xpp=False)))
        process = start(["--port", "0", "--config", str(config)])
        url = process.stdout.readline().decode().split()[-1]
        for path, view in [("/", default)]+[(path, name) for name, path in paths.items()]:
            try:
                page = urlopen(url+path, timeout=3).read().decode()
            except HTTPError as error:
                assert view not in enabled and error.code == 404
                continue
            assert view in enabled
            assert ("<h2>Online servers</h2>" in page) == (view in ("both", "servers"))
            assert ("<h2>Waiting games</h2>" in page) == (view in ("both", "games"))
            for name, link in paths.items():
                assert ('href="'+link+'"' in page) == (len(enabled) > 1 and name in enabled)


def logging_settings(start, directory):
    config = directory/"logging.json"
    config.write_text(json.dumps(dict(netplay_port=0, logging=dict(console=False, file="logs/directory.log",
                                include_ip=False, max_bytes=320, backup_count=2))))
    process = start(["--port", "0", "--config", str(config)])
    url = process.stdout.readline().decode().split()[-1]
    address = ("127.0.0.1", int(process.stdout.readline().split()[-1]))
    with socket.create_connection(address, 3) as sock:
        sock.sendall(b"ID\xde138n\x01F")
        until(sock, b"\x38E\0")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(address)
        sock.settimeout(3)
        exchange(sock, 0, b"\1N", b"\1")
        exchange(sock, 1, b"ID\xde136 \x01\x01", b"END. R TO REFRESH\0")
    active = directory/"logs"/"directory.log"
    text = active.read_text(encoding="utf-8")
    assert "Native TCP enhanced connected" in text and "Native UDP classic connected" in text
    try:
        urlopen(Request(url+"/heartbeat", data=b"SECRET-PUBLISHER-TOKEN\n0\n"), timeout=3)
        raise AssertionError("unregistered publisher accepted")
    except HTTPError as error:
        assert error.code == 403
    assert "HTTP POST /heartbeat 403" in active.read_text(encoding="utf-8")
    for _ in range(28):
        with urlopen(url+"/api/v1", timeout=3) as response:
            assert response.status == 200
    archives = sorted(active.parent.glob("directory.log.*"))
    assert len(archives) == 2
    text = "".join(path.read_text(encoding="utf-8") for path in archives+[active])
    assert "HTTP GET /api/v1 200" in text and " from 127.0.0.1" not in text
    assert "SECRET-PUBLISHER-TOKEN" not in text


def fixture_publisher(url):
    nonce, proof = b"b"*32, b"c"*32
    with socket.socket() as listener:
        listener.bind(("127.0.0.1",0))
        listener.listen(1)
        listener.settimeout(3)
        port=listener.getsockname()[1]

        def answer():
            peer,_=listener.accept()
            with peer, peer.makefile("rb") as input_stream:
                peer.settimeout(2)
                if input_stream.readline()==b"ZB2?"+nonce+b"\n":
                    peer.sendall(proof)

        challenge=threading.Thread(target=answer)
        challenge.start()
        try:
            header=b"AUTO\t%d\tLOCAL SNES\t%s\t%s\n3\n" % (port,nonce,proof)
            games=b"".join(b"%d\t1\t5\t138n\tANY\tGAME %d\tVERSION 1.38n\n" % (i,i) for i in range(3))
            request = Request(url+"/heartbeat", data=header+games, headers={"X-ZBattle-Stats": "24 3"})
            with urlopen(request,timeout=5) as response:
                assert response.status==204
        finally:
            challenge.join()
    return port


def run(exe, directory_exe):
    with tempfile.TemporaryDirectory() as td, ExitStack() as stack:
        def child(args):
            p=subprocess.Popen(args,cwd=td,stdout=subprocess.PIPE)
            def stop():
                p.kill();p.wait()
            stack.callback(stop)
            return p
        def start(args):
            return child([str(directory_exe.resolve()), *args])
        cfg=Path(td)/"zb.json"
        cfg.write_text(json.dumps(dict(netplay_port=0)))
        directory=start(["--port","0","--config",str(cfg)])
        url=directory.stdout.readline().decode().split()[-1]
        master=("127.0.0.1",int(directory.stdout.readline().split()[-1]))
        if exe is None:
            port=fixture_publisher(url)
        else:
            cfg=Path(td)/"server.conf"
            cfg.write_text("master_url="+url+"/heartbeat\nmaster_name=LOCAL SNES\nmax_users=24\n")
            server=child([str(exe.resolve()),"--bind","127.0.0.1:0","--config",str(cfg)])
            port=int(server.stdout.readline().split(b":")[-1].split()[0])
            for i in range(3):
                s=stack.enter_context(socket.create_connection(("127.0.0.1",port),3))
                s.sendall(b"ID\xde138n\x01FPLAYER"+str(i).encode()+b"\0\2>/CREATE GAME "+str(i).encode()+b"\0")
                until(s,b"\x38J\0")
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            report=json.load(urlopen(url+"/api/v1",timeout=3))
            if len(report["games"])==3: break
            time.sleep(.1)
        assert len(report["servers"])==1 and len(report["games"])==3,report
        assert report["servers"]==json.load(urlopen(url+"/api/v1/servers"))
        assert report["games"]==json.load(urlopen(url+"/api/v1/games"))
        endpoint="127.0.0.1:"+str(port)
        assert report["games"][2]["url"]=="zsnes://"+endpoint+"/game/2"
        assert report["servers"][0]["user_limit"] == 24 and report["servers"][0]["total_games"] == 3
        assert report["servers"][0]["waiting"] == 3 and report["games"][2]["user_limit"] == 24
        server_page = urlopen(url+"/servers", timeout=3).read().decode()
        assert "<td>3/24<td>3" in server_page and '<th scope="col">Total games' in server_page
        games_page = urlopen(url+"/games", timeout=3).read().decode()
        assert "<td>LOCAL SNES<td>"+endpoint in games_page
        # An unrelated service cannot prove the publisher's claim.
        try:
            urlopen(Request(url+"/heartbeat",data=("AUTO\t{}\tIMPOSTOR\t{}\t{}\n0\n".format(port,"a"*32,"0"*32)).encode()))
            raise AssertionError("unverified endpoint accepted")
        except HTTPError as e: assert e.code==403
        with socket.create_connection(master,3) as c:
            c.sendall(b"ID\xde136 \x01\x01")
            page = until(c,b"END. R TO REFRESH\0")
            assert b"LOCAL SNES" in page and b"USERS 3/24  GAMES 3\0" in page
            c.sendall(b"\2BOB>WAITING\0")
            page=until(c,b"MORE: SPACE THEN ENTER\0")
            assert b"GAME 0" in page and b"GAME 2" not in page and b"\r\n"*12 in page
            c.sendall(b"\2BOB>\0")
            assert b"GAME 2" in until(c,b"END. R TO REFRESH\0")
            c.sendall(b"\2BOB>R\0")
            assert b"GAME 0" in until(c,b"MORE: SPACE THEN ENTER\0")
            c.sendall(b"\2BOB>SERVERS\0")
            assert b"LOCAL SNES" in until(c,b"END. R TO REFRESH\0")
        with socket.create_connection(master,3) as c:
            c.sendall(b"ID\xde138n\x01F")
            page = until(c,b"\x38E\0")
            assert b"BZBATTLE\0" in page and b"\t3\t3\t"+endpoint.encode()+b"\t24/3\0" in page
            c.sendall(b"\2>DETAIL 0\0")
            server_details=until(c,b"\x38d\0")
            assert all(field in server_details for field in (b":SERVER LOCAL SNES\0",b":ADDRESS "+endpoint.encode()+b"\0",b":USERS 3/24\0",b":TOTAL GAMES 3\0"))
            c.sendall(b"\2>WAITING\0");assert b"GAME 2" in until(c,b"\x38E\0")
            c.sendall(b"\2>DETAIL 2\0")
            game_details=until(c,b"\x38d\0")
            assert all(field in game_details for field in (b":SERVER LOCAL SNES\0",b":USERS 3/24\0",b":TOTAL GAMES 3\0",b":GAME #2 GAME 2\0",b":VERSION 1.38n\0"))
            c.sendall(b"\2>/PICK 2\0")
            assert report["games"][2]["url"].encode() in until(c,b"\0")
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as c:
            c.connect(master);c.settimeout(3)
            exchange(c,0,b"\1N",b"\1")
            assert b"LOCAL SNES" in exchange(c,1,b"ID\xde138n\x01F",b"\x38E\0")
            assert b"GAME 2" in exchange(c,2,b"\2>WAITING\0",b"\x38E\0")
            c.send(b"\x18N")
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as c:
            c.connect(master);c.settimeout(3)
            exchange(c,0,b"\1N",b"\1")
            assert b"LOCAL SNES" in exchange(c,1,b"ID\xde136 \x01\x01",b"END. R TO REFRESH\0")
            assert b"GAME 0" in exchange(c,2,b"\2BOB>WAITING\0",b"MORE: SPACE THEN ENTER\0")
            assert b"GAME 2" in exchange(c,3,b"\2BOB> \0",b"END. R TO REFRESH\0")
            c.send(b"\x18N")
        restricted=Path(td)/"restricted.json"
        restricted.write_text(json.dumps(dict(netplay_port=0, web=False, api=False,
                                              enhanced=False, udp=False, automatic=False)))
        tcp_only=start(["--port","0","--config",str(restricted)])
        restricted_url=tcp_only.stdout.readline().decode().split()[-1]
        restricted_port=int(tcp_only.stdout.readline().split()[-1])
        for path in ("/","/api/v1"):
            try:
                urlopen(restricted_url+path,timeout=3)
                raise AssertionError("disabled HTTP interface accepted")
            except HTTPError as error:
                assert error.code==404
        with socket.create_connection(("127.0.0.1",restricted_port),3) as c:
            c.sendall(b"ID\xde138n\x01F")
            assert until(c,b"\0")==b"!DIRECTORY MODE DISABLED\0"
        with socket.create_connection(("127.0.0.1",restricted_port),3) as c:
            c.sendall(b"ID\xde136 \x01\x01")
            assert b"NONE ONLINE" in until(c,b"END. R TO REFRESH\0")
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as c:
            c.sendto(b"\1\0\1N",("127.0.0.1",restricted_port))
            c.settimeout(.3)
            try:
                c.recv(256)
                raise AssertionError("disabled UDP listener responded")
            except (socket.timeout, ConnectionResetError):
                pass

        mixed_clients_keep_their_native_lists(start, Path(td), url, master[1])
        custom_text(start, Path(td))
        web_views(start, Path(td))
        logging_settings(start, Path(td))
        print("Verified registration, directory views, native TCP/UDP and configurable HTTP and native logging.")
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server",type=Path,default=server_dir/"target/release"/("zlinker-rs.exe" if os.name=="nt" else "zlinker-rs"))
    parser.add_argument("--directory",type=Path,default=directory_binary())
    parser.add_argument("--standalone",action="store_true",help="use a local fixture publisher")
    args=parser.parse_args()
    run(None if args.standalone else args.server, args.directory)
