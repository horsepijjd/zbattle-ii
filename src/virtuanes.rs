use crate::directory::{parse_number, HostedGame};
use crate::hosted::{ordered, register, valid_hex, Connection, Probe};
use std::fmt::Write as _;
use std::io::{self, Read, Write};
use std::net::SocketAddr;

const PROBE: Probe = Probe {
    request: "VNPROBE",
    proof: "VNPROOF",
};

pub fn command<S: Read + Write>(
    mut connection: Connection<'_, S>,
    fields: &[&[u8]],
) -> io::Result<()> {
    let secure = connection.secure;
    let directory = connection.directory;
    match fields {
        [verb @ (b"LIST" | b"LIST2" | b"LIST3" | b"LIST4" | b"LIST5" | b"LIST6" | b"LIST7"
        | b"LISTUDP")]
            if secure || !matches!(*verb, b"LIST4" | b"LIST5" | b"LIST6" | b"LIST7") =>
        {
            let mut rows = String::new();
            let max_encryption = match *verb {
                b"LIST5" => 3,
                b"LIST4" | b"LIST6" | b"LIST7" => 2,
                _ => 0,
            };
            let has_transport = matches!(*verb, b"LIST7" | b"LISTUDP");
            let has_fingerprint = matches!(*verb, b"LIST6" | b"LIST7");
            for (address, game) in ordered(&directory.virtua) {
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
            rows.push_str("END\n");
            connection.reply(rows.as_bytes())
        }
        [b"HOST" | b"HOST2" | b"HOST3", ..] => connection.reply(b"ERR_VERSION\n"),
        [b"HOST4" | b"HOSTUDP", port, limit, title, nick]
        | [b"HOST5", port, limit, title, nick, _]
        | [b"HOST6" | b"HOST7", port, limit, title, nick, _, _, _] => {
            let udp = matches!(fields[0], b"HOST7" | b"HOSTUDP");
            let (encryption, force_encryption, fingerprint) = match fields {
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
                _ => return connection.reply(b"ERR\n"),
            };
            let port = std::str::from_utf8(port).ok().and_then(parse_number::<u16>);
            let Some(port) = port.filter(|&n| n >= 1024) else {
                return connection.reply(b"ERR\n");
            };
            if fields[1].len() > 5
                || !connection.host.is_ipv4()
                || !matches!(*limit, b"2" | b"3" | b"4")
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
                force_encryption,
                fingerprint,
                udp,
                version: String::new(),
            };
            let address = SocketAddr::new(connection.host, port);
            register(connection, address, game, &directory.virtua, &PROBE)
        }
        _ => connection.reply(b"ERR\n"),
    }
}
