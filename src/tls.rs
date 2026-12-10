use crate::acme::{crypto, Issuer};
use crate::config::CertificateSource;
use crate::directory::Directory;
use crate::http::Tls;
use aws_lc_rs::digest::{digest, Digest, SHA256};
use rustls::pki_types::{pem::PemObject, CertificateDer, PrivateKeyDer};
use rustls::ServerConfig;
use std::fs;
use std::io;
use std::path::Path;
use std::sync::{Arc, RwLock};
use std::thread;
use std::time::Duration;

struct PemFiles {
    certificate: Vec<u8>,
    key: Vec<u8>,
    signature: (Digest, Digest),
}

impl PemFiles {
    fn read(certificate: &Path, key: &Path) -> io::Result<Self> {
        let certificate = fs::read(certificate)?;
        let key = fs::read(key)?;
        let signature = (digest(&SHA256, &certificate), digest(&SHA256, &key));
        Ok(Self {
            certificate,
            key,
            signature,
        })
    }

    fn load(&self) -> io::Result<ServerConfig> {
        load(&self.certificate, &self.key)
    }

    fn changed(&self, previous: &(Digest, Digest)) -> bool {
        self.signature.0.as_ref() != previous.0.as_ref()
            || self.signature.1.as_ref() != previous.1.as_ref()
    }
}

fn load(certificate: &[u8], key: &[u8]) -> io::Result<ServerConfig> {
    let chain = CertificateDer::pem_slice_iter(certificate)
        .collect::<Result<Vec<_>, _>>()
        .map_err(io::Error::other)?;
    let key = PrivateKeyDer::from_pem_slice(key).map_err(io::Error::other)?;
    ServerConfig::builder()
        .with_no_client_auth()
        .with_single_cert(chain, key)
        .map_err(io::Error::other)
}

pub fn start(
    directory: Arc<Directory>,
    host: &str,
    shared_http_port: Option<u16>,
) -> io::Result<Tls> {
    match &directory.config.https.as_ref().unwrap().source {
        CertificateSource::Acme(_) => managed(Issuer::new(directory, host, shared_http_port)),
        CertificateSource::Files { certificate, key } => {
            external(Arc::clone(&directory), certificate, key)
        }
    }
}

fn external(directory: Arc<Directory>, certificate: &Path, key: &Path) -> io::Result<Tls> {
    let pem = PemFiles::read(certificate, key)?;
    let context = Arc::new(RwLock::new(Arc::new(pem.load()?)));
    let mut signature = pem.signature;
    let shared = Arc::clone(&context);
    let certificate = certificate.to_owned();
    let key = key.to_owned();
    thread::spawn(move || loop {
        thread::sleep(Duration::from_secs(15));
        let result = PemFiles::read(&certificate, &key).and_then(|pem| {
            if pem.changed(&signature) {
                *shared.write().unwrap() = Arc::new(pem.load()?);
                signature = pem.signature;
                directory.logger.event(
                    &directory.config.logging,
                    1,
                    format_args!("Reloaded TLS certificate"),
                );
            }
            Ok(())
        });
        if let Err(err) = result {
            directory.logger.event(
                &directory.config.logging,
                3,
                format_args!("Could not reload the TLS certificate: {err}"),
            );
        }
    });
    Ok(context)
}

fn managed(issuer: Issuer) -> io::Result<Tls> {
    let options = issuer.options();
    let path = options.certificate();
    let existing = match fs::read(path) {
        Ok(pem) => match valid_managed(&pem, &options.domain) {
            Ok(pair) => Some(pair),
            Err(error) => {
                issuer.log(
                    2,
                    format_args!("Stored ACME certificate is unusable: {error}"),
                );
                None
            }
        },
        Err(error) if error.kind() == io::ErrorKind::NotFound => None,
        Err(error) => return Err(error),
    };
    let (config, mut renew_at) = match existing {
        Some(pair) => pair,
        None => issue(&issuer)?,
    };
    let context = Arc::new(RwLock::new(Arc::new(config)));
    let shared = Arc::clone(&context);
    thread::spawn(move || loop {
        let wait = renew_at.saturating_sub(crypto::now());
        if wait > 0 {
            thread::sleep(Duration::from_secs(wait.min(12 * 3600)));
            continue;
        }
        match issue(&issuer) {
            Ok((config, next)) => {
                *shared.write().unwrap() = Arc::new(config);
                renew_at = next.max(crypto::now() + 60);
            }
            Err(error) => {
                issuer.log(3, format_args!("ACME renewal failed: {error}"));
                thread::sleep(Duration::from_secs(3600));
            }
        }
    });
    Ok(context)
}

fn issue(issuer: &Issuer) -> io::Result<(ServerConfig, u64)> {
    let options = issuer.options();
    let pem = issuer.issue()?;
    let pair = valid_managed(&pem, &options.domain)?;
    crypto::write_private(&options.certificate(), &pem)?;
    issuer.log(
        1,
        format_args!("ACME certificate issued for {}", options.domain),
    );
    Ok(pair)
}

fn valid_managed(pem: &[u8], domain: &str) -> io::Result<(ServerConfig, u64)> {
    let (start, end) = crypto::cert_dates(pem, domain)?;
    if !(start..end).contains(&crypto::now()) {
        return Err(io::Error::other(
            "ACME certificate is outside its validity period",
        ));
    }
    let renew_at = end - (30 * 86400).min((end - start) / 3);
    Ok((load(pem, pem)?, renew_at))
}
