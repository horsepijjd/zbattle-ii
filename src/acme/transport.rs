use crate::http::{line, TimedSocket};
use crate::json::invalid;
use rustls::pki_types::ServerName;
use rustls::{ClientConfig, ClientConnection, StreamOwned};
use std::collections::BTreeMap;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::Arc;
use std::time::Duration;

const TIMEOUT: Duration = Duration::from_secs(15);
const MAX_BODY: usize = 128 * 1024;

pub struct HttpsClient(Arc<ClientConfig>);

pub struct Response {
    pub status: u16,
    pub headers: BTreeMap<String, String>,
    pub body: Vec<u8>,
}

struct Endpoint<'a> {
    authority: &'a str,
    host: &'a str,
    port: u16,
    target: String,
}

impl<'a> Endpoint<'a> {
    fn parse(url: &'a str) -> io::Result<Self> {
        let error = || invalid("ACME requires an absolute HTTPS URL");
        let rest = url.strip_prefix("https://").ok_or_else(error)?;
        if rest
            .bytes()
            .any(|b| !(0x21..=0x7e).contains(&b) || matches!(b, b'#' | b'\\'))
        {
            return Err(error());
        }
        let split = rest.find(['/', '?']).unwrap_or(rest.len());
        let (authority, target) = rest.split_at(split);
        let (host, port) = if let Some(bracketed) = authority.strip_prefix('[') {
            let (host, tail) = bracketed.split_once(']').ok_or_else(error)?;
            host.parse::<std::net::Ipv6Addr>().map_err(|_| error())?;
            (
                host,
                if tail.is_empty() {
                    None
                } else {
                    Some(tail.strip_prefix(':').ok_or_else(error)?)
                },
            )
        } else if let Some((host, port)) = authority.split_once(':') {
            (host, Some(port))
        } else {
            (authority, None)
        };
        ServerName::try_from(host).map_err(|_| error())?;
        let port = port
            .map_or(Some(443), crate::directory::parse_number)
            .filter(|&p| p != 0)
            .ok_or_else(error)?;
        let target = if target.starts_with('/') {
            target.to_owned()
        } else {
            format!("/{target}")
        };
        Ok(Self {
            authority,
            host,
            port,
            target,
        })
    }
}

pub fn validate_url(url: &str) -> io::Result<()> {
    Endpoint::parse(url).map(|_| ())
}

impl HttpsClient {
    pub fn new() -> io::Result<Self> {
        let roots = super::trust::roots(None)?;
        Ok(Self(Arc::new(
            ClientConfig::builder()
                .with_root_certificates(roots)
                .with_no_client_auth(),
        )))
    }

    pub fn request(&self, method: &str, url: &str, body: Option<&str>) -> io::Result<Response> {
        let url = Endpoint::parse(url)?;
        let mut failure = io::Error::other("ACME host did not resolve");
        let mut socket = None;
        for addr in (url.host, url.port).to_socket_addrs()?.take(8) {
            match TcpStream::connect_timeout(&addr, TIMEOUT) {
                Ok(stream) => {
                    socket = Some(stream);
                    break;
                }
                Err(err) => failure = err,
            }
        }
        let socket = TimedSocket::new(socket.ok_or(failure)?, TIMEOUT)?;
        let name = ServerName::try_from(url.host.to_owned()).map_err(io::Error::other)?;
        let tls = ClientConnection::new(Arc::clone(&self.0), name).map_err(io::Error::other)?;
        let mut stream = StreamOwned::new(tls, socket);
        write!(stream, "{method} {} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nUser-Agent: ZBattle-II/{}\r\n",
            url.target, url.authority, env!("CARGO_PKG_VERSION"))?;
        if let Some(body) = body {
            write!(
                stream,
                "Content-Type: application/jose+json\r\nContent-Length: {}\r\n\r\n{body}",
                body.len()
            )?;
        } else {
            stream.write_all(b"\r\n")?;
        }
        stream.flush()?;
        response(&mut BufReader::new(stream), method == "HEAD")
    }
}

fn response(input: &mut impl BufRead, head: bool) -> io::Result<Response> {
    let status_line = line(input, 4096)?;
    let status_line = std::str::from_utf8(&status_line).map_err(io::Error::other)?;
    let mut fields = status_line.split_ascii_whitespace();
    if !matches!(fields.next(), Some("HTTP/1.0" | "HTTP/1.1")) {
        return Err(invalid("invalid ACME HTTP response"));
    }
    let status = fields
        .next()
        .and_then(crate::directory::parse_number)
        .ok_or_else(|| invalid("invalid ACME HTTP status"))?;
    let mut headers = BTreeMap::new();
    let mut remaining = 16 * 1024;
    loop {
        let header = line(input, remaining)?;
        remaining -= header.len();
        if header == b"\r\n" {
            break;
        }
        let text = std::str::from_utf8(&header).map_err(io::Error::other)?;
        let (key, value) = text
            .split_once(':')
            .ok_or_else(|| invalid("invalid ACME HTTP header"))?;
        let key = key.to_ascii_lowercase();
        let value = value.trim_ascii();
        if !matches!(
            key.as_str(),
            "content-length" | "transfer-encoding" | "location" | "replay-nonce" | "retry-after"
        ) {
            continue;
        }
        if headers.insert(key, value.to_owned()).is_some() {
            return Err(invalid("duplicate ACME HTTP header"));
        }
    }
    let mut body = Vec::new();
    if !head && status != 204 && status != 304 {
        if let Some(encoding) = headers.get("transfer-encoding") {
            if !encoding.eq_ignore_ascii_case("chunked") || headers.contains_key("content-length") {
                return Err(invalid("unsupported ACME HTTP response framing"));
            }
            read_chunks(input, &mut body)?;
        } else if let Some(length) = headers.get("content-length") {
            let len = crate::directory::parse_number::<usize>(length)
                .filter(|&n| n <= MAX_BODY)
                .ok_or_else(|| invalid("invalid ACME HTTP content length"))?;
            body.resize(len, 0);
            input.read_exact(&mut body)?;
        } else {
            input.take((MAX_BODY + 1) as u64).read_to_end(&mut body)?;
            if body.len() > MAX_BODY {
                return Err(invalid("oversized ACME HTTP response"));
            }
        }
    }
    Ok(Response {
        status,
        headers,
        body,
    })
}

fn read_chunks(input: &mut impl BufRead, body: &mut Vec<u8>) -> io::Result<()> {
    loop {
        let header = line(input, 1024)?;
        let text = std::str::from_utf8(&header).map_err(io::Error::other)?;
        let size = text.trim_ascii_end().split(';').next().unwrap_or("");
        let size = usize::from_str_radix(size, 16)
            .ok()
            .filter(|&n| n <= MAX_BODY - body.len())
            .ok_or_else(|| invalid("invalid ACME HTTP chunk size"))?;
        if size == 0 {
            let mut limit = 4096;
            loop {
                let trailer = line(input, limit)?;
                limit -= trailer.len();
                if trailer == b"\r\n" {
                    return Ok(());
                }
            }
        }
        let start = body.len();
        body.resize(start + size, 0);
        input.read_exact(&mut body[start..])?;
        let mut end = [0; 2];
        input.read_exact(&mut end)?;
        if end != *b"\r\n" {
            return Err(invalid("invalid ACME HTTP chunk terminator"));
        }
    }
}
