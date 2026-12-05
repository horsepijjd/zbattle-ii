use crate::directory::{Directory, Game, Server, Slots};
use crate::{logging, virtuanes};
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::io::{self, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream, UdpSocket};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

const IDLE: Duration = Duration::from_secs(90);
const RETRY: Duration = Duration::from_millis(150);
const WINDOW: u8 = 15;
static CONNECTIONS: Slots = Slots::new(256);

#[derive(Default)]
struct Session {
    input: Vec<u8>,
    identified: bool,
    enhanced: bool,
    waiting: bool,
    rows: Vec<(Server, Option<Game>)>,
    page: usize,
}

fn packet(out: &mut Vec<u8>, op: u8, text: &str) {
    out.push(op);
    out.extend(
        text.chars()
            .filter(|&c| c != '\0')
            .map(|c| if c.is_ascii() { c as u8 } else { b'?' }),
    );
    out.push(0);
}

impl Session {
    fn listing(&mut self, directory: &Directory, out: &mut Vec<u8>) {
        let listings = directory.listing(false);
        self.rows = if self.waiting {
            listings
                .games
                .into_iter()
                .take(4096)
                .map(|(s, g)| (s, Some(g)))
                .collect()
        } else {
            listings
                .servers
                .into_iter()
                .take(4096)
                .map(|s| (s, None))
                .collect()
        };
        self.page = 0;
        if !self.enhanced {
            packet(out, 2, &"\r\n".repeat(12));
            self.more(directory, out);
            return;
        }
        packet(out, 56, if self.waiting { "M1" } else { "M0" });
        packet(out, 56, "C");
        for (i, (s, game)) in self.rows.iter().enumerate() {
            let columns = if let Some(g) = game {
                [
                    g.name.clone(),
                    format!("{}/{}", g.players, g.limit),
                    g.transport.clone(),
                    s.name.clone(),
                    g.version.clone(),
                ]
            } else {
                let stats = s
                    .user_limit
                    .map_or_else(String::new, |limit| format!("{limit}/{}", s.total()));
                [
                    s.name.clone(),
                    s.users.to_string(),
                    s.waiting.to_string(),
                    s.address(),
                    stats,
                ]
            };
            let columns: Vec<String> = columns
                .iter()
                .map(|s| s.replace('\t', " ").chars().take(127).collect())
                .collect();
            packet(out, 56, &format!("+{i}\t{}", columns.join("\t")));
        }
        packet(out, 56, "E");
    }

    fn more(&mut self, directory: &Directory, out: &mut Vec<u8>) {
        let text = &directory.config.classic_text;
        if self.page == 0 {
            packet(
                out,
                2,
                &text[if self.waiting {
                    "games_heading"
                } else {
                    "servers_heading"
                }],
            );
        }
        if self.rows.is_empty() {
            packet(out, 2, &text["empty"]);
        }
        for (s, game) in self.rows.iter().skip(self.page).take(2) {
            let name = game.as_ref().map_or(s.name.as_str(), |g| &g.name);
            packet(out, 2, &name.chars().take(28).collect::<String>());
            packet(out, 2, &s.address());
            let info = if let Some(g) = game {
                format!(
                    "#{}  {}/{}  {} {}",
                    g.id, g.players, g.limit, g.version, g.transport
                )
            } else {
                format!(
                    "{} {}  {} {}",
                    text["users"],
                    s.occupancy(),
                    text["total_games"],
                    s.total()
                )
            };
            packet(out, 2, &info);
        }
        self.page = self.page.saturating_add(2);
        packet(
            out,
            2,
            &text[if self.page < self.rows.len() {
                "more"
            } else {
                "end"
            }],
        );
    }

    fn details(&self, index: usize, out: &mut Vec<u8>) {
        let Some((s, game)) = self.rows.get(index) else {
            return;
        };
        packet(out, 56, &format!("D{index}"));
        packet(out, 56, &format!(":SERVER {}", s.name));
        if let Some(g) = game {
            packet(out, 56, &format!(":GAME #{} {}", g.id, g.name));
        }
        packet(out, 56, &format!(":ADDRESS {}", s.address()));
        packet(out, 56, &format!(":USERS {}", s.occupancy()));
        packet(out, 56, &format!(":TOTAL GAMES {}", s.total()));
        if let Some(g) = game {
            if g.details.is_empty() {
                packet(out, 56, &format!(":PLAYERS {}/{}", g.players, g.limit));
                packet(out, 56, &format!(":VERSION {}", g.version));
                packet(out, 56, &format!(":CONNECTION {}", g.transport));
            } else {
                for line in &g.details {
                    packet(out, 56, &format!(":{line}"));
                }
            }
        }
        packet(out, 56, "d");
    }

    fn feed(&mut self, directory: &Directory, data: &[u8]) -> Result<Vec<u8>, ()> {
        self.input.extend_from_slice(data);
        let mut out = Vec::new();
        if !self.identified {
            if self.input.len() < 9 {
                return Ok(out);
            }
            let greeting: Vec<_> = self.input.drain(..9).collect();
            if &greeting[..3] != b"ID\xde" || !greeting[3..6].iter().all(u8::is_ascii_digit) {
                return Err(());
            }
            self.enhanced = greeting[6].eq_ignore_ascii_case(&b'n');
            if !(if self.enhanced {
                directory.config.enhanced
            } else {
                directory.config.classic
            }) {
                packet(&mut out, 33, &directory.config.classic_text["disabled"]);
                return Ok(out);
            }
            self.identified = true;
            out.extend_from_slice(&greeting[..8]);
            if self.enhanced {
                out.extend_from_slice(b"BZBATTLE\0");
            } else {
                out.push(1);
                packet(&mut out, 2, &directory.config.classic_text["greeting"]);
            }
            self.listing(directory, &mut out);
        }
        let mut consumed = 0;
        while let Some(&op) = self.input.get(consumed) {
            if op == 1 {
                consumed += 1;
                continue;
            }
            if op != 2 {
                return Err(());
            }
            let body = &self.input[consumed + 1..];
            let Some(end) = body.iter().position(|b| *b == 0) else {
                if body.len() >= 256 {
                    return Err(());
                }
                break;
            };
            if end >= 256 {
                return Err(());
            }
            let command = body[..end]
                .iter()
                .position(|b| *b == b'>')
                .map_or(&[][..], |n| &body[n + 1..end])
                .trim_ascii()
                .to_ascii_uppercase();
            consumed += end + 2;
            match command.as_slice() {
                b"WAITING" | b"SERVERS" | b"R" => {
                    if command != b"R" {
                        self.waiting = command == b"WAITING";
                    }
                    self.listing(directory, &mut out);
                }
                b"" | b"MORE" if !self.enhanced => self.more(directory, &mut out),
                _ if self.enhanced => {
                    let index = |prefix: &[u8]| {
                        let index = std::str::from_utf8(command.strip_prefix(prefix)?).ok()?;
                        crate::directory::parse_number(index)
                    };
                    if let Some(n) = index(b"DETAIL ") {
                        self.details(n, &mut out);
                    }
                    if let Some((s, g)) = index(b"/PICK ").and_then(|n| self.rows.get(n)) {
                        let url = g.as_ref().map_or_else(|| s.url(), |g| g.url(s));
                        packet(&mut out, 56, &format!("@{url}"));
                    }
                }
                _ => (),
            }
            if out.len() > crate::directory::MAX_BODY {
                return Err(());
            }
        }
        self.input.drain(..consumed);
        Ok(out)
    }
}

fn log(directory: &Directory, peer: SocketAddr, transport: &str, session: &Session) {
    let config = &directory.config.logging;
    if config.native {
        let mode = if session.enhanced {
            "enhanced"
        } else {
            "classic"
        };
        let status = if session.identified {
            "connected"
        } else {
            "disabled"
        };
        let source = logging::source(config, peer.ip());
        directory.logger.event(
            config,
            1,
            format_args!("Native {transport} {mode} {status}{source}"),
        );
    }
}

pub fn tcp(listener: TcpListener, directory: Arc<Directory>) {
    thread::spawn(move || {
        for conn in listener.incoming() {
            let Ok(socket) = conn else {
                continue;
            };
            let Some(slot) = CONNECTIONS.acquire() else {
                continue;
            };
            let directory = Arc::clone(&directory);
            thread::spawn(move || {
                let _slot = slot;
                let _ = connect(socket, &directory);
            });
        }
    });
}

fn connect(mut socket: TcpStream, directory: &Directory) -> io::Result<()> {
    let peer = socket.peer_addr()?;
    socket.set_read_timeout(Some(IDLE))?;
    socket.set_write_timeout(Some(Duration::from_secs(8)))?;
    let mut first = [0];
    socket.read_exact(&mut first)?;
    if matches!(first[0], b'H' | b'L') {
        if directory.config.virtuanes {
            return virtuanes::handle(socket, first[0], peer.ip(), directory);
        }
        socket.set_read_timeout(Some(Duration::from_secs(5)))?;
        let mut socket = BufReader::new(socket);
        crate::http::line(&mut socket, 1536)?;
        return socket.get_mut().write_all(b"ERR\n");
    }
    if !directory.config.zsnes || !directory.config.tcp {
        return Ok(());
    }
    let mut session = Session {
        input: first.to_vec(),
        ..Session::default()
    };
    let mut buf = [0; 4096];
    loop {
        let n = socket.read(&mut buf)?;
        if n == 0 {
            break;
        }
        let identified = session.identified;
        let Ok(reply) = session.feed(directory, &buf[..n]) else {
            break;
        };
        let disabled = !session.identified && !reply.is_empty();
        if !identified && (session.identified || disabled) {
            log(directory, peer, "TCP", &session);
        }
        socket.write_all(&reply)?;
        if disabled {
            break;
        }
    }
    Ok(())
}

struct Peer {
    session: Session,
    dest: SocketAddr,
    last: Instant,
    recv: u8,
    send: u8,
    oldest: u8,
    reorder: HashMap<u8, Vec<u8>>,
    pending: HashMap<u8, (Option<Instant>, Vec<u8>)>,
    output: VecDeque<u8>,
}

impl Peer {
    fn new(dest: SocketAddr) -> Self {
        Self {
            session: Session::default(),
            dest,
            last: Instant::now(),
            recv: 1,
            send: 0,
            oldest: 0,
            reorder: HashMap::new(),
            pending: HashMap::new(),
            output: VecDeque::from([1]),
        }
    }

    fn flush(&mut self, socket: &UdpSocket, now: Instant) -> io::Result<()> {
        while !self.output.is_empty() && self.send.wrapping_sub(self.oldest) < WINDOW {
            let mut data = vec![1, self.send];
            let len = self.output.len().min(1024);
            data.extend(self.output.drain(..len));
            self.pending.insert(self.send, (None, data));
            self.send = self.send.wrapping_add(1);
        }
        for (last, data) in self.pending.values_mut() {
            if last.is_none_or(|t| now.duration_since(t) >= RETRY) {
                socket.send_to(data, self.dest)?;
                *last = Some(now);
            }
        }
        Ok(())
    }

    fn receive(
        &mut self,
        socket: &UdpSocket,
        directory: &Directory,
        addr: SocketAddr,
        data: &[u8],
    ) -> Result<(), ()> {
        match data {
            b"\x18N" => return Err(()),
            [2, seq] => {
                self.pending.remove(seq);
                while self.oldest != self.send && !self.pending.contains_key(&self.oldest) {
                    self.oldest = self.oldest.wrapping_add(1);
                }
            }
            [1, seq, body @ ..] if !body.is_empty() && data.len() <= 2050 => {
                let diff = seq.wrapping_sub(self.recv);
                if (WINDOW..128).contains(&diff) {
                    return Ok(());
                }
                socket.send_to(&[2, *seq], self.dest).map_err(|_| ())?;
                if diff < WINDOW {
                    self.reorder.entry(*seq).or_insert_with(|| body.to_vec());
                }
                while let Some(chunk) = self.reorder.remove(&self.recv) {
                    self.last = Instant::now();
                    let identified = self.session.identified;
                    let reply = self.session.feed(directory, &chunk)?;
                    if !identified && (self.session.identified || !reply.is_empty()) {
                        log(directory, addr, "UDP", &self.session);
                    }
                    self.output.extend(reply);
                    if self.output.len() > crate::directory::MAX_BODY {
                        return Err(());
                    }
                    self.recv = self.recv.wrapping_add(1);
                }
            }
            _ => (),
        }
        self.flush(socket, Instant::now()).map_err(|_| ())
    }
}

pub fn udp(socket: UdpSocket, directory: Arc<Directory>) -> io::Result<()> {
    socket.set_read_timeout(Some(Duration::from_millis(50)))?;
    let port = socket.local_addr()?.port();
    thread::spawn(move || {
        let mut peers = BTreeMap::new();
        let mut buf = [0; 65536];
        loop {
            if let Ok((len, addr)) = socket.recv_from(&mut buf) {
                let data = &buf[..len];
                if !peers.contains_key(&addr)
                    && peers.len() < 256
                    && matches!(data, b"\x01\x00\x01" | b"\x01\x00\x01N")
                {
                    let mut dest = addr;
                    if !data.ends_with(b"N") {
                        dest.set_port(port);
                    }
                    peers.insert(addr, Peer::new(dest));
                }
                if let Some(peer) = peers.get_mut(&addr) {
                    if peer.receive(&socket, &directory, addr, data).is_err() {
                        peers.remove(&addr);
                    }
                }
            }
            let now = Instant::now();
            peers.retain(|_, peer| {
                now.duration_since(peer.last) <= IDLE && peer.flush(&socket, now).is_ok()
            });
        }
    });
    Ok(())
}
