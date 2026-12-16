mod acme;
mod certificates;
mod config;
mod directory;
mod fceuxk;
mod hosted;
mod http;
mod json;
mod logging;
mod native;
mod presentation;
mod tls;
mod virtuanes;

use config::Config;
use directory::{address, registry, Directory};
use std::io::{self, Write};
use std::net::{TcpListener, UdpSocket};
use std::path::PathBuf;
use std::sync::Arc;

fn main() -> std::process::ExitCode {
    match run() {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("ZBattle II: {err}");
            std::process::ExitCode::FAILURE
        }
    }
}

fn run() -> io::Result<()> {
    let mut args = std::env::args().skip(1);
    let mut host = String::from("127.0.0.1");
    let mut port = 8080_u16;
    let mut config = None;
    let mut registry_file = None;
    while let Some(arg) = args.next() {
        let mut value = || {
            args.next()
                .ok_or_else(|| json::invalid(format!("{arg} requires a value")))
        };
        match arg.as_str() {
            "--host" => host = value()?,
            "--port" => {
                port = value()?
                    .parse()
                    .map_err(|_| json::invalid("invalid HTTP port"))?
            }
            "--config" => config = Some(PathBuf::from(value()?)),
            "--help" | "-h" => {
                println!("zbattle-ii [REGISTRY.json] [--host ADDRESS] [--port PORT] [--config CONFIG.json]");
                return Ok(());
            }
            _ if !arg.starts_with('-') && registry_file.is_none() => {
                registry_file = Some(PathBuf::from(arg))
            }
            _ => return Err(json::invalid(format!("unexpected argument {arg}"))),
        }
    }
    let config = Config::load(config.as_deref(), &host)?;
    let directory = Arc::new(Directory::new(config, registry(registry_file.as_deref())?)?);
    let cfg = &directory.config;
    let plain = cfg
        .http
        .then(|| TcpListener::bind((host.as_str(), port)))
        .transpose()?;
    let shared_http_port = plain
        .as_ref()
        .map(TcpListener::local_addr)
        .transpose()?
        .map(|addr| addr.port());
    let secure = cfg
        .https
        .as_ref()
        .map(|options| TcpListener::bind((host.as_str(), options.port)))
        .transpose()?;
    let zsnes = cfg.zsnes && (cfg.classic || cfg.enhanced);
    let native_host = cfg.netplay_host.as_str();
    let hosted = cfg.virtuanes || cfg.fceuxk || cfg.snes9xpp;
    let native_tcp = hosted || (zsnes && cfg.tcp);
    let (udp, tcp) = bind_native(native_host, cfg.netplay_port, zsnes && cfg.udp, native_tcp)?;
    let virtuanes_tls = cfg
        .https
        .as_ref()
        .and_then(|https| https.virtuanes_tls_port)
        .filter(|_| hosted)
        .map(|port| TcpListener::bind((native_host, port)))
        .transpose()?;
    if let Some(plain) = plain {
        web(plain, &host, "http", &directory, None)?;
    }
    if let Some(secure) = secure {
        let context = tls::start(Arc::clone(&directory), &host, shared_http_port)?;
        if let Some(listener) = virtuanes_tls {
            println!("Native TLS port {}", listener.local_addr()?.port());
            hosted::serve_tls(listener, Arc::clone(&directory), Arc::clone(&context));
        }
        web(secure, &host, "https", &directory, Some(context))?;
    }
    let native = udp
        .as_ref()
        .map(UdpSocket::local_addr)
        .or_else(|| tcp.as_ref().map(TcpListener::local_addr))
        .transpose()?;
    if let Some(udp) = udp {
        native::udp(udp, Arc::clone(&directory))?;
    }
    if let Some(tcp) = tcp {
        native::tcp(tcp, Arc::clone(&directory));
    }
    if let Some(addr) = native {
        let port = addr.port();
        directory.logger.event(
            &cfg.logging,
            1,
            format_args!("Native directory port {port}"),
        );
        println!("Netplay port {port}");
        io::stdout().flush()?;
    }
    loop {
        std::thread::park();
    }
}

fn web(
    listener: TcpListener,
    host: &str,
    scheme: &str,
    directory: &Arc<Directory>,
    context: Option<http::Tls>,
) -> io::Result<()> {
    let url = format!(
        "{scheme}://{}",
        address(host, listener.local_addr()?.port())
    );
    http::serve(listener, Arc::clone(directory), context);
    directory.logger.event(
        &directory.config.logging,
        1,
        format_args!("ZBattle II listening at {url}"),
    );
    println!("ZBattle II listening at {url}");
    io::stdout().flush()
}

fn bind_native(
    host: &str,
    port: u16,
    udp: bool,
    tcp: bool,
) -> io::Result<(Option<UdpSocket>, Option<TcpListener>)> {
    for attempt in 0..16 {
        let udp = udp.then(|| UdpSocket::bind((host, port))).transpose()?;
        let tcp_port = udp
            .as_ref()
            .map(|s| s.local_addr().map(|addr| addr.port()))
            .transpose()?
            .unwrap_or(port);
        match tcp.then(|| TcpListener::bind((host, tcp_port))).transpose() {
            Ok(tcp) => return Ok((udp, tcp)),
            Err(err)
                if attempt < 15
                    && port == 0
                    && udp.is_some()
                    && matches!(
                        err.kind(),
                        io::ErrorKind::AddrInUse | io::ErrorKind::PermissionDenied
                    ) =>
            {
                ()
            }
            Err(err) => return Err(err),
        }
    }
    unreachable!()
}
