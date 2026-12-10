use crate::directory::{parse_number, probe, unhex, Directory, Slots, VirtuaGame};
use crate::http::{line, TimedSocket, Tls};
use aws_lc_rs::rand::{SecureRandom, SystemRandom};
use rustls::{ServerConnection, StreamOwned};
use std::fmt::Write as _;
use std::io::{self, BufReader, Read, Write};
use std::net::{IpAddr, SocketAddr, TcpListener, TcpStream, UdpSocket};
use std::sync::Arc;
use std::thread;
use std::time::Duration;
use subtle::ConstantTimeEq;

static TLS_CONNECTIONS: Slots = Slots::new(128);
const HANDSHAKE: Duration = Duration::from_secs(5);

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
    let mut command = vec![first];
    command.extend(line(&mut socket, 1536)?);
    let fields: Vec<_> = command[..command.len() - 1]
        .split(|b| *b == b'\t')
        .collect();
    match fields.as_slice() {
        [verb @ (b"LIST" | b"LIST2" | b"LIST3" | b"LIST4" | b"LIST5" | b"LIST6" | b"LIST7"
        | b"LISTUDP")]
            if secure || !matches!(*verb, b"LIST4" | b"LIST5" | b"LIST6" | b"LIST7") =>
        {
            let mut rows = String::new();
            let games = directory.virtua.lock().unwrap();
            let mut ordered: Vec<_> = games.iter().collect();
            ordered.sort_by_cached_key(|(addr, _)| addr.to_string());
            let max_encryption = match *verb {
                b"LIST5" => 3,
                b"LIST4" | b"LIST6" | b"LIST7" => 2,
                _ => 0,
            };
            let has_transport = matches!(*verb, b"LIST7" | b"LISTUDP");
            let has_fingerprint = matches!(*verb, b"LIST6" | b"LIST7");
            for (address, game) in ordered {
                if game.encryption > max_encryption || (game.udp && !has_transport) {
                    continue;
                }
                if game.encryption != 0 && (game.fingerprint.is_some() != has_fingerprint) {
                    continue;
                }
                write!(rows, "GAME\t{address}\t").unwrap();
                if !matches!(*verb, b"LIST" | b"LIST2") {
                    write!(rows, "{}\t", game.players).unwrap();
                }
                write!(rows, "{}\t{}", game.limit, game.title).unwrap();
                if *verb != b"LIST" {
                    write!(rows, "\t{}", game.nick).unwrap();
                }
                if max_encryption != 0 {
                    write!(rows, "\t{}", game.encryption).unwrap();
                }
                if has_fingerprint {
                    write!(
                        rows,
                        "\t{}\t{}",
                        u8::from(game.force_encryption),
                        game.fingerprint.as_deref().unwrap_or("-")
                    )
                    .unwrap();
                }
                if has_transport {
                    write!(rows, "\t{}", if game.udp { "udp" } else { "tcp" }).unwrap();
                }
                rows.push('\n');
            }
            drop(games);
            rows.push_str("END\n");
            socket.get_mut().write_all(rows.as_bytes())
        }
        [b"HOST" | b"HOST2" | b"HOST3", ..] => socket.get_mut().write_all(b"ERR_VERSION\n"),
        [b"HOST4" | b"HOSTUDP", port, limit, title, nick]
        | [b"HOST5", port, limit, title, nick, _]
        | [b"HOST6" | b"HOST7", port, limit, title, nick, _, _, _] => {
            let udp = matches!(fields[0], b"HOST7" | b"HOSTUDP");
            let (encryption, force_encryption, fingerprint) = match fields.as_slice() {
                [b"HOST4" | b"HOSTUDP", ..] => (0, false, None),
                [b"HOST5", _, _, _, _, mode @ (b"0" | b"1" | b"2" | b"3")] if secure => {
                    (mode[0] - b'0', true, None)
                }
                [b"HOST6" | b"HOST7", _, _, _, _, mode @ (b"0" | b"1" | b"2"), force @ (b"0" | b"1"), fingerprint]
                    if secure && fingerprint.len() == 64 && valid_hex(fingerprint, 32) =>
                {
                    (
                        mode[0] - b'0',
                        *force == b"1",
                        Some(String::from_utf8(fingerprint.to_ascii_lowercase()).unwrap()),
                    )
                }
                _ => return socket.get_mut().write_all(b"ERR\n"),
            };
            let port = std::str::from_utf8(port).ok().and_then(parse_number::<u16>);
            let Some(port) = port.filter(|&n| n >= 1024) else {
                return socket.get_mut().write_all(b"ERR\n");
            };
            if fields[1].len() > 5
                || !host.is_ipv4()
                || !matches!(*limit, b"2" | b"3" | b"4")
                || !valid_hex(title, 480)
                || !valid_hex(nick, 96)
            {
                return socket.get_mut().write_all(b"ERR\n");
            }
            let game = VirtuaGame {
                players: 1,
                limit: limit[0] - b'0',
                title: String::from_utf8(title.to_vec()).unwrap(),
                nick: String::from_utf8(nick.to_vec()).unwrap(),
                encryption,
                force_encryption,
                fingerprint,
                udp,
            };
            register(socket, SocketAddr::new(host, port), game, directory, reset)
        }
        _ => socket.get_mut().write_all(b"ERR\n"),
    }
}

fn valid_hex(bytes: &[u8], max: usize) -> bool {
    (2..=max * 2).contains(&bytes.len()) && unhex(bytes).is_some()
}

fn register<S: Read + Write>(
    mut socket: BufReader<S>,
    address: SocketAddr,
    game: VirtuaGame,
    directory: &Directory,
    reset: fn(&mut S, Duration),
) -> io::Result<()> {
    let available = {
        let games = directory.virtua.lock().unwrap();
        !games.contains_key(&address) && games.len() < 100
    };
    let Some(slot) = directory.probes.acquire().filter(|_| available) else {
        return socket.get_mut().write_all(b"ERR\n");
    };
    let mut random = [0; 16];
    SystemRandom::new()
        .fill(&mut random)
        .map_err(|_| io::Error::other("system randomness unavailable"))?;
    let proof = random
        .iter()
        .fold(String::with_capacity(32), |mut out, byte| {
            write!(out, "{byte:02x}").unwrap();
            out
        });
    let verified = (|| {
        let expected = format!("VNPROOF\t{proof}\n");
        if game.udp {
            SystemRandom::new()
                .fill(&mut random)
                .map_err(|_| io::Error::other("system randomness unavailable"))?;
            let cookie = random
                .iter()
                .fold(String::with_capacity(32), |mut out, byte| {
                    write!(out, "{byte:02x}").unwrap();
                    out
                });
            writeln!(socket.get_mut(), "VERIFY\t{proof}\t{cookie}")?;
            let request = format!("VNPROBE\t{cookie}\n");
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
        writeln!(socket.get_mut(), "VERIFY\t{proof}")?;
        let mut callback = probe(address)?;
        callback.write_all(b"VNPROBE\n")?;
        let reply = line(&mut BufReader::new(callback), 64)?;
        Ok::<_, io::Error>(bool::from(reply.ct_eq(expected.as_bytes())))
    })();
    drop(slot);
    if !matches!(verified, Ok(true)) {
        return socket.get_mut().write_all(b"ERR_PORT\n");
    }
    let limit = game.limit;
    let admitted = {
        let mut games = directory.virtua.lock().unwrap();
        if games.len() < 100 {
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
        return socket.get_mut().write_all(b"ERR\n");
    }
    let result = maintain(socket, address, limit, directory, reset);
    directory.virtua.lock().unwrap().remove(&address);
    result
}

fn maintain<S: Read + Write>(
    mut socket: BufReader<S>,
    address: SocketAddr,
    limit: u8,
    directory: &Directory,
    reset: fn(&mut S, Duration),
) -> io::Result<()> {
    socket.get_mut().write_all(b"OK\n")?;
    loop {
        reset(socket.get_mut(), Duration::from_secs(20));
        match line(&mut socket, 64)?.as_slice() {
            b"PING\n" => (),
            [b'C', b'O', b'U', b'N', b'T', b'\t', n @ b'1'..=b'4', b'\n'] if n - b'0' <= limit => {
                directory
                    .virtua
                    .lock()
                    .unwrap()
                    .get_mut(&address)
                    .unwrap()
                    .players = n - b'0';
            }
            _ => return socket.get_mut().write_all(b"ERR\n"),
        }
        socket.get_mut().write_all(b"OK\n")?;
    }
}
