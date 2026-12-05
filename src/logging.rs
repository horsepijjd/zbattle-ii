use crate::config::LogConfig;
use std::fmt;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::net::IpAddr;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

pub struct Logger(Mutex<Option<LogFile>>);

struct LogFile {
    path: PathBuf,
    file: Option<File>,
    bytes: u64,
}

impl Logger {
    pub fn new(config: &LogConfig) -> io::Result<Self> {
        let file = if config.level < 4 {
            config.file.as_deref().map(LogFile::open).transpose()?
        } else {
            None
        };
        Ok(Self(Mutex::new(file)))
    }

    pub fn event(&self, config: &LogConfig, level: u8, message: fmt::Arguments<'_>) {
        if level < config.level {
            return;
        }
        let mut file = self.0.lock().unwrap();
        if !config.console && file.is_none() {
            return;
        }
        let level = ["DEBUG", "INFO", "WARNING", "ERROR"][usize::from(level)];
        let line = format!("{}Z [{level}] {message}\n", timestamp());
        if config.console {
            let _ = io::stderr().lock().write_all(line.as_bytes());
        }
        if let Some(file) = &mut *file {
            if let Err(err) = file.write(config, &line) {
                let _ = writeln!(io::stderr().lock(), "ZBattle II logging: {err}");
            }
        }
    }
}

pub fn source(config: &LogConfig, ip: IpAddr) -> String {
    if config.include_ip {
        format!(" from {ip}")
    } else {
        String::new()
    }
}

impl LogFile {
    fn open(path: &Path) -> io::Result<Self> {
        if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
            fs::create_dir_all(parent)?;
        }
        let file = OpenOptions::new().create(true).append(true).open(path)?;
        let bytes = file.metadata()?.len();
        Ok(Self {
            path: path.into(),
            file: Some(file),
            bytes,
        })
    }

    fn write(&mut self, config: &LogConfig, line: &str) -> io::Result<()> {
        let len = line.len() as u64;
        if config.backup_count > 0
            && config.max_bytes > 0
            && self.bytes > 0
            && self.bytes.saturating_add(len) >= config.max_bytes
        {
            self.file = None;
            let archive = |n| {
                let mut name = self.path.as_os_str().to_owned();
                name.push(format!(".{n}"));
                PathBuf::from(name)
            };
            for n in (1..=config.backup_count).rev() {
                let src = if n == 1 {
                    self.path.clone()
                } else {
                    archive(n - 1)
                };
                if src.exists() {
                    fs::rename(src, archive(n))?;
                }
            }
        }
        if self.file.is_none() {
            *self = Self::open(&self.path)?;
        }
        self.file.as_mut().unwrap().write_all(line.as_bytes())?;
        self.bytes += len;
        Ok(())
    }
}

fn timestamp() -> String {
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let leap = |y| y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let mut days = seconds / 86400;
    let mut year = 1970;
    while days >= 365 + u64::from(leap(year)) {
        days -= 365 + u64::from(leap(year));
        year += 1;
    }
    let months = [
        31,
        28 + u64::from(leap(year)),
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    let mut month = 1;
    for len in months {
        if days < len {
            break;
        }
        days -= len;
        month += 1;
    }
    format!(
        "{year:04}-{month:02}-{:02}T{:02}:{:02}:{:02}",
        days + 1,
        seconds / 3600 % 24,
        seconds / 60 % 60,
        seconds % 60
    )
}
