//! Line protocol shared by the VirtuaNES-K, FCEUXK and Snes9x++ waiting-game directories.
//!
//! All platforms use the native TCP port and the TLS listener. The first byte of a request
//! selects the platform: `H` and `L` start VirtuaNES-K verbs, `F` starts FCEUXK verbs, and S starts Snes9x++ verbs.

use crate::directory::{probe, unhex, Directory, HostedGame, Slots};
use crate::http::{line, TimedSocket, Tls};
use crate::{fceuxk, virtuanes};
use aws_lc_rs::rand::{SecureRandom, SystemRandom};
use rustls::{ServerConnection, StreamOwned};
use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::io::{self, BufReader, Read, Write};
use std::net::{IpAddr, SocketAddr, TcpListener, TcpStream, UdpSocket};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;
use subtle::ConstantTimeEq;

static TLS_CONNECTIONS: Slots = Slots::new(128);
const HANDSHAKE: Duration = Duration::from_secs(5);
pub const MAX_GAMES: usize = 100;

/// A request on the native or TLS listener after its first line was read.
pub struct Connection<'a, S: Read + Write> {
    pub socket: BufReader<S>,
    pub host: IpAddr,
    pub directory: &'a Directory,
    pub secure: bool,
    pub reset: fn(&mut S, Duration),
}

impl<S: Read + Write> Connection<'_, S> {
    pub fn reply(&mut self, text: &[u8]) -> io::Result<()> {
        self.socket.get_mut().write_all(text)
    }
}

/// The words a host uses to answer the directory's port check.
pub struct Probe {
    pub request: &'static str,
    pub proof: &'static str,
}

pub fn serve_tls(listener: TcpListener, directory: Arc<Directory>, tls: Tls) {
    thread::spawn(move || {
        for (socket, peer) in listener.incoming().flatten().filter_map(|socket| {
            let peer = socket.peer_addr().ok()?;
            Some((socket, peer))
        }) {
            let Some(slot) = TLS_CONNECTIONS.acquire() else {
                continue;
            };
            let config = Arc::clone(&tls.read().unwrap());
            let directory = Arc::clone(&directory);
            thread::spawn(move || {
                let _slot = slot;
                let _ = (|| -> io::Result<()> {
                    let connection = ServerConnection::new(config).map_err(io::Error::other)?;
                    let mut stream =
                        StreamOwned::new(connection, TimedSocket::new(socket, HANDSHAKE)?);
                    let mut first = [0];
                    stream.read_exact(&mut first)?;
                    command(
                        &mut stream,
                        first[0],
                        peer.ip(),
                        &directory,
                        true,
                        |stream, timeout| stream.sock.reset_deadline(timeout),
                    )?;
                    stream.conn.send_close_notify();
                    stream.flush()
                })();
            });
        }
    });
}

pub fn handle(socket: TcpStream, first: u8, host: IpAddr, directory: &Directory) -> io::Result<()> {
    command(
        TimedSocket::new(socket, HANDSHAKE)?,
        first,
        host,
        directory,
        false,
        TimedSocket::reset_deadline,
    )
}

fn command<S: Read + Write>(
    socket: S,
    first: u8,
    host: IpAddr,
    directory: &Directory,
    secure: bool,
    reset: fn(&mut S, Duration),
) -> io::Result<()> {
    let mut socket = BufReader::new(socket);
    let mut request = vec![first];
    request.extend(line(&mut socket, 1536)?);
    let fields: Vec<_> = request[..request.len() - 1]
        .split(|b| *b == b'\t')
        .collect();
    let mut connection = Connection {
        socket,
        host,
        directory,
        secure,
        reset,
    };
    let config = &directory.config;
    match first {
        b'H' | b'L' if config.virtuanes => virtuanes::command(connection, &fields),
        b'F' if config.fceuxk => fceuxk::command(connection, &fields, false),
        b'S' if config.snes9xpp => fceuxk::command(connection, &fields, true),
        _ => connection.reply(b"ERR\n"),
    }
}

pub fn valid_hex(bytes: &[u8], max: usize) -> bool {
    (2..=max * 2).contains(&bytes.len()) && unhex(bytes).is_some()
}

fn random_hex() -> io::Result<String> {
    let mut random = [0; 16];
    SystemRandom::new()
        .fill(&mut random)
        .map_err(|_| io::Error::other("system randomness unavailable"))?;
    Ok(random
        .iter()
        .fold(String::with_capacity(32), |mut out, byte| {
            write!(out, "{byte:02x}").unwrap();
            out
        }))
}

/// Verifies the advertised game port, then lists the game until the host disconnects.
pub fn register<S: Read + Write>(
    mut connection: Connection<'_, S>,
    address: SocketAddr,
    game: HostedGame,
    games: &Mutex<BTreeMap<SocketAddr, HostedGame>>,
    words: &Probe,
) -> io::Result<()> {
    let available = {
        let games = games.lock().unwrap();
        !games.contains_key(&address) && games.len() < MAX_GAMES
    };
    let Some(slot) = connection.directory.probes.acquire().filter(|_| available) else {
        return connection.reply(b"ERR\n");
    };
    let proof = random_hex()?;
    let verified = (|| {
        let expected = format!("{}\t{proof}\n", words.proof);
        let socket = connection.socket.get_mut();
        if game.udp {
            let cookie = random_hex()?;
            writeln!(socket, "VERIFY\t{proof}\t{cookie}")?;
            let request = format!("{}\t{cookie}\n", words.request);
            let callback = UdpSocket::bind("0.0.0.0:0")?;
            callback.connect(address)?;
            callback.set_read_timeout(Some(Duration::from_millis(250)))?;
            let mut bytes = [0; 64];
            for _ in 0..5 {
                callback.send(request.as_bytes())?;
                if let Ok(length) = callback.recv(&mut bytes) {
                    if bool::from(bytes[..length].ct_eq(expected.as_bytes())) {
                        return Ok(true);
                    }
                }
            }
            return Ok(false);
        }
        writeln!(socket, "VERIFY\t{proof}")?;
        let mut callback = probe(address)?;
        callback.write_all(format!("{}\n", words.request).as_bytes())?;
        let reply = line(&mut BufReader::new(callback), 64)?;
        Ok::<_, io::Error>(bool::from(reply.ct_eq(expected.as_bytes())))
    })();
    drop(slot);
    if !matches!(verified, Ok(true)) {
        return connection.reply(b"ERR_PORT\n");
    }
    let limit = game.limit;
    let admitted = {
        let mut games = games.lock().unwrap();
        if games.len() < MAX_GAMES {
            if let std::collections::btree_map::Entry::Vacant(entry) = games.entry(address) {
                entry.insert(game);
                true
            } else {
                false
            }
        } else {
            false
        }
    };
    if !admitted {
        return connection.reply(b"ERR\n");
    }
    let result = maintain(connection, address, limit, games);
    games.lock().unwrap().remove(&address);
    result
}

fn maintain<S: Read + Write>(
    mut connection: Connection<'_, S>,
    address: SocketAddr,
    limit: u8,
    games: &Mutex<BTreeMap<SocketAddr, HostedGame>>,
) -> io::Result<()> {
    connection.reply(b"OK\n")?;
    loop {
        (connection.reset)(connection.socket.get_mut(), Duration::from_secs(20));
        match line(&mut connection.socket, 64)?.as_slice() {
            b"PING\n" => (),
            [b'C', b'O', b'U', b'N', b'T', b'\t', n @ b'1'..=b'4', b'\n'] if n - b'0' <= limit => {
                games.lock().unwrap().get_mut(&address).unwrap().players = n - b'0';
            }
            _ => return connection.reply(b"ERR\n"),
        }
        connection.reply(b"OK\n")?;
    }
}

/// Games of one platform ordered by address, as the native lists return them.
pub fn ordered(games: &Mutex<BTreeMap<SocketAddr, HostedGame>>) -> Vec<(SocketAddr, HostedGame)> {
    let mut rows: Vec<_> = games
        .lock()
        .unwrap()
        .iter()
        .map(|(&address, game)| (address, game.clone()))
        .collect();
    rows.sort_by_cached_key(|(address, _)| address.to_string());
    rows
}
