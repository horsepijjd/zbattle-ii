//! Snes9x++ replaces FK with S9 in every verb and has a separate registry.
//! FCEUXK waiting-game directory: verbs `FKHOST1` and `FKLIST1` on the native and TLS listeners.
//!
//! ```text
//! FKHOST1 <port> <limit> <tcp|udp> <encryption> <force> <fingerprint|-> <version> <title> <nick>
//! GAME <address> <players> <limit> <tcp|udp> <encryption> <force> <fingerprint|-> <version> <title> <nick>
//! ```
//!
//! Fields are separated by tabs and lines end with a newline. The title and nickname are
//! hexadecimal UTF-8. Encryption is 0 (none), 1 (data) or 2 (all). The host proves its game
//! port by answering `FKPROBE1` with `FKPROOF1`. VirtuaNES-K hosts answer other words, so
//! neither platform can be listed by the other's port check.

use crate::directory::{parse_number, HostedGame};
use crate::hosted::{ordered, register, valid_hex, Connection, Probe};
use std::fmt::Write as _;
use std::io::{self, Read, Write};
use std::net::SocketAddr;

const SNES_PROBE: Probe = Probe {
    request: "S9PROBE1",
    proof: "S9PROOF1",
};

const PROBE: Probe = Probe {
    request: "FKPROBE1",
    proof: "FKPROOF1",
};

fn valid_version(version: &[u8]) -> bool {
    (1..=16).contains(&version.len())
        && version
            .iter()
            .all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(b))
}

pub fn command<S: Read + Write>(
    mut connection: Connection<'_, S>,
    fields: &[&[u8]],
    snes: bool,
) -> io::Result<()> {
    let secure = connection.secure;
    let directory = connection.directory;
    let (games, probe, prefix) = if snes {
        (&directory.snes9xpp, &SNES_PROBE, b"S9")
    } else {
        (&directory.fceuxk, &PROBE, b"FK")
    };
    let Some(verb) = fields.first().and_then(|field| field.strip_prefix(prefix)) else {
        return connection.reply(b"ERR\n");
    };
    match (verb, &fields[1..]) {
        (b"LIST1", []) => {
            let mut rows = String::new();
            for (address, game) in ordered(games) {
                // A plain connection cannot vouch for a certificate fingerprint.
                if game.encryption != 0 && !secure {
                    continue;
                }
                let fingerprint = game.fingerprint.as_deref().filter(|_| secure);
                writeln!(
                    rows,
                    "GAME\t{address}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}",
                    game.players,
                    game.limit,
                    if game.udp { "udp" } else { "tcp" },
                    game.encryption,
                    u8::from(game.force_encryption),
                    fingerprint.unwrap_or("-"),
                    game.version,
                    game.title,
                    game.nick
                )
                .unwrap();
            }
            rows.push_str("END\n");
            connection.reply(rows.as_bytes())
        }
        (
            b"HOST1",
            [port, limit, transport, encryption, force, fingerprint, version, title, nick],
        ) => {
            let port = std::str::from_utf8(port).ok().and_then(parse_number::<u16>);
            let Some(port) = port.filter(|&n| n >= 1024).filter(|_| fields[1].len() <= 5) else {
                return connection.reply(b"ERR\n");
            };
            let fingerprint = match *fingerprint {
                b"-" => None,
                hash if hash.len() == 64 && valid_hex(hash, 32) => {
                    Some(String::from_utf8(hash.to_ascii_lowercase()).unwrap())
                }
                _ => return connection.reply(b"ERR\n"),
            };
            let encryption = match *encryption {
                [mode @ b'0'..=b'2'] => mode - b'0',
                _ => return connection.reply(b"ERR\n"),
            };
            // Encrypted games and fingerprints are published only over TLS, and an encrypted
            // game needs the fingerprint that guests pin when they join.
            if !connection.host.is_ipv4()
                || !matches!(*limit, b"2" | b"3" | b"4")
                || !matches!(*transport, b"tcp" | b"udp")
                || !matches!(*force, b"0" | b"1")
                || (!secure && (encryption != 0 || fingerprint.is_some()))
                || (encryption != 0 && fingerprint.is_none())
                || !valid_version(version)
                || !valid_hex(title, 480)
                || !valid_hex(nick, 96)
            {
                return connection.reply(b"ERR\n");
            }
            let game = HostedGame {
                players: 1,
                limit: limit[0] - b'0',
                title: String::from_utf8(title.to_vec()).unwrap(),
                nick: String::from_utf8(nick.to_vec()).unwrap(),
                encryption,
                force_encryption: *force == b"1",
                fingerprint,
                udp: *transport == b"udp",
                version: String::from_utf8(version.to_vec()).unwrap(),
            };
            let address = SocketAddr::new(connection.host, port);
            register(connection, address, game, games, probe)
        }
        (verb, _)
            if (verb.starts_with(b"HOST") || verb.starts_with(b"LIST"))
                && !matches!(verb, b"HOST1" | b"LIST1") =>
        {
            connection.reply(b"ERR_VERSION\n")
        }
        _ => connection.reply(b"ERR\n"),
    }
}
