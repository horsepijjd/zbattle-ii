use crate::directory::{parse_number, probe, unhex, Directory, VirtuaGame};
use crate::http::line;
use ring::rand::{SecureRandom, SystemRandom};
use std::fmt::Write as _;
use std::io::{self, BufReader, Write};
use std::net::{IpAddr, SocketAddr, TcpStream};
use std::time::Duration;
use subtle::ConstantTimeEq;

pub fn handle(socket: TcpStream, first: u8, host: IpAddr, directory: &Directory) -> io::Result<()> {
    socket.set_read_timeout(Some(Duration::from_secs(5)))?;
    let mut socket = BufReader::new(socket);
    let mut command = vec![first];
    command.extend(line(&mut socket, 1536)?);
    let fields: Vec<_> = command[..command.len() - 1]
        .split(|b| *b == b'\t')
        .collect();
    match fields.as_slice() {
        [verb @ (b"LIST" | b"LIST2" | b"LIST3")] => {
            let mut rows = String::new();
            let games = directory.virtua.lock().unwrap();
            let mut ordered: Vec<_> = games.iter().collect();
            ordered.sort_by_cached_key(|(addr, _)| addr.to_string());
            for (address, game) in ordered {
                write!(rows, "GAME\t{address}\t").unwrap();
                if *verb == b"LIST3" {
                    write!(rows, "{}\t", game.players).unwrap();
                }
                write!(rows, "{}\t{}", game.limit, game.title).unwrap();
                if *verb != b"LIST" {
                    write!(rows, "\t{}", game.nick).unwrap();
                }
                rows.push('\n');
            }
            drop(games);
            rows.push_str("END\n");
            socket.get_mut().write_all(rows.as_bytes())
        }
        [b"HOST" | b"HOST2" | b"HOST3", ..] => socket.get_mut().write_all(b"ERR_VERSION\n"),
        [b"HOST4", port, limit, title, nick] => {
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
            };
            register(socket, SocketAddr::new(host, port), game, directory)
        }
        _ => socket.get_mut().write_all(b"ERR\n"),
    }
}

fn valid_hex(bytes: &[u8], max: usize) -> bool {
    (2..=max * 2).contains(&bytes.len()) && unhex(bytes).is_some()
}

fn register(
    mut socket: BufReader<TcpStream>,
    address: SocketAddr,
    game: VirtuaGame,
    directory: &Directory,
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
        writeln!(socket.get_mut(), "VERIFY\t{proof}")?;
        let mut callback = probe(address)?;
        callback.write_all(b"VNPROBE\n")?;
        let reply = line(&mut BufReader::new(callback), 64)?;
        let expected = format!("VNPROOF\t{proof}\n");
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
    let result = maintain(socket, address, limit, directory);
    directory.virtua.lock().unwrap().remove(&address);
    result
}

fn maintain(
    mut socket: BufReader<TcpStream>,
    address: SocketAddr,
    limit: u8,
    directory: &Directory,
) -> io::Result<()> {
    socket
        .get_mut()
        .set_read_timeout(Some(Duration::from_secs(20)))?;
    socket.get_mut().write_all(b"OK\n")?;
    loop {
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
