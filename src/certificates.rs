use crate::{acme::trust, http::TimedSocket};
use rustls::{client::Resumption, pki_types::ServerName, ClientConfig, ClientConnection};
use std::io;
use std::net::{IpAddr, SocketAddr, TcpStream, ToSocketAddrs};
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};

pub fn client(ca_file: Option<&Path>) -> io::Result<Arc<ClientConfig>> {
    let roots = trust::roots(ca_file)?;
    let mut config = ClientConfig::builder_with_protocol_versions(&[&rustls::version::TLS13])
        .with_root_certificates(roots)
        .with_no_client_auth();
    config.resumption = Resumption::disabled();
    Ok(Arc::new(config))
}

pub fn verify(
    config: &Arc<ClientConfig>,
    host: &str,
    port: u16,
    observed: Option<IpAddr>,
) -> io::Result<()> {
    let name = ServerName::try_from(host.to_owned()).map_err(io::Error::other)?;
    // Automatic publishers never choose where the probe connects. For a
    // registry entry the directory operator supplies the destination.
    let addresses: Vec<_> = if let Some(ip) = observed {
        vec![SocketAddr::new(ip, port)]
    } else {
        (host, port).to_socket_addrs()?.collect()
    };
    let deadline = Instant::now() + Duration::from_secs(4);
    let mut error = io::Error::other("ZLinker address did not resolve");
    for address in addresses {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            break;
        }
        let verified = (|| {
            let socket =
                TcpStream::connect_timeout(&address, remaining.min(Duration::from_secs(2)))?;
            let mut socket =
                TimedSocket::new(socket, deadline.saturating_duration_since(Instant::now()))?;
            let mut tls = ClientConnection::new(Arc::clone(config), name.clone())
                .map_err(io::Error::other)?;
            while tls.is_handshaking() {
                tls.complete_io(&mut socket)?;
            }
            Ok::<_, io::Error>(())
        })();
        match verified {
            Ok(()) => {
                if let Some(ip) = observed {
                    if !(host, port)
                        .to_socket_addrs()?
                        .any(|address| address.ip().to_canonical() == ip)
                    {
                        return Err(io::Error::other(
                            "ZLinker certificate name does not resolve to the publisher",
                        ));
                    }
                }
                return Ok(());
            }
            Err(failed) => error = failed,
        }
    }
    Err(error)
}
