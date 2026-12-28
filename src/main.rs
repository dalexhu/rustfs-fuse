use clap::{Parser, Subcommand, error::ErrorKind};
use std::{path::PathBuf, process::ExitCode};
use url::{Host, Url};

#[derive(Parser)]
#[command(
    version,
    about = "Read-only RustFS client (development build, local and S3 checks only)"
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Validate a read-only mount configuration. Mounting is not yet implemented.
    Mount(Mount),
}

#[derive(clap::Args)]
struct Mount {
    bucket: String,
    mountpoint: PathBuf,
    /// S3 origin without credentials, path, query or fragment.
    #[arg(long)]
    endpoint: String,
    #[arg(long, default_value = "us-east-1")]
    region: String,
    /// Permit HTTP only on loopback for development.
    #[arg(long)]
    allow_http: bool,
    /// Perform local checks without contacting S3 or opening /dev/fuse.
    #[arg(long)]
    check_config: bool,
    /// Check bucket LIST permission using the SDK credential chain. No mount.
    #[arg(long, conflicts_with = "check_config")]
    check_s3: bool,
}

impl Mount {
    fn validate(&self) -> Result<Url, &'static str> {
        if self.bucket.trim().is_empty()
            || self.bucket.contains(['/', '\\'])
            || self.bucket.chars().any(char::is_whitespace)
            || matches!(self.bucket.as_str(), "." | "..")
        {
            return Err("invalid bucket name");
        }
        if self.region.is_empty()
            || !self
                .region
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'-')
        {
            return Err("invalid region");
        }
        // Validate the original authority before URL normalization can hide dot segments.
        let invalid = "expected an HTTP(S) origin without credentials, path, query or fragment";
        let (_, authority) = self.endpoint.split_once("://").ok_or(invalid)?;
        if authority
            .strip_suffix('/')
            .unwrap_or(authority)
            .contains(['@', '/', '?', '#', '\\'])
            || self
                .endpoint
                .chars()
                .any(|c| c.is_whitespace() || c.is_control())
        {
            return Err(invalid);
        }
        let url = Url::parse(&self.endpoint).map_err(|_| invalid)?;
        let local = match url.host().ok_or(invalid)? {
            Host::Ipv4(ip) => ip.is_loopback(),
            Host::Ipv6(ip) => ip.is_loopback(),
            Host::Domain(host) => host == "localhost",
        };
        match url.scheme() {
            "https" => {}
            "http" if self.allow_http && local => {}
            "http" => return Err("HTTP requires --allow-http and a loopback endpoint"),
            _ => return Err(invalid),
        }
        let mut entries = self
            .mountpoint
            .read_dir()
            .map_err(|_| "mountpoint must be an existing readable directory")?;
        if entries.next().is_some() {
            return Err("mountpoint must be empty");
        }
        Ok(url)
    }
}

fn run() -> Result<(), &'static str> {
    let cli = Cli::try_parse().unwrap_or_else(|e| match e.kind() {
        ErrorKind::DisplayHelp | ErrorKind::DisplayVersion => e.exit(),
        _ => {
            eprintln!("Invalid arguments. See rustfs-fuse mount --help.");
            std::process::exit(2)
        }
    });
    let Command::Mount(args) = cli.command;
    let endpoint = args.validate()?;
    if args.check_s3 {
        tokio::runtime::Runtime::new()
            .map_err(|_| "runtime unavailable")?
            .block_on(async {
                use rustfs_fuse::{executor::Executor, s3::S3Store};
                use tokio::time::{Instant, timeout_at};
                let deadline = Instant::now() + std::time::Duration::from_secs(10);
                let store = timeout_at(
                    deadline,
                    S3Store::connect(args.bucket, args.region, &endpoint),
                )
                .await
                .map_err(|_| "SDK configuration timed out")?;
                let executor = Executor::new(tokio::runtime::Handle::current(), 16, 128);
                let (tx, rx) = tokio::sync::oneshot::channel();
                executor.submit(
                    deadline,
                    move || {
                        let store = store.clone();
                        async move { store.preflight().await }
                    },
                    move |out| {
                        let _ = tx.send(out);
                    },
                );
                let result = rx.await;
                executor.shutdown().await;
                result
                    .map_err(|_| "S3 task aborted")?
                    .map_err(|_| "S3 LIST failed. Check credentials, endpoint and bucket access.")
            })?;
        println!("S3 LIST succeeded. No mount performed.");
        return Ok(());
    }
    if !args.check_config {
        return Err("mounting is not implemented yet. Use --check-config for local validation");
    }
    println!("Local configuration valid. No S3 request or mount performed.");
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}
