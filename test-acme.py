"""Exercise the Rust ACME client against a local HTTPS CA and HTTP-01 validator."""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
from threading import Event, Thread
import time
from urllib.error import HTTPError
from urllib.request import urlopen

from test_support import directory_binary

DOMAIN = "directory.example.test"


def b64(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def der_int(value):
    value = value.lstrip(b"\0") or b"\0"
    if value[0] & 128:
        value = b"\0" + value
    return bytes([2, len(value)]) + value


class Fixture:
    def __init__(self, openssl, folder, challenge_port, shared, renew):
        self.openssl = openssl
        self.folder = folder
        self.challenge_port = challenge_port
        self.shared = shared
        self.renew = renew
        self.order_count = 0
        self.nonce_count = 0
        self.nonces = set()
        self.jwk = None
        self.rejected_nonce = False
        self.orders = {}
        self.release_renewal = Event()
        self.run("req", "-x509", "-nodes", "-days", "1", "-newkey", "rsa:2048",
                 "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                 "-addext", "basicConstraints=critical,CA:FALSE",
                 "-keyout", "tls.key", "-out", "tls.pem")
        self.run("req", "-x509", "-nodes", "-days", "180", "-newkey", "rsa:2048",
                 "-subj", "/CN=Local ACME Test CA", "-addext", "basicConstraints=critical,CA:TRUE",
                 "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                 "-addext", "subjectKeyIdentifier=hash",
                 "-keyout", "ca.key", "-out", "ca.pem")
        (folder / "index.txt").touch()
        (folder / "serial").write_text("01\n")
        (folder / "ca.cnf").write_text(
            "[ca]\ndefault_ca=local\n[local]\ncertificate=ca.pem\nprivate_key=ca.key\n"
            "database=index.txt\nserial=serial\nnew_certs_dir=.\ndefault_md=sha256\n"
            "policy=leaf\ncopy_extensions=copy\nunique_subject=no\nx509_extensions=server\n"
            "[leaf]\ncommonName=supplied\n"
            "[server]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
            "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")

    def run(self, *args):
        result = subprocess.run([self.openssl, *args], cwd=self.folder, capture_output=True, timeout=10)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        return result.stdout

    def nonce(self):
        self.nonce_count += 1
        nonce = b64(f"replay-{self.nonce_count}".encode())
        self.nonces.add(nonce)
        return nonce

    def authenticate(self, request, endpoint):
        protected = json.loads(decode(request["protected"]))
        assert protected["alg"] == "ES256" and protected["url"] == self.url + endpoint
        self.nonces.remove(protected["nonce"])
        if endpoint == "/account":
            assert "kid" not in protected
            jwk = protected["jwk"]
            assert set(jwk) == {"crv", "kty", "x", "y"}
            assert jwk["crv"] == "P-256" and jwk["kty"] == "EC"
            assert self.jwk is None or self.jwk == jwk
            self.jwk = jwk
        else:
            assert protected["kid"] == self.url + "/accounts/1" and "jwk" not in protected
            jwk = self.jwk
        prefix = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004")
        (self.folder / "public.der").write_bytes(prefix + decode(jwk["x"]) + decode(jwk["y"]))
        signature = decode(request["signature"])
        assert len(signature) == 64
        components = der_int(signature[:32]) + der_int(signature[32:])
        (self.folder / "signature.der").write_bytes(bytes([48, len(components)]) + components)
        (self.folder / "signed").write_text(request["protected"] + "." + request["payload"])
        self.run("dgst", "-sha256", "-keyform", "DER", "-verify", "public.der",
                 "-signature", "signature.der", "signed")
        return decode(request["payload"])

    def validate_challenge(self, order):
        def fetch(path):
            return urlopen(f"http://127.0.0.1:{self.challenge_port}{path}", timeout=4)
        token = b64(f"challenge-token-for-order-{order}".encode())
        thumbprint = b64(hashlib.sha256(json.dumps(self.jwk, sort_keys=True, separators=(",", ":")).encode()).digest())
        with fetch("/.well-known/acme-challenge/" + token) as response:
            assert response.read() == f"{token}.{thumbprint}".encode()
        try:
            with fetch("/.well-known/acme-challenge/unused"):
                raise AssertionError("served an inactive token")
        except HTTPError as error:
            assert error.code == 404
        try:
            with fetch("/api/v1") as response:
                assert self.shared and json.load(response) == {"servers": [], "games": []}
        except HTTPError as error:
            assert not self.shared and error.code == 404

    def sign(self, order, request):
        (self.folder / "csr.der").write_bytes(decode(request["csr"]))
        csr = self.run("req", "-verify", "-inform", "DER", "-in", "csr.der", "-text", "-noout")
        assert b"DNS:" + DOMAIN.encode() in csr
        self.run("req", "-inform", "DER", "-in", "csr.der", "-out", "csr.pem")
        dates = []
        if self.renew and order == 1:
            now = datetime.now(timezone.utc)
            stamp = "%Y%m%d%H%M%SZ"
            dates = ["-startdate", (now - timedelta(days=6)).strftime(stamp),
                     "-enddate", (now + timedelta(days=1)).strftime(stamp)]
        if self.renew and order == 2:
            assert self.release_renewal.wait(15), "test did not allow renewal to finish"
        self.run("ca", "-batch", "-config", "ca.cnf", "-days", "90", "-notext",
                 "-in", "csr.pem", "-out", "leaf.pem", *dates)
        return (self.folder / "leaf.pem").read_bytes() + (self.folder / "ca.pem").read_bytes()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def send(self, status, body=b"", location=None):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        self.send_response(status)
        if self.path != "/directory":
            self.send_header("Replay-Nonce", self.server.fixture.nonce())
        if location:
            self.send_header("Location", location)
        self.send_header("Connection", "close")
        self.send_header("Retry-After", "1")
        if self.path == "/directory":
            # Exercise a response framed as chunks.
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n")
        else:
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

    def do_GET(self):
        url = self.server.fixture.url
        assert self.path == "/directory"
        self.send(200, {"newNonce": url + "/nonce", "newAccount": url + "/account", "newOrder": url + "/order"})

    def do_HEAD(self):
        assert self.path == "/nonce"
        self.send(200)

    def do_POST(self):
        ca = self.server.fixture
        assert self.headers["Content-Type"] == "application/jose+json"
        payload = ca.authenticate(json.loads(self.rfile.read(int(self.headers["Content-Length"]))), self.path)
        if self.path == "/account":
            if not ca.rejected_nonce:
                ca.rejected_nonce = True
                return self.send(400, {"type": "urn:ietf:params:acme:error:badNonce"})
            account = json.loads(payload)
            assert account == {"termsOfServiceAgreed": True, "contact": ["mailto:test@example.test"]}
            return self.send(200 if ca.order_count else 201, {"status": "valid"}, ca.url + "/accounts/1")
        if self.path == "/order":
            assert json.loads(payload) == {"identifiers": [{"type": "dns", "value": DOMAIN}]}
            ca.order_count += 1
            order = ca.order_count
            ca.orders[order] = {"status": "pending", "authorizations": [f"{ca.url}/auth/{order}"],
                                "finalize": f"{ca.url}/finalize/{order}"}
            return self.send(201, ca.orders[order], f"{ca.url}/order/{order}")
        _, route, number = self.path.split("/")
        order = int(number)
        state = ca.orders[order]
        if route == "auth":
            assert payload == b""
            status = "pending" if state["status"] == "pending" else "valid"
            self.send(200, {"status": status, "identifier": {"type": "dns", "value": DOMAIN},
                            "challenges": [{"type": "http-01", "status": status,
                                            "url": f"{ca.url}/challenge/{order}",
                                            "token": b64(f"challenge-token-for-order-{order}".encode())}]})
        elif route == "challenge":
            assert payload == b"{}"
            ca.validate_challenge(order)
            state["status"] = "ready"
            self.send(200, {"status": "processing"})
        elif route == "order":
            assert payload == b""
            self.send(200, {k: v for k, v in state.items() if k != "pem"})
        elif route == "finalize":
            assert state["status"] == "ready"
            state["pem"] = ca.sign(order, json.loads(payload))
            state.update(status="valid", certificate=f"{ca.url}/certificate/{order}")
            self.send(200, {"status": "processing"})
        else:
            assert route == "certificate" and payload == b""
            self.send(200, state["pem"])


@contextmanager
def service(exe, config, port, env):
    with subprocess.Popen([exe, "--config", config, "--port", str(port)], env=env,
                          stdout=subprocess.PIPE, text=True) as process:
        try:
            line = process.stdout.readline()
            if line.startswith("ZBattle II listening at http://"):
                line = process.stdout.readline()
            assert line.startswith("ZBattle II listening at https://"), line
            yield int(line.rsplit(":", 1)[1])
        finally:
            process.terminate()


def certificate(port, context):
    with socket.create_connection(("127.0.0.1", port), timeout=3) as conn:
        with context.wrap_socket(conn, server_hostname=DOMAIN) as tls:
            return int(tls.getpeercert()["serialNumber"], 16)


def exercise(exe, openssl, folder, shared, renew):
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        challenge = spare.getsockname()[1]
    ca = Fixture(openssl, folder, challenge, shared, renew)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.fixture = ca
        ca.url = f"https://localhost:{server.server_port}"
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / "tls.pem", folder / "tls.key")
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            settings = {"http": shared, "zsnes": False, "virtuanes": False,
                        "https": {"port": 0, "acme": {"domain": DOMAIN, "email": "test@example.test",
                                  "accept_terms": True, "directory": ca.url + "/directory",
                                  "state_dir": "acme", "http_port": challenge}}}
            config = folder / "config.json"
            config.write_text(json.dumps(settings))
            env = dict(os.environ, SSL_CERT_FILE=str(folder / "tls.pem"))
            trust = ssl.create_default_context(cafile=str(folder / "ca.pem"))
            with service(exe, config, challenge, env) as port:
                assert certificate(port, trust) == 1
                if renew:
                    ca.release_renewal.set()
                    deadline = time.monotonic() + 60
                    while certificate(port, trust) != 2:
                        assert time.monotonic() < deadline, "renewed certificate was not loaded"
                        time.sleep(.5)
                if not shared:
                    with socket.socket() as conn:
                        conn.settimeout(1)
                        assert conn.connect_ex(("127.0.0.1", challenge)) != 0
            orders = ca.order_count
            assert orders == (2 if renew else 1)
            with service(exe, config, challenge, env) as port:
                assert certificate(port, trust) == orders
            assert ca.order_count == orders, "restart issued an extra certificate"
        finally:
            ca.release_renewal.set()
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl", default="openssl")
    parser.add_argument("--directory", type=Path, default=directory_binary())
    args = parser.parse_args()
    for shared, renew in [(False, True), (True, False)]:
        with tempfile.TemporaryDirectory() as folder:
            exercise(args.directory.resolve(), args.openssl, Path(folder), shared, renew)
    print("Verified ACME signatures, nonce retry, HTTP-01 on both listeners, live renewal, and certificate reuse.")
