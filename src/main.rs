use clap::{Parser, Subcommand, error::ErrorKind};
use std::{path::PathBuf, process::ExitCode};
use url::{Host, Url};

#[derive(Parser)]
#[command(version, about = "RustFS client for Linux")]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Check configuration or mount an S3 bucket on Linux.
    Mount(Mount),
    /// Export interrupted edits. Supply both bucket and endpoint for read-only verification.
    Recover {
        #[arg(long)]
        staging_dir: PathBuf,
        #[arg(long)]
        export_dir: PathBuf,
        #[arg(long, requires = "endpoint")]
        bucket: Option<String>,
        #[arg(long, requires = "bucket")]
        endpoint: Option<String>,
        #[arg(long, default_value = "us-east-1")]
        region: String,
        #[arg(long, requires = "endpoint")]
        allow_http: bool,
    },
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
    /// Mount in the foreground for directory and metadata access only.
    #[arg(long, conflicts_with_all=["check_config","check_s3"])]
    directories_only: bool,
    /// Mount in the foreground with conditional, direct file reads.
    #[arg(long, conflicts_with_all=["check_config","check_s3","directories_only"])]
    read_only: bool,
    /// Experimental single-writer mode for disposable, plain objects only.
    #[arg(long, requires="staging_dir", conflicts_with_all=["read_only","check_config","check_s3","directories_only"])]
    experimental_read_write: bool,
    /// New private local directory outside the mount. Failed edits are retained here.
    #[arg(long, requires = "experimental_read_write")]
    staging_dir: Option<PathBuf>,
    /// Logical staging limit in MiB (default 256). Each object is limited to 64 MiB.
    #[arg(long, requires="experimental_read_write", value_parser=clap::value_parser!(u64).range(1..=4096))]
    staging_mib: Option<u64>,
}

impl Mount {
    fn validate(&self) -> Result<Url, &'static str> {
        let url = origin(&self.bucket, &self.region, &self.endpoint, self.allow_http)?;
        self.check_mountpoint()?;
        Ok(url)
    }
    fn check_mountpoint(&self) -> Result<(), &'static str> {
        let mut entries = self
            .mountpoint
            .read_dir()
            .map_err(|_| "mountpoint must be an existing readable directory")?;
        if entries.next().is_some() {
            return Err("mountpoint must be empty");
        }

        Ok(())
    }
}
fn origin(
    bucket: &str,
    region: &str,
    endpoint: &str,
    allow_http: bool,
) -> Result<Url, &'static str> {
    if bucket.trim().is_empty()
        || bucket.contains(['/', '\\'])
        || bucket.chars().any(char::is_whitespace)
        || matches!(bucket, "." | "..")
    {
        return Err("invalid bucket name");
    }
    if region.is_empty()
        || !region
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'-')
    {
        return Err("invalid region");
    }
    // Validate the original authority before URL normalization can hide dot segments.
    let invalid = "expected an HTTP(S) origin without credentials, path, query or fragment";
    let (_, authority) = endpoint.split_once("://").ok_or(invalid)?;
    if authority
        .strip_suffix('/')
        .unwrap_or(authority)
        .contains(['@', '/', '?', '#', '\\'])
        || endpoint
            .chars()
            .any(|c| c.is_whitespace() || c.is_control())
    {
        return Err(invalid);
    }
    let url = Url::parse(endpoint).map_err(|_| invalid)?;
    let local = match url.host().ok_or(invalid)? {
        Host::Ipv4(ip) => ip.is_loopback(),
        Host::Ipv6(ip) => ip.is_loopback(),
        Host::Domain(host) => host == "localhost",
    };
    match url.scheme() {
        "https" => {}
        "http" if allow_http && local => {}
        "http" => return Err("HTTP requires --allow-http and a loopback endpoint"),
        _ => return Err(invalid),
    }
    Ok(url)
}

fn run() -> Result<(), &'static str> {
    let cli = Cli::try_parse().unwrap_or_else(|e| match e.kind() {
        ErrorKind::DisplayHelp | ErrorKind::DisplayVersion => e.exit(),
        _ => {
            eprintln!("Invalid arguments. See rustfs-fuse mount --help.");
            std::process::exit(2)
        }
    });
    let args = match cli.command {
        Command::Mount(m) => m,
        Command::Recover {
            staging_dir,
            export_dir,
            bucket,
            endpoint,
            region,
            allow_http,
        } => {
            #[cfg(not(target_os = "linux"))]
            {
                let _ = (
                    staging_dir,
                    export_dir,
                    bucket,
                    endpoint,
                    region,
                    allow_http,
                );
                return Err("Linux required");
            }
            #[cfg(target_os = "linux")]
            return tokio::runtime::Runtime::new()
                .map_err(|_| "runtime unavailable")?
                .block_on(async {
                    let store = if let (Some(bucket), Some(endpoint)) = (bucket, endpoint) {
                        let url = origin(&bucket, &region, &endpoint, allow_http)?;
                        Some(rustfs_fuse::s3::S3Store::connect(bucket, region, &url).await)
                    } else {
                        None
                    };
                    rustfs_fuse::writeback::recover(staging_dir, export_dir, store)
                        .await
                        .map_err(|e| {
                            eprintln!("Recovery: {e}");
                            "recovery incomplete, preserve staging files"
                        })
                });
        }
    };
    let endpoint = args.validate()?;
    if args.check_s3 || args.directories_only || args.read_only || args.experimental_read_write {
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
                let preflight = store.clone();
                executor.submit(
                    deadline,
                    move || {
                        let store = preflight.clone();
                        async move { store.preflight().await }
                    },
                    move |out| {
                        let _ = tx.send(out);
                    },
                );
                rx.await.map_err(|_| "S3 task aborted")?.map_err(
                    |_| "S3 LIST failed. Check credentials, endpoint and bucket access.",
                )?;
                if let Some(dir) = args.staging_dir {
                    executor.shutdown().await;
                    #[cfg(target_os = "linux")]
                    return rustfs_fuse::writeback::serve(
                        store,
                        args.mountpoint,
                        dir,
                        args.staging_mib.unwrap_or(256) << 20,
                    )
                    .await
                    .map_err(|e| {
                        eprintln!("Experimental mount: {e}");
                        "read-write session failed"
                    });
                    #[cfg(not(target_os = "linux"))]
                    return Err("Linux required");
                }
                if args.directories_only || args.read_only {
                    #[cfg(target_os = "linux")]
                    return rustfs_fuse::mount::serve(
                        store,
                        args.mountpoint,
                        executor,
                        args.read_only,
                    )
                    .await
                    .map_err(|_| "FUSE session failed");
                    #[cfg(not(target_os = "linux"))]
                    return Err("Linux required");
                }
                executor.shutdown().await;
                Ok::<(), &'static str>(())
            })?;
        if args.check_s3 {
            println!("S3 LIST succeeded. No mount performed.");
        }
        return Ok(());
    }
    if !args.check_config {
        return Err("select --read-only, --directories-only, --check-s3 or --check-config");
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
