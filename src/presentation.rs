use crate::config::Config;
use crate::directory::{display_char, unhex, Game, HostedGame, Listing, Server};
use crate::json::quote;
use std::collections::BTreeMap;
use std::fmt::Write;
use std::net::SocketAddr;

fn escape(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#x27;"),
            _ => out.push(c),
        }
    }
    out
}

fn optional(n: Option<u16>) -> String {
    n.map_or_else(|| "null".into(), |n| n.to_string())
}

fn server_fields(s: &Server) -> String {
    format!(
        r#""host":{},"port":{},"address":{},"users":{},"user_limit":{},"total_games":{},"waiting":{},"certificate_verified":{}"#,
        quote(&s.host),
        s.port,
        quote(&s.address()),
        s.users,
        optional(s.user_limit),
        optional(s.total_games),
        s.waiting,
        s.certificate_verified
    )
}

fn decoded(hex: &str) -> String {
    String::from_utf8_lossy(&unhex(hex.as_bytes()).unwrap_or_default())
        .chars()
        .filter(|&c| display_char(c))
        .collect()
}

fn virtua_json(addr: SocketAddr, game: &HostedGame) -> String {
    format!(
        r#"{{"name":{},"server":{},"address":{},"host":{},"port":{},"platform":"virtuanes","players":{},"limit":{},"version":"VirtuaNES-K","transport":{},"url":{}}}"#,
        quote(&decoded(&game.title)),
        quote(&decoded(&game.nick)),
        quote(&addr.to_string()),
        quote(&addr.ip().to_string()),
        addr.port(),
        game.players,
        game.limit,
        quote(if game.udp { "UDP" } else { "TCP" }),
        quote(&virtua_url(addr, game))
    )
}

fn virtua_url(addr: SocketAddr, game: &HostedGame) -> String {
    format!(
        "virtuanes://{addr}{}",
        if game.udp { "?transport=udp" } else { "" }
    )
}

fn hosted_json(platform: &str, name: &str, addr: SocketAddr, game: &HostedGame) -> String {
    format!(
        r#"{{"name":{},"server":{},"address":{},"host":{},"port":{},"platform":"{platform}","players":{},"limit":{},"version":{},"transport":{},"encryption":{},"url":{}}}"#,
        quote(&decoded(&game.title)),
        quote(&decoded(&game.nick)),
        quote(&addr.to_string()),
        quote(&addr.ip().to_string()),
        addr.port(),
        game.players,
        game.limit,
        quote(&hosted_version(name, game)),
        quote(if game.udp { "UDP" } else { "TCP" }),
        quote(encryption_name(game.encryption)),
        quote(&hosted_url(platform, addr, game))
    )
}

fn hosted_url(platform: &str, addr: SocketAddr, game: &HostedGame) -> String {
    format!(
        "{platform}://{addr}{}",
        if game.udp { "?transport=udp" } else { "" }
    )
}

fn hosted_version(name: &str, game: &HostedGame) -> String {
    format!("{name} {}", game.version)
}

fn encryption_name(level: u8) -> &'static str {
    match level {
        1 => "Data",
        2 => "All",
        _ => "None",
    }
}

fn game_json(s: &Server, g: &Game) -> String {
    let details: Vec<_> = g.details.iter().map(|d| quote(d)).collect();
    format!(
        r#"{{"id":{},"name":{},"server":{},"platform":"zsnes",{},"players":{},"limit":{},"version":{},"details":[{}],"transport":{},"url":{}}}"#,
        g.id,
        quote(&g.name),
        quote(&s.name),
        server_fields(s),
        g.players,
        g.limit,
        quote(&g.version),
        details.join(","),
        quote(&g.transport),
        quote(&g.url(s))
    )
}

pub fn api(data: &Listing, path: &str) -> String {
    let servers = || {
        data.servers
            .iter()
            .map(|s| {
                format!(
                    r#"{{"name":{},{},"url":{}}}"#,
                    quote(&s.name),
                    server_fields(s),
                    quote(&s.url())
                )
            })
            .collect::<Vec<_>>()
            .join(",")
    };
    let games = || {
        data.games
            .iter()
            .map(|(s, g)| game_json(s, g))
            .chain(data.virtua.iter().map(|(addr, g)| virtua_json(*addr, g)))
            .chain(
                data.fceuxk
                    .iter()
                    .map(|(addr, g)| hosted_json("fceuxk", "FCEUXK", *addr, g)),
            )
            .chain(
                data.snes9xpp
                    .iter()
                    .map(|(addr, g)| hosted_json("snes9xpp", "Snes9x++", *addr, g)),
            )
            .collect::<Vec<_>>()
            .join(",")
    };
    match path {
        "/api/v1/servers" => format!("[{}]", servers()),
        "/api/v1/games" => format!("[{}]", games()),
        _ => format!(r#"{{"servers":[{}],"games":[{}]}}"#, servers(), games()),
    }
}

pub fn page(config: &Config, view: &str, data: &Listing) -> String {
    let labels: BTreeMap<_, _> = config
        .web_text
        .iter()
        .map(|(k, v)| (k.as_str(), escape(v)))
        .collect();
    let mut navigation = String::from("<nav>");
    if config.views.len() > 1 {
        for name in &config.views {
            let current = if name == view {
                " aria-current=\"page\""
            } else {
                ""
            };
            write!(
                navigation,
                r#"<a href="/{name}"{current}>{}</a>"#,
                labels[format!("nav_{name}").as_str()]
            )
            .unwrap();
        }
    }
    write!(
        navigation,
        r#"<a href="">{}</a></nav>"#,
        labels["nav_refresh"]
    )
    .unwrap();
    let mut listing = String::new();
    let table = |title, headings: &[&str], rows: String, empty| {
        let mut section = format!("<section><h2>{}</h2>", labels[title]);
        if rows.is_empty() {
            write!(section, "<p>{}</p>", labels[empty]).unwrap();
        } else {
            section.push_str("<table><thead><tr>");
            for heading in headings {
                write!(section, r#"<th scope="col">{}"#, labels[heading]).unwrap();
            }
            write!(section, "</thead><tbody>{rows}</tbody></table>").unwrap();
        }
        section.push_str("</section>");
        section
    };
    if matches!(view, "servers" | "both") {
        let rows = data
            .servers
            .iter()
            .map(|s| {
                format!(
                    r#"<tr><td><a href="{}">{}</a><td>{}<td>{}<td>{}"#,
                    escape(&s.url()),
                    escape(&s.name),
                    escape(&s.address()),
                    s.occupancy(),
                    s.total_games.map_or_else(|| "—".into(), |n| n.to_string())
                )
            })
            .collect();
        listing.push_str(&table(
            "servers_heading",
            &["server", "endpoint", "users", "total_games"],
            rows,
            "empty_servers",
        ));
    }
    if matches!(view, "games" | "both") {
        let zsnes: String = data
            .games
            .iter()
            .map(|(s, g)| {
                waiting_row(
                    &g.url(s),
                    &g.name,
                    &s.name,
                    &s.address(),
                    &format!("{}/{}", g.players, g.limit),
                    &g.version,
                    &g.transport,
                )
            })
            .collect();
        let virtua: String = data
            .virtua
            .iter()
            .map(|(addr, g)| {
                waiting_row(
                    &virtua_url(*addr, g),
                    &decoded(&g.title),
                    &decoded(&g.nick),
                    &addr.to_string(),
                    &format!("{}/{}", g.players, g.limit),
                    "VirtuaNES-K",
                    if g.udp { "UDP" } else { "TCP" },
                )
            })
            .collect();
        let rows = |platform: &str, name: &str, games: &[(SocketAddr, HostedGame)]| -> String {
            games
                .iter()
                .map(|(addr, g)| {
                    waiting_row(
                        &hosted_url(platform, *addr, g),
                        &decoded(&g.title),
                        &decoded(&g.nick),
                        &addr.to_string(),
                        &format!("{}/{}", g.players, g.limit),
                        &hosted_version(name, g),
                        if g.udp { "UDP" } else { "TCP" },
                    )
                })
                .collect()
        };
        let fceuxk = rows("fceuxk", "FCEUXK", &data.fceuxk);
        let snes9xpp = rows("snes9xpp", "Snes9x++", &data.snes9xpp);
        let headings = [
            "game",
            "server",
            "endpoint",
            "players",
            "version",
            "transport",
        ];
        if config.web_split_games {
            if config.zsnes {
                listing.push_str(&table(
                    "zsnes_games_heading",
                    &headings,
                    zsnes,
                    "empty_games",
                ));
            }
            if config.virtuanes {
                listing.push_str(&table(
                    "virtuanes_games_heading",
                    &headings,
                    virtua,
                    "empty_games",
                ));
            }
            if config.fceuxk {
                listing.push_str(&table(
                    "fceuxk_games_heading",
                    &headings,
                    fceuxk,
                    "empty_games",
                ));
            }
            if config.snes9xpp {
                listing.push_str(&table(
                    "snes9xpp_games_heading",
                    &headings,
                    snes9xpp,
                    "empty_games",
                ));
            }
        } else {
            listing.push_str(&table(
                "games_heading",
                &headings,
                zsnes + &virtua + &fceuxk + &snes9xpp,
                "empty_games",
            ));
        }
    }
    render(
        &config.template,
        &BTreeMap::from([
            ("title", labels["title"].as_str()),
            ("heading", labels["heading"].as_str()),
            ("navigation", &navigation),
            ("notice", &notice(config)),
            ("listing", &listing),
        ]),
    )
}

fn waiting_row(
    url: &str,
    name: &str,
    server: &str,
    addr: &str,
    seats: &str,
    version: &str,
    transport: &str,
) -> String {
    format!(
        r#"<tr><td><a href="{}">{}</a><td>{}<td>{}<td>{seats}<td>{}<td>{}"#,
        escape(url),
        escape(name),
        escape(server),
        escape(addr),
        escape(version),
        escape(transport)
    )
}

fn notice(config: &Config) -> String {
    let n = &config.notice;
    if n.title.is_empty() && n.paragraphs.is_empty() && n.links.is_empty() {
        return String::new();
    }
    let mut out = String::from(r#"<section class="notice">"#);
    if !n.title.is_empty() {
        write!(out, "<h2>{}</h2>", escape(&n.title)).unwrap();
    }
    for text in &n.paragraphs {
        write!(out, "<p>{}</p>", escape(text)).unwrap();
    }
    if !n.links.is_empty() {
        out.push_str("<ul>");
        for (label, url) in &n.links {
            write!(
                out,
                r#"<li><a href="{}">{}</a></li>"#,
                escape(url),
                escape(label)
            )
            .unwrap();
        }
        out.push_str("</ul>");
    }
    out.push_str("</section>");
    out
}

fn render(mut template: &str, fields: &BTreeMap<&str, &str>) -> String {
    let mut out = String::new();
    while let Some((before, after)) = template.split_once('$') {
        out.push_str(before);
        if let Some(rest) = after.strip_prefix('$') {
            out.push('$');
            template = rest;
            continue;
        }
        let name = if let Some(braced) = after.strip_prefix('{') {
            braced.split_once('}').map(|(key, rest)| (key, rest))
        } else {
            let len = after
                .bytes()
                .take_while(|b| b.is_ascii_alphanumeric() || *b == b'_')
                .count();
            Some(after.split_at(len))
        };
        match name.and_then(|(name, rest)| fields.get(name).map(|value| (value, rest))) {
            Some((value, rest)) => {
                out.push_str(value);
                template = rest;
            }
            None => {
                out.push('$');
                template = after;
            }
        }
    }
    out.push_str(template);
    out
}
