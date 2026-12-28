//! M1 Linux-only in-memory probe. No S3 access.
#[cfg(not(target_os = "linux"))]
fn main() {
    panic!("Linux required")
}

#[cfg(target_os = "linux")]
fn main() -> std::io::Result<()> {
    linux::run()
}

#[cfg(target_os = "linux")]
mod linux {
    use fuser::{
        FileAttr, FileType, Filesystem, MountOption, ReplyAttr, ReplyData, ReplyEntry, ReplyOpen,
        Request, Session, consts::FOPEN_DIRECT_IO,
    };
    use std::{
        ffi::OsStr,
        io,
        time::{Duration, UNIX_EPOCH},
    };
    use tokio::{
        runtime::Handle,
        signal::unix::{SignalKind, signal},
    };
    const LENGTH: u64 = 4 * 1024 * 1024;
    struct Probe(Handle);

    fn attr(ino: u64, req: &Request<'_>) -> FileAttr {
        let root = ino == 1;
        FileAttr {
            ino,
            size: if root { 0 } else { LENGTH },
            blocks: 0,
            atime: UNIX_EPOCH,
            mtime: UNIX_EPOCH,
            ctime: UNIX_EPOCH,
            crtime: UNIX_EPOCH,
            kind: if root {
                FileType::Directory
            } else {
                FileType::RegularFile
            },
            perm: if root { 0o555 } else { 0o444 },
            nlink: if root { 2 } else { 1 },
            uid: req.uid(),
            gid: req.gid(),
            rdev: 0,
            blksize: 4096,
            flags: 0,
        }
    }

    impl Filesystem for Probe {
        fn lookup(&mut self, r: &Request<'_>, p: u64, name: &OsStr, reply: ReplyEntry) {
            match (p, name.to_str()) {
                (1, Some("data")) => reply.entry(&Duration::ZERO, &attr(2, r), 0),
                (1, Some("other")) => reply.entry(&Duration::ZERO, &attr(3, r), 0),
                _ => reply.error(libc::ENOENT),
            }
        }
        fn getattr(&mut self, r: &Request<'_>, ino: u64, _: Option<u64>, reply: ReplyAttr) {
            if (1..=3).contains(&ino) {
                reply.attr(&Duration::ZERO, &attr(ino, r))
            } else {
                reply.error(libc::ENOENT)
            }
        }
        fn open(&mut self, _: &Request<'_>, _: u64, flags: i32, reply: ReplyOpen) {
            if flags & libc::O_ACCMODE != libc::O_RDONLY {
                reply.error(libc::EROFS)
            } else {
                reply.opened(0, FOPEN_DIRECT_IO)
            }
        }
        fn read(
            &mut self,
            _: &Request<'_>,
            _: u64,
            _: u64,
            offset: i64,
            size: u32,
            _: i32,
            _: Option<u64>,
            reply: ReplyData,
        ) {
            let Ok(off) = u64::try_from(offset) else {
                return reply.error(libc::EINVAL);
            };
            let Some((a, b)) = rustfs_fuse::read_range(LENGTH, off, size) else {
                return reply.data(&[]);
            };
            println!("read {off} {size}");
            self.0.spawn(async move {
                if off == 0 {
                    tokio::time::sleep(Duration::from_millis(600)).await;
                }
                let bytes: Vec<u8> = (a..=b).map(|n| n as u8).collect();
                reply.data(&bytes);
            });
        }
    }

    pub fn run() -> io::Result<()> {
        let mount = std::env::args_os()
            .nth(1)
            .ok_or(io::ErrorKind::InvalidInput)?;
        let runtime = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()?;
        let _guard = runtime.enter();
        let signals = [
            signal(SignalKind::interrupt())?,
            signal(SignalKind::terminate())?,
        ];
        let mut session = Session::new(
            Probe(runtime.handle().clone()),
            mount,
            [
                MountOption::RO,
                MountOption::NoDev,
                MountOption::NoSuid,
                MountOption::NoExec,
                MountOption::DefaultPermissions,
            ]
            .as_slice(),
        )?;
        for mut sig in signals {
            let mut unmount = session.unmount_callable();
            runtime.spawn(async move {
                sig.recv().await;
                if let Err(e) = unmount.unmount() {
                    eprintln!("unmount: {e}");
                }
            });
        }
        session.run()
    }
}
