use crate::json::{self, invalid, Object, Value};
use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

pub const VIEWS: [&str; 3] = ["both", "servers", "games"];

pub struct Config {
    pub web: bool,
    pub api: bool,
    pub http: bool,
    pub classic: bool,
    pub enhanced: bool,
    pub zsnes: bool,
    pub virtuanes: bool,
    pub fceuxk: bool,
    pub snes9xpp: bool,
    pub tcp: bool,
    pub udp: bool,
    pub automatic: bool,
    pub require_valid_zlinker_certificate: bool,
    pub zlinker_ca_file: Option<PathBuf>,
    pub web_split_games: bool,
    pub netplay_host: String,
    pub netplay_port: u16,
    pub classic_text: BTreeMap<String, String>,
    pub web_text: BTreeMap<String, String>,
    pub views: Vec<String>,
    pub default_view: String,
    pub notice: Notice,
    pub template: String,
    pub logging: LogConfig,
    pub https: Option<Https>,
}

pub struct Https {
    pub port: u16,
    pub virtuanes_tls_port: Option<u16>,
    pub source: CertificateSource,
}

pub enum CertificateSource {
    Files { certificate: PathBuf, key: PathBuf },
    Acme(crate::acme::Options),
}

pub struct Notice {
    pub title: String,
    pub paragraphs: Vec<String>,
    pub links: Vec<(String, String)>,
}

pub struct LogConfig {
    pub level: u8,
    pub console: bool,
    pub http: bool,
    pub native: bool,
    pub include_ip: bool,
    pub file: Option<PathBuf>,
    pub max_bytes: u64,
    pub backup_count: u16,
}

impl Config {
    pub fn load(path: Option<&Path>, host: &str) -> io::Result<Self> {
        let folder = path.and_then(Path::parent).unwrap_or(Path::new("."));
        let mut obj = match path {
            Some(path) => read_object(path)?,
            None => Object::new(),
        };
        let web = flag(&mut obj, "web", true)?;
        let (views, default_view) = views(object(&mut obj, "web_pages")?, web)?;
        let template = match obj.remove("web_template") {
            Some(value) => fs::read_to_string(folder.join(value.text()?))?,
            None => include_str!("index.html").into(),
        };
        let https = match obj.remove("https") {
            None | Some(Value::Null) => None,
            Some(value) => Some(https(value.object()?, folder)?),
        };
        let config = Self {
            web,
            views,
            default_view,
            template,
            https,
            api: flag(&mut obj, "api", true)?,
            http: flag(&mut obj, "http", true)?,
            zsnes: flag(&mut obj, "zsnes", true)?,
            virtuanes: flag(&mut obj, "virtuanes", true)?,
            fceuxk: flag(&mut obj, "fceuxk", true)?,
            snes9xpp: flag(&mut obj, "snes9xpp", true)?,
            classic: flag(&mut obj, "classic", true)?,
            enhanced: flag(&mut obj, "enhanced", true)?,
            tcp: flag(&mut obj, "tcp", true)?,
            udp: flag(&mut obj, "udp", true)?,
            automatic: flag(&mut obj, "automatic", true)?,
            require_valid_zlinker_certificate: flag(
                &mut obj,
                "require_valid_zlinker_certificate",
                false,
            )?,
            zlinker_ca_file: match obj.remove("zlinker_ca_file") {
                None | Some(Value::Null) => None,
                Some(value) => Some(folder.join(value.text()?)),
            },
            web_split_games: flag(&mut obj, "web_split_games", false)?,
            netplay_host: string(&mut obj, "netplay_host", host)?,
            netplay_port: uint(&mut obj, "netplay_port", 7846)?,
            classic_text: labels(object(&mut obj, "classic_text")?, CLASSIC, true)?,
            web_text: labels(object(&mut obj, "web_text")?, WEB, false)?,
            notice: notice(object(&mut obj, "web_notice")?)?,
            logging: logging(object(&mut obj, "logging")?, folder)?,
        };
        finish(obj)?;
        Ok(config)
    }
}

pub fn read_object(path: &Path) -> io::Result<Object> {
    json::parse(&fs::read_to_string(path)?)
        .and_then(Value::object)
        .map_err(|err| invalid(format!("{}: {err}", path.display())))
}

pub fn required(obj: &mut Object, name: &str) -> io::Result<Value> {
    obj.remove(name)
        .ok_or_else(|| invalid(format!("missing option {name}")))
}

pub fn finish(obj: Object) -> io::Result<()> {
    match obj.keys().next() {
        Some(key) => Err(invalid(format!("unknown option {key}"))),
        None => Ok(()),
    }
}

fn option<T>(
    obj: &mut Object,
    name: &str,
    default: T,
    parse: impl FnOnce(Value) -> io::Result<T>,
) -> io::Result<T> {
    obj.remove(name)
        .map_or(Ok(default), parse)
        .map_err(|err| invalid(format!("{name}: {err}")))
}

fn object(obj: &mut Object, name: &str) -> io::Result<Object> {
    option(obj, name, Object::new(), Value::object)
}

fn flag(obj: &mut Object, name: &str, default: bool) -> io::Result<bool> {
    option(obj, name, default, Value::boolean)
}

fn string(obj: &mut Object, name: &str, default: &str) -> io::Result<String> {
    option(obj, name, default.into(), Value::text)
}

fn uint<T: std::str::FromStr>(obj: &mut Object, name: &str, default: T) -> io::Result<T> {
    option(obj, name, default, Value::uint)
}

fn views(mut obj: Object, web: bool) -> io::Result<(Vec<String>, String)> {
    let mut enabled = Vec::new();
    for view in VIEWS {
        if flag(&mut obj, view, true)? {
            enabled.push(view.into());
        }
    }
    let default = string(
        &mut obj,
        "default",
        enabled.first().map_or("", String::as_str),
    )?;
    finish(obj)?;
    if web && !enabled.contains(&default) {
        return Err(invalid("web_pages.default must name an enabled view"));
    }
    Ok((enabled, default))
}

fn notice(mut obj: Object) -> io::Result<Notice> {
    let title = string(&mut obj, "title", "")?;
    let paragraphs = option(&mut obj, "paragraphs", Vec::new(), Value::array)?
        .into_iter()
        .map(Value::text)
        .collect::<io::Result<_>>()?;
    let mut links = Vec::new();
    for link in option(&mut obj, "links", Vec::new(), Value::array)? {
        let mut link = link.object()?;
        let label = required(&mut link, "label")?.text()?;
        let url = required(&mut link, "url")?.text()?;
        finish(link)?;
        let relative = url.starts_with('/') && !url.starts_with("//");
        let web = url
            .strip_prefix("https://")
            .or_else(|| url.strip_prefix("http://"))
            .is_some_and(|s| !s.split(['/', '?', '#']).next().unwrap_or("").is_empty());
        if label.trim().is_empty()
            || !(relative || web)
            || url
                .chars()
                .any(|c| c.is_whitespace() || c.is_control() || c == '\\')
        {
            return Err(invalid(
                "web_notice requires a label and an HTTP, HTTPS or site-relative URL",
            ));
        }
        links.push((label, url));
    }
    finish(obj)?;
    Ok(Notice {
        title,
        paragraphs,
        links,
    })
}

fn labels(
    obj: Object,
    defaults: &[(&str, &str)],
    classic: bool,
) -> io::Result<BTreeMap<String, String>> {
    let mut labels: BTreeMap<String, String> = defaults
        .iter()
        .map(|&(key, val)| (key.into(), val.into()))
        .collect();
    for (key, value) in obj {
        if !labels.contains_key(&key) {
            return Err(invalid(format!("unknown text label {key}")));
        }
        let value = value.text()?;
        if classic && !value.bytes().all(|b| (b' '..=b'~').contains(&b)) {
            return Err(invalid(format!("{key} requires printable ASCII text")));
        }
        labels.insert(key, value);
    }
    Ok(labels)
}

fn https(mut obj: Object, folder: &Path) -> io::Result<Https> {
    let port = required(&mut obj, "port")?.uint()?;
    let virtuanes_tls_port = obj
        .remove("virtuanes_tls_port")
        .map(|value| value.uint())
        .transpose()?;
    let source = if let Some(options) = obj.remove("acme") {
        CertificateSource::Acme(crate::acme::Options::parse(options.object()?, folder)?)
    } else {
        CertificateSource::Files {
            certificate: folder.join(required(&mut obj, "certificate")?.text()?),
            key: folder.join(required(&mut obj, "key")?.text()?),
        }
    };
    finish(obj)?;
    Ok(Https {
        port,
        virtuanes_tls_port,
        source,
    })
}

fn logging(mut obj: Object, folder: &Path) -> io::Result<LogConfig> {
    let level = match string(&mut obj, "level", "info")?
        .to_ascii_lowercase()
        .as_str()
    {
        "debug" => 0,
        "info" => 1,
        "warn" | "warning" => 2,
        "error" => 3,
        "off" => 4,
        _ => return Err(invalid("invalid logging level")),
    };
    let path = string(&mut obj, "file", "")?;
    let result = LogConfig {
        level,
        console: flag(&mut obj, "console", true)?,
        http: flag(&mut obj, "http", true)?,
        native: flag(&mut obj, "native", true)?,
        include_ip: flag(&mut obj, "include_ip", true)?,
        file: (!path.is_empty()).then(|| folder.join(path)),
        max_bytes: uint(&mut obj, "max_bytes", 10485760)?,
        backup_count: uint(&mut obj, "backup_count", 5)?,
    };
    finish(obj)?;
    Ok(result)
}

const CLASSIC: &[(&str, &str)] = &[
    ("greeting", "ZBATTLE II: SERVERS/WAITING"),
    ("servers_heading", "SERVERS"),
    ("games_heading", "WAITING GAMES"),
    ("empty", "NONE ONLINE"),
    ("more", "MORE: SPACE THEN ENTER"),
    ("end", "END. R TO REFRESH"),
    ("disabled", "DIRECTORY MODE DISABLED"),
    ("users", "USERS"),
    ("total_games", "GAMES"),
];

const WEB: &[(&str, &str)] = &[
    ("title", "ZBattle II"),
    ("heading", "ZBattle II"),
    ("nav_servers", "Servers"),
    ("nav_games", "Waiting games"),
    ("nav_both", "Overview"),
    ("nav_refresh", "Refresh"),
    ("servers_heading", "Online servers"),
    ("games_heading", "Waiting games"),
    ("zsnes_games_heading", "ZSNES waiting games"),
    ("virtuanes_games_heading", "VirtuaNES waiting games"),
    ("fceuxk_games_heading", "FCEUXK waiting games"),
    ("snes9xpp_games_heading", "Snes9x++ waiting games"),
    ("server", "Server"),
    ("endpoint", "Endpoint"),
    ("users", "Users"),
    ("waiting", "Waiting games"),
    ("total_games", "Total games"),
    ("game", "Game"),
    ("players", "Players"),
    ("version", "Version"),
    ("transport", "Transport"),
    ("empty_servers", "No servers online."),
    ("empty_games", "No games waiting."),
];
