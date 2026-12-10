use crate::directory::{Directory, Slots, MAX_BODY};
use crate::{json, logging, presentation};
use rustls::{ServerConfig, ServerConnection, StreamOwned};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{IpAddr, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, RwLock};
use std::thread;
use std::time::{Duration, Instant};

static CONNECTIONS: Slots = Slots::new(128);
const TIMEOUT: Duration = Duration::from_secs(8);
const MAX_HEADERS: usize = 16 * 1024;
pub type Tls = Arc<RwLock<Arc<ServerConfig>>>;

pub fn serve(listener: TcpListener, directory: Arc<Directory>, tls: Option<Tls>) {
    thread::spawn(move || {
        for result in listener.incoming() {
            let Ok(socket) = result else {
                continue;
            };
            let Some(slot) = CONNECTIONS.acquire() else {
                continue;
            };
            let directory = Arc::clone(&directory);
            let config = tls.as_ref().map(|tls| Arc::clone(&tls.read().unwrap()));
            thread::spawn(move || {
                let _slot = slot;
                let _ = connection(socket, &directory, config, false);
            });
        }
    });
}

pub struct ChallengeListener {
    stop: Arc<AtomicBool>,
    thread: Option<thread::JoinHandle<()>>,
}

impl ChallengeListener {
    pub fn start(host: &str, port: u16, directory: Arc<Directory>) -> io::Result<Self> {
        let listener = TcpListener::bind((host, port))?;
        listener.set_nonblocking(true)?;
        let stop = Arc::new(AtomicBool::new(false));
        let stopping = Arc::clone(&stop);
        let thread = thread::spawn(move || {
            while !stopping.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((socket, _)) => {
                        let Some(slot) = CONNECTIONS.acquire() else {
                            continue;
                        };
                        let directory = Arc::clone(&directory);
                        thread::spawn(move || {
                            let _slot = slot;
                            let _ = socket.set_nonblocking(false);
                            let _ = connection(socket, &directory, None, true);
                        });
                    }
                    Err(err) if err.kind() == io::ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(25));
                    }
                    Err(_) => break,
                }
            }
        });
        Ok(Self {
            stop,
            thread: Some(thread),
        })
    }
}

impl Drop for ChallengeListener {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

fn connection(
    socket: TcpStream,
    directory: &Directory,
    config: Option<Arc<ServerConfig>>,
    challenge_only: bool,
) -> io::Result<()> {
    let peer = socket.peer_addr()?.ip();
    let stream = TimedSocket::new(socket, TIMEOUT)?;
    if let Some(config) = config {
        let tls = ServerConnection::new(config).map_err(io::Error::other)?;
        let mut stream = StreamOwned::new(tls, stream);
        handle(&mut stream, directory, peer, challenge_only)?;
        stream.conn.send_close_notify();
        stream.flush()
    } else {
        handle(stream, directory, peer, challenge_only)
    }
}

pub struct TimedSocket {
    socket: TcpStream,
    deadline: Instant,
}

impl TimedSocket {
    pub fn new(socket: TcpStream, timeout: Duration) -> io::Result<Self> {
        socket.set_write_timeout(Some(timeout))?;
        Ok(Self {
            socket,
            deadline: Instant::now() + timeout,
        })
    }

    pub fn reset_deadline(&mut self, timeout: Duration) {
        self.deadline = Instant::now() + timeout;
    }
}

impl Read for TimedSocket {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let remaining = self.deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return Err(io::ErrorKind::TimedOut.into());
        }
        self.socket
            .set_read_timeout(Some(remaining.max(Duration::from_millis(1))))?;
        self.socket.read(buf)
    }
}

impl Write for TimedSocket {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.socket.write(buf)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.socket.flush()
    }
}

pub fn line(reader: &mut impl BufRead, limit: usize) -> io::Result<Vec<u8>> {
    let mut line = Vec::new();
    reader.take(limit as u64).read_until(b'\n', &mut line)?;
    if !line.ends_with(b"\n") {
        return Err(json::invalid("incomplete or oversized line"));
    }
    Ok(line)
}

struct Request {
    method: String,
    path: String,
    length: Option<usize>,
    stats: Option<String>,
    tls_name: Option<String>,
}

fn request(input: &mut impl BufRead) -> io::Result<Request> {
    let first = line(input, 4096)?;
    let text = std::str::from_utf8(&first).map_err(io::Error::other)?;
    let mut parts = text.trim_end_matches(['\r', '\n']).split(' ');
    let method = parts.next().unwrap_or("");
    let path = parts.next().unwrap_or("");
    if !path.starts_with('/')
        || !matches!(parts.next(), Some("HTTP/1.0" | "HTTP/1.1"))
        || parts.next().is_some()
        || path.bytes().any(|b| b.is_ascii_control())
        || method.is_empty()
        || !method.bytes().all(|b| b.is_ascii_uppercase())
    {
        return Err(json::invalid("invalid request line"));
    }
    let mut req = Request {
        method: method.into(),
        path: path.into(),
        length: None,
        stats: None,
        tls_name: None,
    };
    let mut remaining = MAX_HEADERS;
    loop {
        let header = line(input, remaining)?;
        remaining -= header.len();
        if header == b"\r\n" || header == b"\n" {
            break;
        }
        let header = header.trim_ascii_end();
        let index = header
            .iter()
            .position(|b| *b == b':')
            .ok_or_else(|| json::invalid("invalid header"))?;
        let (name, value) = (&header[..index], header[index + 1..].trim_ascii());
        if name.is_empty()
            || !name
                .iter()
                .all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^`_|~".contains(b))
            || value.iter().any(|b| b.is_ascii_control() && *b != b'\t')
        {
            return Err(json::invalid("invalid header"));
        }
        if name.eq_ignore_ascii_case(b"Transfer-Encoding") {
            return Err(json::invalid("transfer encoding is unsupported"));
        }
        if name.eq_ignore_ascii_case(b"Content-Length") {
            if req.length.is_some() || value.is_empty() || !value.iter().all(u8::is_ascii_digit) {
                return Err(json::invalid("invalid content length"));
            }
            req.length = Some(
                std::str::from_utf8(value)
                    .unwrap()
                    .parse()
                    .unwrap_or(usize::MAX),
            );
        }
        if name.eq_ignore_ascii_case(b"X-ZBattle-Stats") {
            if req.stats.is_some() {
                return Err(json::invalid("duplicate stats"));
            }
            req.stats = Some(std::str::from_utf8(value).map_err(io::Error::other)?.into());
        }
        if name.eq_ignore_ascii_case(b"X-ZLinker-TLS") {
            if req.tls_name.is_some() || value.is_empty() || value.len() > 253 {
                return Err(json::invalid("invalid ZLinker TLS name"));
            }
            req.tls_name = Some(std::str::from_utf8(value).map_err(io::Error::other)?.into());
        }
    }
    Ok(req)
}

fn handle<S: Read + Write>(
    stream: S,
    directory: &Directory,
    peer: IpAddr,
    challenge_only: bool,
) -> io::Result<()> {
    let mut stream = BufReader::new(stream);
    let req = match request(&mut stream) {
        Ok(req) => req,
        Err(err)
            if matches!(
                err.kind(),
                io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock
            ) =>
        {
            return Err(err)
        }
        Err(_) => {
            return respond(
                stream.get_mut(),
                400,
                "text/plain; charset=utf-8",
                "",
                false,
            )
        }
    };
    let (status, mime, body) = route(&req, &mut stream, directory, peer, challenge_only);
    let logging = &directory.config.logging;
    if logging.http {
        let method = match req.method.as_str() {
            "GET" | "HEAD" | "POST" => &req.method,
            _ => "(other)",
        };
        let path = match req.path.split('?').next().unwrap_or("") {
            known @ ("/" | "/servers" | "/games" | "/both" | "/heartbeat" | "/api/v1"
            | "/api/v1/servers" | "/api/v1/games") => known,
            _ => "(other)",
        };
        let source = logging::source(logging, peer);
        directory.logger.event(
            logging,
            1,
            format_args!("HTTP {method} {path} {status}{source}"),
        );
    }
    respond(stream.get_mut(), status, mime, &body, req.method == "HEAD")
}

fn route(
    req: &Request,
    input: &mut impl Read,
    directory: &Directory,
    peer: IpAddr,
    challenge_only: bool,
) -> (u16, &'static str, String) {
    let cfg = &directory.config;
    let empty = |status| (status, "text/plain; charset=utf-8", String::new());
    if challenge_only || req.path.starts_with("/.well-known/acme-challenge/") {
        if req.method == "GET" {
            let challenge = directory.challenge.lock().unwrap();
            if let Some((_, value)) = challenge.as_ref().filter(|(path, _)| path == &req.path) {
                return (200, "application/octet-stream", value.clone());
            }
        }
        return empty(404);
    }
    match req.method.as_str() {
        "POST" => {
            if req.path != "/heartbeat" || !cfg.zsnes {
                return empty(404);
            }
            let size = req.length.unwrap_or(0);
            if !(1..=MAX_BODY).contains(&size) {
                return empty(413);
            }
            let mut bytes = vec![0; size];
            if input.read_exact(&mut bytes).is_err() {
                return empty(400);
            }
            empty(
                match directory.heartbeat(peer, &bytes, req.stats.as_deref(), req.tls_name.as_deref()) {
                    Ok(()) => 204,
                    Err(code) => code,
                },
            )
        }
        "GET" | "HEAD" => {
            if cfg.api
                && matches!(
                    req.path.as_str(),
                    "/api/v1" | "/api/v1/servers" | "/api/v1/games"
                )
            {
                let data = directory.listing(req.path != "/api/v1/servers");
                return (
                    200,
                    "application/json; charset=utf-8",
                    presentation::api(&data, &req.path),
                );
            }
            let view = if req.path == "/" {
                &cfg.default_view
            } else {
                &req.path[1..]
            };
            if cfg.web && cfg.views.iter().any(|p| p == view) {
                let data = directory.listing(view != "servers");
                return (
                    200,
                    "text/html; charset=utf-8",
                    presentation::page(cfg, view, &data),
                );
            }
            empty(404)
        }
        _ => empty(501),
    }
}

fn respond(
    out: &mut impl Write,
    status: u16,
    mime: &str,
    body: &str,
    head: bool,
) -> io::Result<()> {
    let reason = match status {
        200 => "OK",
        204 => "No Content",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        413 => "Payload Too Large",
        501 => "Not Implemented",
        503 => "Service Unavailable",
        _ => unreachable!(),
    };
    write!(out, "HTTP/1.1 {status} {reason}\r\nContent-Type: {mime}\r\nConnection: close\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n")?;
    if status != 204 {
        write!(out, "Content-Length: {}\r\n", body.len())?;
    }
    out.write_all(b"\r\n")?;
    if !head {
        out.write_all(body.as_bytes())?;
    }
    out.flush()
}
