//! Linux read-only FUSE adapter. Each handle initializes its own snapshot at most once.
use crate::{
    coalesce::Metadata,
    directory::{Budget, DirectoryError, Snapshot},
    executor::{Executor, Failure},
    file::{Files as OpenFiles, OpenError},
    inode::{Handles, Inodes},
    namespace::{Entry, Kind, LookupError},
    s3::S3Store,
    store::{ReadStore, StoreError},
};
use fuser::{
    FileAttr, FileType, Filesystem, MountOption, ReplyAttr, ReplyData, ReplyDirectory, ReplyEmpty,
    ReplyEntry, ReplyOpen, Request, Session, consts::FOPEN_DIRECT_IO,
};
use std::{
    ffi::OsStr,
    os::unix::ffi::OsStrExt,
    path::PathBuf,
    sync::Arc,
    time::{Duration, UNIX_EPOCH},
};
use tokio::{
    signal::unix::{SignalKind, signal},
    sync::OnceCell,
    time::Instant,
};

struct Files {
    store: S3Store,
    metadata: Metadata<S3Store>,
    hints: Option<Arc<crate::hints::Hints>>,
    executor: Arc<Executor>,
    nodes: Arc<Inodes>,
    dirs: Handles<OnceCell<Snapshot>>,
    budget: Budget,
    files: Option<Arc<OpenFiles>>,
    bytes: Arc<tokio::sync::Semaphore>,
    owner: (u32, u32),
}
fn errno(e: Failure) -> i32 {
    match e {
        Failure::Busy | Failure::Store(StoreError::Throttled) => libc::EAGAIN,
        Failure::Store(StoreError::NotFound) => libc::ENOENT,
        Failure::Store(StoreError::Forbidden) => libc::EACCES,
        Failure::Store(StoreError::Timeout) => libc::ETIMEDOUT,
        Failure::Cancelled => libc::EINTR,
        _ => libc::EIO,
    }
}
fn kind(k: Kind) -> FileType {
    match k {
        Kind::Directory => FileType::Directory,
        Kind::File => FileType::RegularFile,
    }
}
fn attr(id: u64, e: &Entry, (uid, gid): (u32, u32)) -> FileAttr {
    FileAttr {
        ino: id,
        size: e.length,
        blocks: e.length.div_ceil(512),
        atime: e.modified,
        mtime: e.modified,
        ctime: e.modified,
        crtime: UNIX_EPOCH,
        kind: kind(e.kind()),
        perm: e.mode(),
        nlink: if e.kind() == Kind::Directory { 2 } else { 1 },
        uid,
        gid,
        rdev: 0,
        blksize: 4096,
        flags: 0,
    }
}
fn fill(snapshot: &Snapshot, offset: i64, mut reply: ReplyDirectory) {
    if snapshot
        .emit(offset, |row, cookie| {
            reply.add(row.ino, cookie, kind(row.kind), &row.name)
        })
        .is_ok()
    {
        reply.ok()
    } else {
        reply.error(libc::EINVAL)
    }
}
impl Filesystem for Files {
    fn destroy(&mut self) {
        // Lazy unmount can skip release. Report outstanding entries separately
        // from the post-cleanup counts so ordinary release regressions remain visible.
        let files = self.files.as_ref().map_or(0, |f| f.active_count());
        let dirs = self.dirs.active_count();
        self.dirs.close_all();
        if let Some(table) = &self.files {
            table.close_all();
        }
        if std::env::var_os("RUSTFS_FUSE_LAB_STATS").is_some() {
            eprintln!(
                "destroy outstanding_files={files} outstanding_dirs={dirs} files={} dirs={} tasks={}",
                self.files.as_ref().map_or(0, |f| f.active_count()),
                self.dirs.active_count(),
                self.executor.active_count()
            );
        }
    }
    fn lookup(&mut self, _: &Request<'_>, parent: u64, name: &OsStr, reply: ReplyEntry) {
        crate::lab_event(if parent == 1 {
            "lookup_root"
        } else {
            "lookup_child"
        });
        let Some(parent) = self.nodes.get(parent) else {
            return reply.error(libc::ESTALE);
        };
        let nodes = self.nodes.clone();
        let owner = self.owner;
        let name = name.as_bytes().to_vec();
        let store = self.metadata.clone();
        let dir = parent.clone();
        let hints = self.hints.clone();
        self.executor.submit(
            Instant::now() + Duration::from_secs(10),
            move || {
                let hints = hints.clone();
                let (store, name, dir) = (store.clone(), name.clone(), dir.clone());
                async move {
                    match dir
                        .entry
                        .lookup_with_hints(&store, &name, hints.as_deref())
                        .await
                    {
                        Err(LookupError::Store(e)) => Err(e),
                        r => Ok(r),
                    }
                }
            },
            move |out| match out {
                Err(e) => reply.error(errno(e)),
                Ok(Err(LookupError::NameTooLong)) => reply.error(libc::ENAMETOOLONG),
                Ok(Err(LookupError::NotDirectory)) => reply.error(libc::ENOTDIR),
                Ok(Err(_)) => reply.error(libc::EINVAL),
                Ok(Ok(entry)) => {
                    let Ok(node) = nodes.intern(&parent, entry.clone()) else {
                        return reply.error(libc::ENOMEM);
                    };
                    nodes.remember(&node);
                    reply.entry(&Duration::ZERO, &attr(node.id, &entry, owner), 0)
                }
            },
        );
    }
    fn forget(&mut self, _: &Request<'_>, ino: u64, n: u64) {
        self.nodes.forget(ino, n)
    }
    fn getattr(&mut self, _: &Request<'_>, ino: u64, _: Option<u64>, reply: ReplyAttr) {
        let Some(node) = self.nodes.get(ino) else {
            return reply.error(libc::ESTALE);
        };
        let owner = self.owner;
        if node.entry.kind() == Kind::Directory {
            crate::lab_event("getattr_dir");
            return reply.attr(&Duration::ZERO, &attr(ino, &node.entry, owner));
        }
        crate::lab_event("getattr_file");
        let store = self.metadata.clone();
        let key = node.entry.key().to_owned();
        let hints = self.hints.clone();
        self.executor.submit(
            Instant::now() + Duration::from_secs(10),
            move || {
                let (store, key) = (store.clone(), key.clone());
                async move { store.head(&key).await }
            },
            move |out| match out {
                Err(e) => {
                    if let Some(h) = hints {
                        h.invalidate(node.entry.key());
                    }
                    reply.error(errno(e))
                }
                Ok(meta) => {
                    let mut current = node.entry.clone();
                    current.length = meta.length;
                    if let Some(mtime) = meta.modified {
                        current.modified = mtime
                    }
                    reply.attr(&Duration::ZERO, &attr(ino, &current, owner))
                }
            },
        );
    }
    fn opendir(&mut self, _: &Request<'_>, ino: u64, _: i32, reply: ReplyOpen) {
        crate::lab_event("opendir");
        let Some(node) = self.nodes.get(ino) else {
            return reply.error(libc::ESTALE);
        };
        if node.entry.kind() != Kind::Directory {
            return reply.error(libc::ENOTDIR);
        }
        match self.dirs.open(node, OnceCell::new()) {
            Ok(id) => reply.opened(id, 0),
            Err(_) => reply.error(libc::EMFILE),
        }
    }
    fn readdir(&mut self, _: &Request<'_>, ino: u64, fh: u64, offset: i64, reply: ReplyDirectory) {
        crate::lab_event("readdir");
        let Ok(handle) = self.dirs.get(fh, ino) else {
            return reply.error(libc::EBADF);
        };
        if let Some(snap) = handle.state.get() {
            return fill(snap, offset, reply);
        }
        let nodes = self.nodes.clone();
        let store = self.store.clone();
        let budget = self.budget.clone();
        let hints = self.hints.clone();
        self.executor.submit(
            Instant::now() + Duration::from_secs(60),
            move || {
                let hints = hints.clone();
                let (nodes, store, budget, handle) =
                    (nodes.clone(), store.clone(), budget.clone(), handle.clone());
                async move {
                    let result = handle
                        .state
                        .get_or_try_init(|| async {
                            let snap = Snapshot::build_with_hints(
                                &store,
                                &nodes,
                                &handle.node,
                                budget,
                                (1000, 50000),
                                hints.as_deref(),
                            )
                            .await?;
                            if snap.skipped + snap.conflicts > 0 {
                                eprintln!(
                                    "Directory snapshot skipped={} conflicts={}",
                                    snap.skipped, snap.conflicts
                                )
                            }
                            Ok::<_, DirectoryError>(snap)
                        })
                        .await;
                    match result {
                        Ok(_) => Ok(Ok(handle)),
                        Err(DirectoryError::Store(e)) => Err(e),
                        Err(e) => Ok(Err(e)),
                    }
                }
            },
            move |out| match out {
                Err(e) => reply.error(errno(e)),
                Ok(Err(DirectoryError::TooMany)) => reply.error(libc::EOVERFLOW),
                Ok(Err(_)) => reply.error(libc::ENOMEM),
                Ok(Ok(handle)) => fill(
                    handle.state.get().expect("snapshot initialized"),
                    offset,
                    reply,
                ),
            },
        );
    }
    fn releasedir(&mut self, _: &Request<'_>, ino: u64, fh: u64, _: i32, reply: ReplyEmpty) {
        crate::lab_event("releasedir");
        if self.dirs.release(fh, ino).is_ok() {
            reply.ok()
        } else {
            reply.error(libc::EBADF)
        }
    }

    fn open(&mut self, _: &Request<'_>, ino: u64, flags: i32, reply: ReplyOpen) {
        crate::lab_event("open");
        if flags & libc::O_ACCMODE != libc::O_RDONLY || flags & (libc::O_TRUNC | libc::O_CREAT) != 0
        {
            return reply.error(libc::EROFS);
        }
        let Some(files) = self.files.clone() else {
            return reply.error(libc::EOPNOTSUPP);
        };
        let Some(node) = self.nodes.get(ino) else {
            return reply.error(libc::ESTALE);
        };
        let store = self.store.clone();
        self.executor.submit(
            Instant::now() + Duration::from_secs(10),
            move || {
                let (files, node, store) = (files.clone(), node.clone(), store.clone());
                async move {
                    match files.open(&store, node, false).await {
                        Err(OpenError::Store(e)) => Err(e),
                        result => Ok(result),
                    }
                }
            },
            move |out| match out {
                Ok(Ok(id)) => reply.opened(id, FOPEN_DIRECT_IO),
                Ok(Err(OpenError::IsDirectory)) => reply.error(libc::EISDIR),
                Ok(Err(OpenError::ReadOnly)) => reply.error(libc::EROFS),
                Ok(Err(OpenError::Table(_))) => reply.error(libc::EMFILE),
                Ok(Err(OpenError::Store(_))) => reply.error(libc::EIO),
                Err(e) => reply.error(errno(e)),
            },
        );
    }
    fn read(
        &mut self,
        _: &Request<'_>,
        ino: u64,
        fh: u64,
        offset: i64,
        size: u32,
        _: i32,
        _: Option<u64>,
        reply: ReplyData,
    ) {
        crate::lab_event("read");
        let Some(file) = self
            .files
            .as_ref()
            .and_then(|files| files.get(fh, ino).ok())
        else {
            return reply.error(libc::EBADF);
        };
        if offset < 0 || u64::from(size) > crate::s3::MAX_READ {
            return reply.error(libc::EINVAL);
        }
        let store = self.store.clone();
        let bytes = self.bytes.clone();
        self.executor.submit(
            Instant::now() + Duration::from_secs(10),
            move || {
                let (file, store, bytes) = (file.clone(), store.clone(), bytes.clone());
                async move {
                    // Reserve both the wire buffer and the validated response through reply.
                    let permit = bytes
                        .acquire_many_owned(2 * size)
                        .await
                        .expect("private semaphore");
                    let data = file.read(&store, offset as u64, size).await?;
                    Ok((data, permit))
                }
            },
            move |out| match out {
                Ok((data, _permit)) => reply.data(&data),
                Err(Failure::Store(StoreError::PreconditionFailed)) => reply.error(libc::ESTALE),
                Err(e) => reply.error(errno(e)),
            },
        );
    }
    fn release(
        &mut self,
        _: &Request<'_>,
        ino: u64,
        fh: u64,
        _: i32,
        _: Option<u64>,
        _: bool,
        reply: ReplyEmpty,
    ) {
        crate::lab_event("release");
        if self
            .files
            .as_ref()
            .is_some_and(|files| files.release(fh, ino).is_ok())
        {
            reply.ok()
        } else {
            reply.error(libc::EBADF)
        }
    }
}

pub async fn serve(
    store: S3Store,
    mountpoint: PathBuf,
    executor: Executor,
    read_only: bool,
) -> std::io::Result<()> {
    let executor = Arc::new(executor);
    let enabled = std::env::var_os("RUSTFS_FUSE_LAB_COALESCE").as_deref() == Some("1".as_ref());
    let hints = std::env::var("RUSTFS_FUSE_LAB_LIST_TTL_MS")
        .ok()
        .and_then(|n| n.parse().ok())
        .and_then(crate::hints::Hints::new)
        .map(Arc::new);
    let fs = Files {
        hints,
        metadata: Metadata::new(store.clone(), enabled),
        store,
        executor: executor.clone(),
        nodes: Arc::new(Inodes::new(100_000)),
        dirs: Handles::new(4096),
        budget: Budget::new(64 << 20),
        files: read_only.then(|| Arc::new(OpenFiles::new(4096))),
        bytes: Arc::new(tokio::sync::Semaphore::new(32 << 20)),
        // SAFETY: these functions read the calling process's effective IDs without arguments.
        owner: unsafe { (libc::geteuid(), libc::getegid()) },
    };
    let mut interrupt = signal(SignalKind::interrupt())?;
    let mut terminate = signal(SignalKind::terminate())?;
    let mut session = Session::new(
        fs,
        mountpoint,
        &[
            MountOption::RO,
            MountOption::NoDev,
            MountOption::NoSuid,
            MountOption::NoExec,
            MountOption::DefaultPermissions,
        ],
    )?;
    let mut unmount = session.unmount_callable();
    let mut runner = tokio::task::spawn_blocking(move || session.run());
    let stop = async {
        tokio::select! {
            _ = interrupt.recv() => (),
            _ = terminate.recv() => (),
        }
    };
    let result = tokio::select! {
        result = &mut runner => result,
        _ = stop => {
            unmount.unmount()?;
            runner.await
        }
    };
    if let Ok(executor) = Arc::try_unwrap(executor) {
        executor.shutdown().await;
    }
    result?
}
