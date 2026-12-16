use crate::{certificates, config::{self, Config}};
use crate::json::invalid;
use crate::logging::Logger;
use aws_lc_rs::digest::{digest, SHA256};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::io::{self, Read, Write};
use std::net::{IpAddr, SocketAddr, TcpStream};
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use subtle::ConstantTimeEq;

pub const MAX_BODY: usize = 1024 * 1024;
const TTL: Duration = Duration::from_secs(65);

pub struct RegistryEntry {
    name: String,
    host: String,
    port: u16,
    token: [u8; 32],
}

pub fn registry(path: Option<&Path>) -> io::Result<Vec<RegistryEntry>> {
    let Some(path) = path else {
        return Ok(Vec::new());
    };
    let mut tokens = HashSet::new();
    config::read_object(path)?
        .into_iter()
        .map(|(name, entry)| {
            let mut entry = entry.object()?;
            let host = config::required(&mut entry, "host")?.text()?;
            let port = config::required(&mut entry, "port")?.uint()?;
            let token = config::required(&mut entry, "token_sha256")?.text()?;
            config::finish(entry)?;
            if name.is_empty()
                || port == 0
                || !valid_host(&host)
                || !lower_hex(token.as_bytes(), 64)
            {
                return Err(invalid("invalid registry entry"));
            }
            let token: [u8; 32] = unhex(token.as_bytes()).unwrap().try_into().unwrap();
            if !tokens.insert(token) {
                return Err(invalid("each registered server needs its own token"));
            }
            Ok(RegistryEntry {
                name,
                host,
                port,
                token,
            })
        })
        .collect()
}

fn valid_host(host: &str) -> bool {
    host.parse::<IpAddr>().is_ok()
        || (host.len() <= 253
            && host.split('.').all(|label| {
                !label.is_empty()
                    && label
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b == b'-')
            }))
}

#[derive(Clone)]
pub struct Server {
    pub name: String,
    pub host: String,
    pub port: u16,
    pub users: u16,
    pub user_limit: Option<u16>,
    pub total_games: Option<u16>,
    pub waiting: usize,
    pub certificate_verified: bool,
}

impl Server {
    pub fn address(&self) -> String {
        address(&self.host, self.port)
    }
    pub fn url(&self) -> String {
        format!("zsnes://{}", self.address())
    }
    pub fn occupancy(&self) -> String {
        self.user_limit
            .map_or_else(|| self.users.to_string(), |n| format!("{}/{n}", self.users))
    }
    pub fn total(&self) -> String {
        self.total_games
            .map_or_else(|| "-".into(), |n| n.to_string())
    }
}

pub fn address(host: &str, port: u16) -> String {
    if host.contains(':') {
        format!("[{host}]:{port}")
    } else {
        format!("{host}:{port}")
    }
}

#[derive(Clone)]
pub struct Game {
    pub id: u32,
    pub name: String,
    pub players: u16,
    pub limit: u16,
    pub version: String,
    pub transport: String,
    pub details: Vec<String>,
}

impl Game {
    pub fn url(&self, server: &Server) -> String {
        let suffix = if self.transport == "UDP" { "/udp" } else { "" };
        format!("{}/game/{}{suffix}", server.url(), self.id)
    }
}

struct Snapshot {
    seen: Instant,
    server: Server,
    games: BTreeMap<u32, Game>,
}

#[derive(Clone, Eq, Hash, PartialEq)]
enum Publisher {
    Registered(String),
    Automatic(SocketAddr),
}

#[derive(Clone)]
pub struct HostedGame {
    pub players: u8,
    pub limit: u8,
    pub title: String,
    pub nick: String,
    pub encryption: u8,
    pub force_encryption: bool,
    pub fingerprint: Option<String>,
    pub udp: bool,
    /// The emulator version an FCEUXK or Snes9x++ host reports. Empty for VirtuaNES-K.
    pub version: String,
}

pub struct Listing {
    pub servers: Vec<Server>,
    pub games: Vec<(Server, Game)>,
    pub virtua: Vec<(SocketAddr, HostedGame)>,
    pub fceuxk: Vec<(SocketAddr, HostedGame)>,
    pub snes9xpp: Vec<(SocketAddr, HostedGame)>,
}

pub struct Directory {
    pub config: Config,
    pub logger: Logger,
    registry: Vec<RegistryEntry>,
    certificates: Option<Arc<rustls::ClientConfig>>,
    snapshots: Mutex<HashMap<Publisher, Snapshot>>,
    pub virtua: Mutex<BTreeMap<SocketAddr, HostedGame>>,
    pub fceuxk: Mutex<BTreeMap<SocketAddr, HostedGame>>,
    pub snes9xpp: Mutex<BTreeMap<SocketAddr, HostedGame>>,
    pub probes: Slots,
    pub challenge: Mutex<Option<(String, String)>>,
}

impl Directory {
    pub fn new(config: Config, registry: Vec<RegistryEntry>) -> io::Result<Self> {
        let logger = Logger::new(&config.logging)?;
        let certificates = match certificates::client(config.zlinker_ca_file.as_deref()) {
            Ok(client) => Some(client),
            Err(error)
                if config.require_valid_zlinker_certificate || config.zlinker_ca_file.is_some() =>
            {
                return Err(io::Error::other(format!("ZLinker certificate trust: {error}")));
            }
            Err(_) => None,
        };
        Ok(Self {
            config,
            logger,
            registry,
            certificates,
            snapshots: Mutex::default(),
            virtua: Mutex::default(),
            fceuxk: Mutex::default(),
            snes9xpp: Mutex::default(),
            probes: Slots::new(12),
            challenge: Mutex::default(),
        })
    }

    pub fn listing(&self, include_hosted: bool) -> Listing {
        let mut snapshots = self.snapshots.lock().unwrap();
        snapshots.retain(|_, entry| entry.seen.elapsed() < TTL);
        let mut result = Listing {
            servers: Vec::new(),
            games: Vec::new(),
            virtua: Vec::new(),
            fceuxk: Vec::new(),
            snes9xpp: Vec::new(),
        };
        let mut live: Vec<_> = snapshots.values().collect();
        live.sort_by_cached_key(|entry| {
            let s = &entry.server;
            (
                s.name.to_lowercase(),
                s.host.clone(),
                s.port,
                s.name.clone(),
            )
        });
        for entry in live {
            result.servers.push(entry.server.clone());
            result.games.extend(
                entry
                    .games
                    .values()
                    .map(|g| (entry.server.clone(), g.clone())),
            );
        }
        drop(snapshots);
        if include_hosted {
            let open = |games: &Mutex<BTreeMap<SocketAddr, HostedGame>>| {
                games
                    .lock()
                    .unwrap()
                    .iter()
                    .filter(|(_, game)| game.players < game.limit)
                    .map(|(&addr, game)| (addr, game.clone()))
                    .collect::<Vec<_>>()
            };
            result.virtua = open(&self.virtua);
            result.fceuxk = open(&self.fceuxk);
            result.snes9xpp = open(&self.snes9xpp);
        }
        result
    }

    pub fn heartbeat(
        &self,
        peer: IpAddr,
        body: &[u8],
        stats: Option<&str>,
        tls_name: Option<&str>,
    ) -> Result<(), u16> {
        let peer = peer.to_canonical();
        let end = body.iter().position(|&b| b == b'\n').ok_or(400_u16)?;
        let token = &body[..end];
        let mut challenge = None;
        let (publisher, mut host, port, name) = if token.starts_with(b"AUTO\t") {
            if !self.config.automatic {
                return Err(403);
            }
            let fields: Vec<_> = std::str::from_utf8(token)
                .map_err(|_| 400_u16)?
                .split('\t')
                .collect();
            let [_, port, name, nonce, key] = fields.as_slice() else {
                return Err(400);
            };
            let port = parse_number::<u16>(port)
                .filter(|&p| p > 0)
                .ok_or(400_u16)?;
            if !name.is_ascii()
                || !printable(name, 60)
                || !lower_hex(nonce.as_bytes(), 32)
                || !lower_hex(key.as_bytes(), 32)
            {
                return Err(400);
            }
            let addr = SocketAddr::new(peer, port);
            challenge = Some((addr, *nonce, *key));
            (
                Publisher::Automatic(addr),
                peer.to_string(),
                port,
                name.to_string(),
            )
        } else {
            let hash = digest(&SHA256, token);
            let entry = self
                .registry
                .iter()
                .find(|entry| bool::from(hash.as_ref().ct_eq(&entry.token)))
                .ok_or(403_u16)?;
            (
                Publisher::Registered(entry.name.clone()),
                entry.host.clone(),
                entry.port,
                entry.name.clone(),
            )
        };
        let (users, games) = parse_games(&body[end + 1..]).ok_or(400_u16)?;
        let (user_limit, total_games) = if let Some(stats) = stats {
            let mut fields = stats.split_ascii_whitespace();
            let limit: u16 = parse_number(fields.next().ok_or(400_u16)?).ok_or(400_u16)?;
            let total: u16 = parse_number(fields.next().ok_or(400_u16)?).ok_or(400_u16)?;
            if fields.next().is_some()
                || !(users.max(1)..=4096).contains(&limit)
                || !(games.len()..=4096).contains(&usize::from(total))
            {
                return Err(400);
            }
            (Some(limit), Some(total))
        } else {
            (None, None)
        };
        let automatic = matches!(&publisher, Publisher::Automatic(_));
        let should_verify = self.config.require_valid_zlinker_certificate || tls_name.is_some();
        let _slot = if challenge.is_some() || should_verify {
            Some(self.probes.acquire().ok_or(503_u16)?)
        } else {
            None
        };
        if let Some((addr, nonce, key)) = challenge {
            let verified = (|| {
                let mut stream = probe(addr)?;
                write!(stream, "ZB2?{nonce}\n")?;
                let mut answer = [0; 32];
                stream.read_exact(&mut answer)?;
                Ok::<_, io::Error>(bool::from(answer.ct_eq(key.as_bytes())))
            })();
            if !matches!(verified, Ok(true)) {
                return Err(403);
            }
        }
        let certificate_host = if automatic {
            tls_name.filter(|&name| name != "-").unwrap_or(&host)
        } else {
            // A registry publisher cannot override its operator-assigned name.
            &host
        };
        if !valid_host(certificate_host) {
            return Err(400);
        }
        let certificate_verified = should_verify
            && self.certificates.as_ref().is_some_and(|client| {
                certificates::verify(client, certificate_host, port, automatic.then_some(peer))
                    .is_ok()
            });
        if self.config.require_valid_zlinker_certificate && !certificate_verified {
            self.snapshots.lock().unwrap().remove(&publisher);
            return Err(403);
        }
        if certificate_verified && automatic {
            host = certificate_host.to_owned();
        }
        let server = Server {
            name,
            host,
            port,
            users,
            user_limit,
            total_games,
            waiting: games.len(),
            certificate_verified,
        };
        let mut snapshots = self.snapshots.lock().unwrap();
        snapshots.retain(|_, entry| entry.seen.elapsed() < TTL);
        snapshots.insert(
            publisher,
            Snapshot {
                seen: Instant::now(),
                server,
                games,
            },
        );
        Ok(())
    }
}

fn parse_games(payload: &[u8]) -> Option<(u16, BTreeMap<u32, Game>)> {
    let mut lines = std::str::from_utf8(payload).ok()?.lines();
    let users: u16 = parse_number(lines.next()?.trim())?;
    if users > 4096 {
        return None;
    }
    let mut games = BTreeMap::new();
    let mut players = 0;
    for line in lines {
        let mut fields = line.split('\t');
        let id = parse_number(fields.next()?)?;
        let count = parse_number(fields.next()?)?;
        let limit = parse_number(fields.next()?)?;
        let version = fields.next()?;
        let transport = fields.next()?;
        let name = fields.next()?;
        let details: Vec<_> = fields.take(25).collect();
        if count == 0
            || count >= limit
            || limit > 5
            || !valid_version(version)
            || !matches!(transport, "ANY" | "UDP" | "TCP")
            || !printable(name, 127)
            || details.len() > 24
            || details.iter().any(|s| !s.is_empty() && !printable(s, 160))
        {
            return None;
        }
        players += count;
        if players > users {
            return None;
        }
        let game = Game {
            id,
            name: name.into(),
            players: count,
            limit,
            version: format!("{}.{}", &version[..1], &version[1..]),
            transport: transport.into(),
            details: details.into_iter().map(str::to_owned).collect(),
        };
        if games.insert(id, game).is_some() {
            return None;
        }
    }
    Some((users, games))
}

fn valid_version(v: &str) -> bool {
    match v.as_bytes() {
        [a, b, c] | [a, b, c, b'n' | b'N'] => [a, b, c].into_iter().all(u8::is_ascii_digit),
        _ => false,
    }
}

pub fn display_char(c: char) -> bool {
    !c.is_control()
        && (!c.is_whitespace() || c == ' ')
        && !matches!(c, '\u{00ad}' | '\u{061c}' | '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}')
}

fn printable(text: &str, max: usize) -> bool {
    !text.is_empty() && text.chars().count() <= max && text.chars().all(display_char)
}

pub fn parse_number<T: std::str::FromStr>(text: &str) -> Option<T> {
    (!text.is_empty() && text.bytes().all(|b| b.is_ascii_digit()))
        .then(|| text.parse().ok())
        .flatten()
}

fn lower_hex(bytes: &[u8], len: usize) -> bool {
    bytes.len() == len
        && bytes
            .iter()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(b))
}

pub fn unhex(bytes: &[u8]) -> Option<Vec<u8>> {
    if bytes.len() % 2 != 0 {
        return None;
    }
    bytes
        .chunks_exact(2)
        .map(|p| Some((char::from(p[0]).to_digit(16)? * 16 + char::from(p[1]).to_digit(16)?) as u8))
        .collect()
}

pub fn probe(addr: SocketAddr) -> io::Result<TcpStream> {
    let timeout = Duration::from_secs(2);
    let stream = TcpStream::connect_timeout(&addr, timeout)?;
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(timeout))?;
    Ok(stream)
}

pub struct Slots {
    limit: usize,
    used: AtomicUsize,
}
pub struct Slot<'a>(&'a Slots);

impl Slots {
    pub const fn new(limit: usize) -> Self {
        Self {
            limit,
            used: AtomicUsize::new(0),
        }
    }
    pub fn acquire(&self) -> Option<Slot<'_>> {
        let mut used = self.used.load(Ordering::Relaxed);
        while used < self.limit {
            match self.used.compare_exchange_weak(
                used,
                used + 1,
                Ordering::Relaxed,
                Ordering::Relaxed,
            ) {
                Ok(_) => return Some(Slot(self)),
                Err(actual) => used = actual,
            }
        }
        None
    }
}

impl Drop for Slot<'_> {
    fn drop(&mut self) {
        self.0.used.fetch_sub(1, Ordering::Relaxed);
    }
}
