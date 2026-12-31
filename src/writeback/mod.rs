//! Experimental single-session, bounded editor workspace. FUSE callbacks are
//! serialized on a blocking thread. Do not share this namespace with other writers.
mod fuse;
mod journal;
use crate::{
    namespace::component,
    s3::{MAX_READ, S3Store},
    store::{List, Range, ReadStore, StoreError},
};
pub use journal::recover;
use journal::{Intent, Phase};
use libc::{EBADF, EBUSY, EEXIST, EFBIG, EINVAL, EIO, EISDIR, ENOENT, ENOSPC, EOPNOTSUPP, ESTALE};
use std::{
    collections::BTreeMap,
    ffi::OsStr,
    fs::{self, File, OpenOptions},
    io,
    os::unix::{
        ffi::OsStrExt,
        fs::{DirBuilderExt, FileExt, OpenOptionsExt},
    },
    path::PathBuf,
    time::SystemTime,
};
use tokio::runtime::Handle;
type Result<T> = std::result::Result<T, i32>;
const FILE_LIMIT: u64 = 64 << 20;
const MAX_NODES: u64 = 16384;
const MAX_HANDLES: usize = 4096;
fn local(e: io::Error) -> i32 {
    e.raw_os_error().unwrap_or(EIO)
}
fn remote(e: StoreError) -> i32 {
    match e {
        StoreError::PreconditionFailed | StoreError::NotFound | StoreError::Service(409) => ESTALE,
        StoreError::Forbidden => libc::EACCES,
        StoreError::Timeout => libc::ETIMEDOUT,
        StoreError::Service(501) => EOPNOTSUPP,
        _ => EIO,
    }
}
struct Node {
    #[cfg(feature = "lab-timing")]
    empty_send: std::cell::Cell<Option<(Intent, journal::Prepared)>>,
    key: String,
    dir: bool,
    tag: Option<String>,
    size: u64,
    base_size: u64,
    modified: SystemTime,
    mode: u16,
    file: Option<File>,
    dirty: bool,
    failed: Option<i32>,
    linked: bool,
    #[cfg(feature = "lab-multipart")]
    changes: crate::s3::multipart::Changes,
}
impl Node {
    fn new(key: String, dir: bool) -> Self {
        Self {
            #[cfg(feature = "lab-timing")]
            empty_send: Default::default(),
            key,
            dir,
            tag: None,
            size: 0,
            base_size: 0,
            modified: SystemTime::now(),
            mode: if dir { 0o700 } else { 0o600 },
            file: None,
            dirty: false,
            failed: None,
            linked: true,
            #[cfg(feature = "lab-multipart")]
            changes: Default::default(),
        }
    }
    fn changed(&mut self, size: u64) {
        #[cfg(feature = "lab-timing")]
        self.empty_send.set(None);
        self.size = size;
        self.modified = SystemTime::now();
        self.dirty = true;
    }
    fn staged(&self) -> Result<&File> {
        self.file.as_ref().ok_or(EIO)
    }
}
struct Open {
    ino: u64,
    write: bool,
    read: bool,
}
// One volatile, clean image per lab mount. No partial file can reach recovery.
#[cfg(feature = "lab-multipart")]
struct CleanImage {
    key: String,
    tag: String,
    bytes: Vec<u8>,
}

#[cfg(feature = "lab-multipart")]
struct Parked {
    id: u64,
    stamp: (u64, u64, u64, i64, i64),
}

#[cfg(feature = "lab-multipart")]
fn stamp(m: fs::Metadata) -> (u64, u64, u64, i64, i64) {
    use std::os::unix::fs::MetadataExt;
    (m.dev(), m.ino(), m.len(), m.ctime(), m.ctime_nsec())
}

struct Workspace {
    #[cfg(feature = "lab-multipart")]
    parked: Option<Parked>,
    #[cfg(feature = "lab-multipart")]
    clean: Option<CleanImage>,
    store: S3Store,
    rt: Handle,
    root: PathBuf,
    quota: u64,
    paths: BTreeMap<String, u64>,
    nodes: BTreeMap<u64, Node>,
    handles: BTreeMap<u64, Open>,
    next: u64,
    #[cfg(feature = "lab-multipart")]
    policy: std::cell::RefCell<crate::s3::multipart::Policy>,
    cleanup_failed: bool,
}
// Normal builds do not sample the clock or enable the scheduling experiment.
struct Timer(#[cfg(feature = "lab-timing")] std::time::Instant);

impl Timer {
    fn start() -> Self {
        Self(
            #[cfg(feature = "lab-timing")]
            std::time::Instant::now(),
        )
    }
    fn ns(&self) -> u128 {
        Self::start().since(self)
    }
    fn since(&self, earlier: &Self) -> u128 {
        #[cfg(feature = "lab-timing")]
        {
            (self.0 - earlier.0).as_nanos()
        }
        #[cfg(not(feature = "lab-timing"))]
        {
            let _ = earlier;
            0
        }
    }
}

#[derive(Default)]
struct SyncTimes {
    local: [u128; 3],
    guards: u128,
    prepare: u128,
    intent: u128,
    put: u128,
    ack: u128,
    unlinked: bool,
}

struct Snapshot {
    bytes: Vec<u8>,
    digest: Option<String>,
    #[cfg(feature = "lab-timing")]
    checksum: Option<String>,
    times: [u128; 3],
}

fn eager(size: u64) -> bool {
    cfg!(feature = "lab-timing")
        && size <= MAX_READ
        && matches!(
            std::env::var("RFF_SYNC_TRACE").as_deref(),
            Ok("eager"
                | "retire"
                | "data"
                | "paired"
                | "direct"
                | "barrier"
                | "buffered"
                | "linked")
        )
}

fn pipeline() -> bool {
    cfg!(feature = "lab-timing")
        && matches!(
            std::env::var("RFF_SYNC_TRACE").as_deref(),
            Ok("pipeline"
                | "eager"
                | "retire"
                | "data"
                | "paired"
                | "direct"
                | "barrier"
                | "buffered"
                | "linked")
        )
}

// FUSE serializes mutations. The lab may overlap the draft flush with
// reading and hashing nonempty data. The caller still waits for both
// barriers and the remote guards before installing Sending.
#[cfg(feature = "lab-timing")]
fn paired_snapshot(
    file: &File,
    size: usize,
    dir: &std::path::Path,
    id: u64,
    staged: &mut Intent,
    flush: impl FnOnce(&File) -> io::Result<()> + Send,
) -> Result<(Snapshot, journal::Prepared)> {
    let early = match std::env::var("RFF_PUT_HASH").as_deref() {
        Ok("early") => size > 0,
        Ok("probe") => true, // Unfiltered control for the original timing trial.
        _ => false,
    };
    let snapshot = || -> Result<_> {
        let start = Timer::start();
        let mut bytes = vec![0; size];
        file.read_exact_at(&mut bytes, 0).map_err(local)?;
        let read = Timer::start();
        use sha2::{Digest, Sha256};
        let raw = Sha256::digest(&bytes);
        let hash = journal::digest_text(&raw);
        let checksum = (std::env::var("RFF_PUT_HASH").as_deref() == Ok("reuse"))
            .then(|| aws_smithy_types::base64::encode(raw));
        let hashed = Timer::start();
        Ok((
            bytes,
            hash,
            checksum,
            read.since(&start),
            hashed.since(&read),
        ))
    };
    let prepared = if early { None } else { Some(snapshot()?) };
    let (sync, temp, bytes, checksum, read_ns, hash_ns) =
        std::thread::scope(|scope| -> Result<_> {
            let worker = std::thread::Builder::new()
                .spawn_scoped(scope, || {
                    let started = Timer::start();
                    flush(file).map_err(local)?;
                    Ok::<_, i32>(started.ns())
                })
                .map_err(local)?;
            // No writes race this callback. Both barriers must finish even on error.
            let (bytes, hash, checksum, read_ns, hash_ns) = match prepared {
                Some(value) => value,
                None => snapshot()?,
            };
            let pending = journal::Prepared::sync(dir, id, staged, hash);
            let elapsed = worker.join().map_err(|_| EIO)??;
            Ok((elapsed, pending?, bytes, checksum, read_ns, hash_ns))
        })?;
    Ok((
        Snapshot {
            bytes,
            digest: None,
            checksum,
            times: [sync, read_ns, hash_ns],
        },
        temp,
    ))
}

fn snapshot(file: &File, size: usize) -> Result<Snapshot> {
    let start = Timer::start();
    // Only the contents and length are used to recover a draft. Keep the
    // file barrier before Sending and the independent directory barrier.
    if cfg!(feature = "lab-timing")
        && size <= MAX_READ as usize
        && matches!(
            std::env::var("RFF_SYNC_TRACE").as_deref(),
            Ok("data" | "direct" | "barrier" | "buffered" | "linked")
        )
    {
        file.sync_data().map_err(local)?;
    } else {
        file.sync_all().map_err(local)?;
    }
    let synced = Timer::start();
    let mut bytes = vec![0; size];
    file.read_exact_at(&mut bytes, 0).map_err(local)?;
    let read = Timer::start();
    let digest = cfg!(feature = "lab-timing").then(|| journal::digest(&bytes));
    Ok(Snapshot {
        bytes,
        digest,
        #[cfg(feature = "lab-timing")]
        checksum: None,
        times: [synced.since(&start), read.since(&synced), read.ns()],
    })
}

#[cfg(feature = "lab-multipart")]
fn window_snapshot(
    file: &File,
    size: usize,
    lo: usize,
    hi: usize,
    parallel: bool,
) -> Result<Snapshot> {
    if lo >= hi || hi > size {
        return Err(EIO);
    }
    if parallel {
        // The FUSE callback owns this draft until both operations finish.
        // Neither Sending nor any network mutation may precede the barrier.
        return std::thread::scope(|scope| {
            let sync = std::thread::Builder::new()
                .spawn_scoped(scope, || file.sync_all())
                .map_err(local)?;
            let draft = hash_window(file, size, lo, hi);
            sync.join().map_err(|_| EIO)?.map_err(local)?;
            draft
        });
    }
    file.sync_all().map_err(local)?;
    hash_window(file, size, lo, hi)
}

#[cfg(feature = "lab-multipart")]
fn hash_window(file: &File, size: usize, lo: usize, hi: usize) -> Result<Snapshot> {
    use sha2::{Digest, Sha256};
    let mut hash = Sha256::new();
    let mut block = vec![0; MAX_READ as usize];
    let mut bytes = Vec::with_capacity(hi - lo);
    for start in (0..size).step_by(block.len()) {
        let end = (start + block.len()).min(size);
        let slice = &mut block[..end - start];
        file.read_exact_at(slice, start as u64).map_err(local)?;
        hash.update(&*slice);
        if start < hi && end > lo {
            bytes.extend_from_slice(&slice[lo.saturating_sub(start)..hi.min(end) - start]);
        }
    }
    if bytes.len() != hi - lo {
        return Err(EIO);
    }
    Ok(Snapshot {
        bytes,
        #[cfg(feature = "lab-timing")]
        checksum: None,
        digest: Some(journal::digest_text(&hash.finalize())),
        times: [0; 3],
    })
}

impl Workspace {
    fn id(&mut self) -> u64 {
        self.next += 1;
        self.next
    }
    fn insert(&mut self, n: Node) -> Result<u64> {
        if self.nodes.len() >= MAX_NODES as usize {
            return Err(ENOSPC);
        }
        let id = self.id();
        self.paths.insert(n.key.clone(), id);
        self.nodes.insert(id, n);
        Ok(id)
    }
    fn node(&self, id: u64) -> Result<&Node> {
        self.nodes.get(&id).ok_or(ENOENT)
    }
    fn edit(&mut self, id: u64) -> Result<&mut Node> {
        self.nodes.get_mut(&id).ok_or(ENOENT)
    }
    fn child(&self, parent: u64, name: &OsStr) -> Result<String> {
        let p = self.node(parent)?;
        if !p.dir {
            return Err(libc::ENOTDIR);
        }
        let name = component(name.as_bytes()).map_err(|_| EINVAL)?;
        let key = if parent == 1 {
            name.into()
        } else {
            format!("{}/{name}", p.key)
        };
        if key.len() > 1024 {
            return Err(libc::ENAMETOOLONG);
        }
        Ok(key)
    }
    // Freeze the initial namespace and ETags. Never silently adopt a newer
    // destination between the editor's first read and its later save.
    async fn load(&mut self) -> Result<()> {
        self.insert(Node::new(String::new(), true))?;
        let mut token = None;
        for _ in 0..128 {
            let page = self
                .store
                .list(List {
                    prefix: String::new(),
                    delimiter: None,
                    limit: 1000,
                    token,
                })
                .await
                .map_err(remote)?;
            for obj in page.objects {
                let mut path = String::new();
                let mut parts = obj
                    .key
                    .strip_suffix('/')
                    .unwrap_or(&obj.key)
                    .split('/')
                    .peekable();
                while let Some(part) = parts.next() {
                    component(part.as_bytes()).map_err(|_| {
                        eprintln!(
                            "Unsupported object key {:?} in read-write namespace",
                            obj.key
                        );
                        EINVAL
                    })?;
                    if !path.is_empty() {
                        path.push('/')
                    }
                    path.push_str(part);
                    let dir = parts.peek().is_some() || obj.key.ends_with('/');
                    if let Some(id) = self.paths.get(&path) {
                        if !dir || !self.node(*id)?.dir {
                            eprintln!(
                                "Object key {:?} conflicts with existing path {:?}",
                                obj.key, path
                            );
                            return Err(EEXIST);
                        }
                        continue;
                    }
                    let mut node = Node::new(path.clone(), dir);
                    if !dir {
                        node.tag = Some(
                            obj.etag
                                .clone()
                                .filter(|s| crate::file::strong_tag(s))
                                .ok_or(EIO)?,
                        );
                        node.size = obj.length;
                        node.base_size = obj.length;
                        if let Some(t) = obj.modified {
                            node.modified = t
                        }
                    }
                    self.insert(node)?;
                }
            }
            if !page.truncated {
                return Ok(());
            }
            token = page.next_token;
        }
        Err(ENOSPC)
    }
    fn disk(&self, id: u64) -> PathBuf {
        self.root.join(format!("{id}.data"))
    }
    fn capacity(&self, id: u64, size: u64) -> Result<()> {
        if size > FILE_LIMIT {
            return Err(EFBIG);
        }
        let used: u64 = self
            .nodes
            .iter()
            .filter(|(k, n)| **k != id && n.file.is_some())
            .map(|(_, n)| n.size)
            .sum();
        if size > self.quota.saturating_sub(used) {
            return Err(ENOSPC);
        }
        Ok(())
    }
    fn plain(&self, id: u64) -> Result<()> {
        let n = self.node(id)?;
        if let Some(tag) = &n.tag {
            self.rt
                .block_on(self.store.plain_version(&n.key, tag, n.base_size))
                .map_err(remote)?;
        }
        Ok(())
    }
    fn create_stage(&self, id: u64) -> Result<File> {
        OpenOptions::new()
            .create_new(true)
            .mode(0o600)
            .read(true)
            .write(true)
            .open(self.disk(id))
            .map_err(local)
    }
    // Preserve the original base size and ETag until the conditional PUT succeeds.
    // The callbacks are serialized. Never install an empty file on a failed open.
    fn try_empty_stage(&mut self, id: u64) -> Result<bool> {
        #[cfg(feature = "lab-multipart")]
        self.evict();
        let n = self.node(id)?;
        let Some(tag) = n.tag.as_deref() else {
            return Ok(false);
        };
        if n.dir
            || n.size == 0
            || n.file.is_some()
            || n.dirty
            || n.failed.is_some()
            || !n.linked
            || self.handles.values().any(|h| h.ino == id)
        {
            return Ok(false);
        }
        self.capacity(id, n.size)?;
        // A conditional probe alone cannot authorize an empty stage.
        let checks = async {
            let (plain, probe) = tokio::join!(
                self.store.plain_version(&n.key, tag, n.base_size),
                self.store.can_skip_body(&n.key, tag)
            );
            plain.and(probe).map_err(remote)
        };
        if eager(n.size) {
            // Only the private .next can exist before both remote guards pass.
            let intent = self.intent(id, None)?;
            let dir = self.root.clone();
            let started = Timer::start();
            let ((skip, remote_ns), prepared) = self.rt.block_on(async {
                tokio::join!(
                    async { (checks.await, started.ns()) },
                    tokio::task::spawn_blocking(move || {
                        let local = Timer::start();
                        let result = journal::Prepared::write(&dir, id, &intent);
                        (result, local.ns())
                    })
                )
            });
            if !skip? {
                return Ok(false);
            }
            let (prepared, temp_ns) = prepared.map_err(|_| EIO)?;
            let overlap_ns = started.ns();
            let prepared = prepared?;
            #[cfg(feature = "lab-timing")]
            let ahead = if self.store.identity().0.trim_end_matches('/') == "http://127.0.0.1:9080"
                && self.store.identity().1.starts_with("rff-")
                && std::env::var("RFF_SYNC_TRACE").as_deref() == Ok("linked")
                && std::env::var("RFF_PUT_HASH").as_deref() == Ok("ahead")
            {
                let dir = self.root.clone();
                let intent = self.intent(id, None)?;
                Some(
                    self.rt
                        .spawn_blocking(move || journal::Prepared::empty_send(&dir, intent)),
                )
            } else {
                None
            };
            let installed = self.install_prepared(id, Some(prepared));
            #[cfg(feature = "lab-timing")]
            if let Some(worker) = ahead {
                // This is speculative. Failure falls back to a fresh Sending at fsync.
                let candidate = self.rt.block_on(worker).ok().and_then(Result::ok);
                if installed.is_ok() {
                    self.node(id)?.empty_send.set(candidate);
                }
            }
            installed?;
            if std::env::var("RFF_OPEN_TRACE").as_deref() == Ok("1") {
                let install_ns = started.ns() - overlap_ns;
                eprintln!("open_ns {remote_ns} {temp_ns} {overlap_ns} {install_ns}");
            }
        } else {
            if !self.rt.block_on(checks)? {
                return Ok(false);
            }
            self.install_empty_stage(id)?;
        }
        Ok(true)
    }
    fn install_empty_stage(&mut self, id: u64) -> Result<()> {
        self.install_prepared(id, None)
    }
    fn install_prepared(&mut self, id: u64, prepared: Option<journal::Prepared>) -> Result<()> {
        let file = self.create_stage(id)?;
        let result = match prepared {
            Some(temp) => temp.install(&self.root, id),
            None => self.begin(id),
        };
        if let Err(code) = result {
            drop(file);
            if fs::remove_file(self.disk(id)).is_err() {
                self.cleanup_failed = true;
            }
            self.edit(id)?.failed = Some(code);
            return Err(code);
        }
        let n = self.edit(id)?;
        n.file = Some(file);
        #[cfg(feature = "lab-multipart")]
        n.changes.invalidate();
        n.changed(0);
        Ok(())
    }
    // Independent read and sync controls for the loopback multipart lab.
    fn batch_option(&self, choices: &[&str]) -> bool {
        cfg!(feature = "lab-multipart")
            && self.store.identity().0.trim_end_matches('/') == "http://127.0.0.1:9080"
            && self.store.identity().1.starts_with("rff-")
            && std::env::var("RFF_BATCH_READ").is_ok_and(|v| choices.contains(&v.as_str()))
    }
    #[cfg(feature = "lab-multipart")]
    fn reuse_clean(&mut self, id: u64) -> Result<bool> {
        let Some(image) = self.clean.take() else {
            return Ok(false);
        };
        let n = self.node(id)?;
        if n.key != image.key
            || n.tag.as_ref() != Some(&image.tag)
            || n.size != image.bytes.len() as u64
            || n.size != n.base_size
            || !n.linked
            || n.dirty
            || n.failed.is_some()
            || !self.batch_option(&["reuse"])
        {
            return Ok(false);
        }
        let allowed = self
            .rt
            .block_on(async {
                let (guard, probe) = tokio::join!(
                    self.store.plain_version(&n.key, &image.tag, n.size),
                    self.store.can_skip_body(&n.key, &image.tag)
                );
                guard.and(probe)
            })
            .map_err(remote)?;
        if !allowed {
            return Ok(false);
        }
        let file = self.create_stage(id)?;
        if let Err(e) = file.write_all_at(&image.bytes, 0) {
            let _ = fs::remove_file(self.disk(id));
            return Err(local(e));
        }
        self.edit(id)?.file = Some(file);
        Ok(true)
    }

    // Keep one closed clean file in its existing quota slot. Never park dirty
    // or failed drafts. The normal discard path still runs during destroy.
    #[cfg(feature = "lab-multipart")]
    fn evict(&mut self) {
        if let Some(old) = self.parked.take() {
            self.discard(old.id);
        }
    }

    #[cfg(feature = "lab-multipart")]
    fn park(&mut self, id: u64) -> bool {
        if !self.batch_option(&["park"]) || self.handles.values().any(|h| h.ino == id) {
            return false;
        }
        self.evict();
        let Some(n) = self.nodes.get(&id) else {
            return false;
        };
        if !n.linked
            || n.dirty
            || n.failed.is_some()
            || n.tag.is_none()
            || n.size != n.base_size
            || n.size < 8 * MAX_READ
        {
            return false;
        }
        let Some(meta) = n.file.as_ref().and_then(|f| f.metadata().ok()) else {
            return false;
        };
        if meta.len() != n.size {
            return false;
        }
        self.parked = Some(Parked {
            id,
            stamp: stamp(meta),
        });
        true
    }

    #[cfg(feature = "lab-multipart")]
    fn resume_parked(&mut self, id: u64) -> Result<()> {
        let Some(old) = self.parked.take() else {
            return Ok(());
        };
        let result = (|| {
            if old.id != id {
                return Ok(false);
            }
            let n = self.node(id)?;
            if !n.linked
                || n.dirty
                || n.failed.is_some()
                || n.size != n.base_size
                || stamp(fs::symlink_metadata(self.disk(id)).map_err(local)?) != old.stamp
            {
                // Local damage is not a stale remote lookup. Do not invite VFS retries.
                return Err(EIO);
            }
            let tag = n.tag.as_deref().ok_or(ESTALE)?;
            self.rt
                .block_on(async {
                    let (guard, probe) = tokio::join!(
                        self.store.plain_version(&n.key, tag, n.size),
                        self.store.can_skip_body(&n.key, tag)
                    );
                    guard.and(probe)
                })
                .map_err(remote)
        })();
        if result != Ok(true) {
            self.discard(old.id);
        }
        result.map(|_| ())
    }

    fn stage(&mut self, id: u64) -> Result<()> {
        #[cfg(feature = "lab-multipart")]
        self.resume_parked(id)?;
        let n = self.node(id)?;
        if n.dir {
            return Err(EISDIR);
        }
        if n.file.is_some() {
            return Ok(());
        }
        self.capacity(id, n.size)?;
        #[cfg(feature = "lab-multipart")]
        if self.reuse_clean(id)? {
            return Ok(());
        }
        #[cfg(feature = "lab-multipart")]
        let n = self.node(id)?;
        // One bounded If-Match read may overlap read-only checks. Never create
        // or expose a local stage until all remote conditions have passed.
        let first = if eager(n.size)
            && n.size > 0
            && let Some(tag) = &n.tag
        {
            let (guard, read) = self.rt.block_on(async {
                tokio::join!(
                    self.store.plain_version(&n.key, tag, n.base_size),
                    self.store.range(Range {
                        key: n.key.clone(),
                        if_match: tag.clone(),
                        start: 0,
                        end_inclusive: n.size - 1
                    })
                )
            });
            guard.map_err(remote)?;
            let r = read.map_err(remote)?;
            if r.content_range != Some(format!("bytes 0-{}/{}", n.size - 1, n.size))
                || r.body.len() as u64 != n.size
            {
                return Err(ESTALE);
            }
            Some(r.body)
        } else {
            self.plain(id)?;
            None
        };
        let path = self.disk(id);
        let f = self.create_stage(id)?;
        let result = (|| {
            if let Some(body) = first {
                return f.write_all_at(&body, 0).map_err(local);
            }
            let (width, chunk) =
                if self.batch_option(&["wide", "read16"]) && n.size >= 16 * MAX_READ {
                    // One request at a time retains the existing 16 MiB batch cap.
                    (1, 16 * MAX_READ)
                } else if self.batch_option(&["1", "parallel", "reuse", "park"])
                    && n.size >= 8 * MAX_READ
                {
                    (2, 8 * MAX_READ)
                } else {
                    (if pipeline() { 4 } else { 1 }, MAX_READ)
                };
            for cursor in (0..n.size).step_by(width * chunk as usize) {
                let end = (cursor + width as u64 * chunk).min(n.size);
                let tag = n.tag.clone().ok_or(EIO)?;
                let reads = (cursor..end).step_by(chunk as usize).map(|start| {
                    let last = (start + chunk).min(end) - 1;
                    let future = self.store.bounded_range(
                        Range {
                            key: n.key.clone(),
                            if_match: tag.clone(),
                            start,
                            end_inclusive: last,
                        },
                        chunk,
                    );
                    async move { (start, last, future.await) }
                });
                for (start, last, response) in
                    self.rt.block_on(futures_util::future::join_all(reads))
                {
                    let r = response.map_err(remote)?;
                    if r.content_range != Some(format!("bytes {start}-{last}/{}", n.size))
                        || r.body.len() as u64 != last - start + 1
                    {
                        return Err(ESTALE);
                    }
                    f.write_all_at(&r.body, start).map_err(local)?;
                }
            }
            Ok(())
        })();
        if let Err(e) = result {
            let _ = fs::remove_file(path);
            return Err(e);
        }
        self.edit(id)?.file = Some(f);
        Ok(())
    }
    fn writer(&self, id: u64) -> bool {
        self.handles.values().any(|h| h.ino == id && h.write)
    }
    fn handle(&self, id: u64, fh: u64) -> Result<&Open> {
        self.handles.get(&fh).filter(|h| h.ino == id).ok_or(EBADF)
    }
    fn acquire(&mut self, id: u64, flags: i32) -> Result<u64> {
        if self.handles.len() >= MAX_HANDLES {
            return Err(libc::EMFILE);
        }
        let write = flags & libc::O_ACCMODE != libc::O_RDONLY;
        if write && self.writer(id) {
            return Err(EBUSY);
        }
        if !self.node(id)?.linked {
            return Err(ESTALE);
        }
        if write && let Some(e) = self.node(id)?.failed {
            return Err(e);
        }
        if flags & libc::O_TRUNC != 0 {
            if !write {
                return Err(libc::EACCES);
            }
            if !self.try_empty_stage(id)? {
                self.resize(id, 0)?;
            }
        } else {
            self.stage(id)?;
        }
        let fh = self.id();
        self.handles.insert(
            fh,
            Open {
                ino: id,
                write,
                read: flags & libc::O_ACCMODE != libc::O_WRONLY,
            },
        );
        Ok(fh)
    }
    // Once part of an edit failed, never publish the truncated prefix on close.
    fn check_edit<T>(&mut self, id: u64, result: Result<T>) -> Result<T> {
        if let Err(e) = &result
            && let Some(n) = self.nodes.get_mut(&id)
            && n.dirty
        {
            n.failed.get_or_insert(*e);
        }
        result
    }
    fn resize(&mut self, id: u64, size: u64) -> Result<()> {
        #[cfg(feature = "lab-multipart")]
        if self.parked.as_ref().is_some_and(|p| p.id != id) {
            self.evict();
        }
        self.capacity(id, size)?;
        self.stage(id)?;
        self.begin(id)?;
        let n = self.edit(id)?;
        if let Some(e) = n.failed {
            return Err(e);
        }
        if let Err(e) = n.staged()?.set_len(size) {
            let code = local(e);
            n.failed = Some(code);
            return Err(code);
        }
        #[cfg(feature = "lab-multipart")]
        n.changes.invalidate();
        n.changed(size);
        Ok(())
    }
    fn write_at(&mut self, id: u64, fh: u64, offset: u64, data: &[u8]) -> Result<u32> {
        if !self.handle(id, fh)?.write {
            return Err(EBADF);
        }
        if data.is_empty() {
            return Ok(0);
        }
        let end = offset.checked_add(data.len() as u64).ok_or(EFBIG)?;
        #[cfg(feature = "lab-multipart")]
        self.evict();
        self.capacity(id, end.max(self.node(id)?.size))?;
        self.begin(id)?;
        let n = self.edit(id)?;
        if let Some(e) = n.failed {
            return Err(e);
        }
        let len = match n.staged()?.write_at(data, offset) {
            Ok(written) => written,
            Err(e) => {
                let code = local(e);
                n.failed = Some(code);
                return Err(code);
            }
        };
        if len != data.len() {
            n.changed(n.size.max(offset + len as u64));
            return Err(ENOSPC);
        }
        #[cfg(feature = "lab-multipart")]
        n.changes.mark(offset as usize, len);
        n.changed(n.size.max(offset + len as u64));
        Ok(len as u32)
    }
    fn publish(&self, id: u64, intent: &mut Intent, times: &mut SyncTimes) -> Result<String> {
        let tag = intent.base.clone();
        let key = intent.key.clone();
        let n = self.node(id)?;
        let f = n.staged()?;
        let size = n.size as usize;
        // The FUSE callback serializes edits. Only read-only guards may overlap
        // the local snapshot. Rename stays serial in all timing modes.
        #[cfg(feature = "lab-multipart")]
        let window = if tag.is_some()
            && n.key == key
            && n.size == n.base_size
            && n.changes.eligible(size)
            && self.store.lab_copy_enabled(&key)
            && matches!(
                std::env::var("RUSTFS_FUSE_LAB_COPY").as_deref(),
                Ok("w17-wave" | "w17-dsync")
            ) {
            let mut dirty = n
                .changes
                .transfer(size, true, true)
                .into_iter()
                .filter(|r| r.2);
            match (dirty.next(), dirty.next()) {
                (Some((lo, hi, _)), None) => Some((lo, hi)),
                _ => None,
            }
        } else {
            None
        };
        #[cfg(not(feature = "lab-multipart"))]
        let window: Option<(usize, usize)> = None;
        let parallel_sync = self.batch_option(&["wide", "parallel"])
            && size >= 16 * MAX_READ as usize
            && n.key == key;
        let prepare = window.is_some() || (pipeline() && n.key == key) || parallel_sync;
        let overlap = cfg!(feature = "lab-timing")
            && n.key == key
            && (prepare || size <= MAX_READ as usize)
            && !matches!(
                std::env::var("RFF_SYNC_TRACE").as_deref(),
                Ok("serial" | "journal")
            );
        let prefix = format!("{key}/");
        let guards = async {
            let start = Timer::start();
            // Rename separately checks both keys before entering publish.
            let check = async {
                if n.key == key
                    && let Some(base) = tag.as_deref()
                {
                    self.store.plain_version(&key, base, n.base_size).await?;
                }
                Ok::<_, StoreError>(())
            };
            let (plain, page) = tokio::join!(
                check,
                self.store.list(List {
                    prefix,
                    delimiter: None,
                    limit: 1,
                    token: None,
                })
            );
            plain?;
            let page = page?;
            if !page.objects.is_empty() || page.truncated {
                return Err(StoreError::PreconditionFailed);
            }
            Ok(start.ns())
        };
        let started = Timer::start();
        let mut pending = None;
        let (draft, guards_ns) = if prepare {
            let file = f.try_clone().map_err(local)?;
            let dir = self.root.clone();
            let mut staged = intent.clone();
            #[cfg(feature = "lab-timing")]
            let small_base = n.base_size <= MAX_READ;
            #[cfg(feature = "lab-timing")]
            let pool = size == 0
                && small_base
                && staged.base.is_some()
                && n.key == key
                && self.store.identity().0.trim_end_matches('/') == "http://127.0.0.1:9080"
                && self.store.identity().1.starts_with("rff-")
                && std::env::var("RFF_SYNC_TRACE").as_deref() == Ok("linked")
                && matches!(
                    std::env::var("RFF_PUT_HASH").as_deref(),
                    Ok("pool" | "ahead")
                );
            #[cfg(feature = "lab-timing")]
            let ahead = n.empty_send.take();
            let (result, remote_result) = self.rt.block_on(async {
                // No nested blocking-pool waits. Join both barriers even on a failed guard.
                #[cfg(feature = "lab-timing")]
                if pool {
                    let (flush, record, remote_result) = tokio::join!(
                        tokio::task::spawn_blocking(move || {
                            let start = Timer::start();
                            file.sync_data().map_err(local)?;
                            Ok::<_, i32>(start.ns())
                        }),
                        tokio::task::spawn_blocking(move || {
                            let start = Timer::start();
                            let hash = journal::digest(&[]);
                            let elapsed = start.ns();
                            let temp = if let Some((saved, temp)) = ahead {
                                let mut expected = staged.clone();
                                expected.set_empty_send(hash);
                                if saved != expected {
                                    return Err(EIO);
                                }
                                staged = saved;
                                eprintln!("prebuilt empty Sending");
                                temp
                            } else {
                                journal::Prepared::sync(&dir, id, &mut staged, hash)?
                            };
                            Ok::<_, i32>((staged, temp, elapsed))
                        }),
                        guards
                    );
                    let result = flush.and_then(|sync| {
                        record.map(|r| {
                            let sync = sync?;
                            let (staged, temp, hash) = r?;
                            Ok((
                                Snapshot {
                                    bytes: vec![],
                                    digest: None,
                                    checksum: None,
                                    times: [sync, 0, hash],
                                },
                                staged,
                                temp,
                            ))
                        })
                    });
                    return (result, remote_result);
                }
                tokio::join!(
                    tokio::task::spawn_blocking(move || -> Result<_> {
                        #[cfg(feature = "lab-timing")]
                        if window.is_none()
                            && size <= MAX_READ as usize
                            && staged.base.is_some()
                            && small_base
                            && matches!(
                                std::env::var("RFF_SYNC_TRACE").as_deref(),
                                Ok("paired" | "barrier" | "buffered" | "linked")
                            )
                        {
                            let (draft, temp) = paired_snapshot(
                                &file,
                                size,
                                &dir,
                                id,
                                &mut staged,
                                File::sync_data,
                            )?;
                            return Ok((draft, staged, temp));
                        }
                        #[cfg(feature = "lab-multipart")]
                        let mut draft = match window {
                            Some((lo, hi)) => window_snapshot(&file, size, lo, hi, parallel_sync)?,
                            None if parallel_sync => window_snapshot(&file, size, 0, size, true)?,
                            None => snapshot(&file, size)?,
                        };
                        #[cfg(not(feature = "lab-multipart"))]
                        let mut draft = snapshot(&file, size)?;
                        let hash = draft.digest.take().ok_or(EIO)?;
                        let temp = journal::Prepared::sync(&dir, id, &mut staged, hash)?;
                        Ok((draft, staged, temp))
                    }),
                    guards
                )
            });
            let (draft, staged, temp) = result.map_err(|_| EIO)??;
            let elapsed = remote_result.map_err(remote)?;
            *intent = staged;
            pending = Some(temp);
            (draft, elapsed)
        } else if overlap {
            let file = f.try_clone().map_err(local)?;
            let (local_result, remote_result) = self.rt.block_on(async {
                tokio::join!(
                    tokio::task::spawn_blocking(move || snapshot(&file, size)),
                    guards
                )
            });
            (
                local_result.map_err(|_| EIO)??,
                remote_result.map_err(remote)?,
            )
        } else {
            (
                snapshot(f, size)?,
                self.rt.block_on(guards).map_err(remote)?,
            )
        };
        times.prepare = started.ns();
        times.guards = guards_ns;
        times.local = draft.times;
        let data = draft.bytes;
        // Outside the timing lab, hash only after the guards have passed.
        let started = Timer::start();
        if let Some(temp) = pending {
            temp.install(&self.root, id)?;
        } else {
            let hash = draft.digest.unwrap_or_else(|| journal::digest(&data));
            self.sending(id, intent, hash, Phase::Sending)?;
        }
        times.intent = started.ns();
        #[cfg(feature = "lab-multipart")]
        let eligible = tag.is_some()
            && n.key == key
            && n.size == n.base_size
            && n.changes.eligible(size)
            && self.store.lab_copy_enabled(&key);
        #[cfg(feature = "lab-multipart")]
        let smart = eligible && std::env::var("RUSTFS_FUSE_LAB_COPY").as_deref() == Ok("w17-smart");
        #[cfg(feature = "lab-multipart")]
        let decision = if smart {
            self.policy.borrow().choose(data.len(), n.changes)
        } else {
            None
        };
        #[cfg(feature = "lab-multipart")]
        if let Some(base) = tag.as_deref()
            && eligible
            && (!smart || decision.as_ref().is_some_and(|d| d.copy))
        {
            let mut local_error = None;
            let result = self.rt.block_on(self.store.replace_parts(
                &key,
                base,
                crate::s3::multipart::Payload {
                    bytes: &data,
                    offset: window.map_or(0, |w| w.0),
                    size,
                },
                n.changes,
                |progress| {
                    self.checkpoint_parts(id, intent, progress).map_err(|code| {
                        local_error = Some(code);
                        StoreError::InvalidResponse
                    })
                },
            ));
            let etag = result.map_err(|e| local_error.unwrap_or_else(|| remote(e)))?;
            self.acknowledge(id, intent, etag.clone())?;
            if let Some(d) = decision {
                self.policy.borrow_mut().record(d);
            }
            return Ok(etag);
        }
        // A partial snapshot must never reach the whole-object PUT path.
        if window.is_some() || data.len() != size {
            return Err(EIO);
        }
        let started = Timer::start();
        let tag = self
            .rt
            .block_on(self.store.put_version(
                &key,
                tag.as_deref(),
                data,
                #[cfg(feature = "lab-timing")]
                draft.checksum,
            ))
            .map_err(remote)?;
        times.put = started.ns();
        let started = Timer::start();
        if cfg!(feature = "lab-timing")
            && n.key == key
            && intent.base.is_some()
            && n.base_size <= MAX_READ
            && size <= MAX_READ as usize
            && matches!(
                std::env::var("RFF_SYNC_TRACE").as_deref(),
                Ok("retire" | "data" | "paired" | "direct" | "barrier" | "buffered" | "linked")
            )
        {
            self.unlink_confirmed(id, intent, tag.clone())?;
            times.unlinked = true;
        } else {
            self.acknowledge(id, intent, tag.clone())?;
        }
        times.ack = started.ns();
        #[cfg(feature = "lab-multipart")]
        if let Some(d) = decision {
            self.policy.borrow_mut().record(d);
        }
        Ok(tag)
    }
    fn commit(&mut self, id: u64) -> Result<()> {
        let n = self.node(id)?;
        if let Some(e) = n.failed {
            return Err(e);
        }
        if !n.dirty {
            return Ok(());
        }
        #[cfg(feature = "lab-multipart")]
        let retain = self.batch_option(&["reuse"]) && n.linked && n.size >= 8 * MAX_READ;
        let mut intent = self.intent(id, None)?;
        let mut times = SyncTimes::default();
        let result = self.publish(id, &mut intent, &mut times);
        if let Err(e) = result {
            self.fail(id, &mut intent, e)
        }
        let result = result.and_then(|tag| {
            let started = Timer::start();
            if times.unlinked {
                if let Err(code) = self.sync_retirement() {
                    self.fail(id, &mut intent, code);
                    return Err(code);
                }
            } else {
                self.finish(id)?;
            }
            if cfg!(feature = "lab-timing")
                && times.put > 0
                && let Ok(mode) = std::env::var("RFF_SYNC_TRACE")
                && matches!(
                    mode.as_str(),
                    "serial"
                        | "overlap"
                        | "journal"
                        | "pipeline"
                        | "eager"
                        | "retire"
                        | "data"
                        | "paired"
                        | "direct"
                        | "barrier"
                        | "buffered"
                        | "linked"
                )
            {
                let finish = started.ns();
                let [sync, read, hash] = times.local;
                eprintln!(
                    "sync_ns {mode} {sync} {read} {hash} {} {} {} {} {} {finish}",
                    times.guards, times.prepare, times.intent, times.put, times.ack
                );
            }
            Ok(tag)
        });
        let n = self.edit(id)?;
        match result {
            Ok(tag) => {
                n.tag = Some(tag);
                n.base_size = n.size;
                n.dirty = false;
                #[cfg(feature = "lab-multipart")]
                {
                    n.changes = Default::default();
                    // Charge the optional copy to fsync. A cache miss or local read
                    // failure after acknowledgement must not undo a successful save.
                    self.clean = if retain {
                        let mut bytes = Vec::new();
                        let len = n.size as usize;
                        bytes.try_reserve_exact(len).ok().and_then(|_| {
                            bytes.resize(len, 0);
                            n.file.as_ref()?.read_exact_at(&mut bytes, 0).ok()?;
                            Some(CleanImage {
                                key: n.key.clone(),
                                tag: n.tag.clone()?,
                                bytes,
                            })
                        })
                    } else {
                        None
                    };
                }
                Ok(())
            }
            Err(e) => {
                n.failed = Some(e);
                Err(e)
            }
        }
    }
    fn sync(&mut self, id: u64, fh: u64) -> Result<()> {
        if self.handle(id, fh)?.write {
            self.commit(id)
        } else {
            Ok(())
        }
    }
    fn retain_name(&self, id: u64) {
        if let Some(n) = self.nodes.get(&id)
            && n.dirty
        {
            // Raw key bytes, never a filesystem path. This is for manual export only.
            if let Ok(mut f) = OpenOptions::new()
                .create_new(true)
                .write(true)
                .mode(0o600)
                .open(self.root.join(format!("{id}.key")))
            {
                use std::io::Write;
                let _ = f.write_all(n.key.as_bytes()).and_then(|_| f.sync_all());
            }
        }
    }
    fn discard(&mut self, id: u64) {
        if self.handles.values().any(|h| h.ino == id) {
            return;
        }
        if let Some(n) = self.nodes.get_mut(&id)
            && !n.dirty
            && n.failed.is_none()
        {
            if n.file.take().is_some() {
                let _ = fs::remove_file(self.disk(id));
            }
            if !self.nodes[&id].linked {
                self.nodes.remove(&id);
            }
        }
    }
    fn remove(&mut self, key: &str) -> Result<()> {
        let id = *self.paths.get(key).ok_or(ENOENT)?;
        let n = self.node(id)?;
        if n.dir {
            return Err(EISDIR);
        }
        if self.writer(id) || n.dirty || n.failed.is_some() {
            return Err(EBUSY);
        }
        self.plain(id)?;
        let tag = n.tag.clone().ok_or(EIO)?;
        self.stage(id)?;
        let mut intent = self.intent(id, None)?;
        let f = self.node(id)?.staged()?;
        f.sync_all().map_err(local)?;
        let mut data = vec![0; self.node(id)?.size as usize];
        f.read_exact_at(&mut data, 0).map_err(local)?;
        if let Err(e) = self.sending(id, &mut intent, journal::digest(&data), Phase::Deleting) {
            self.edit(id)?.failed = Some(e);
            return Err(e);
        }
        if let Err(e) = self
            .rt
            .block_on(self.store.delete_version(key, &tag))
            .map_err(remote)
        {
            self.fail(id, &mut intent, e);
            self.edit(id)?.failed = Some(e);
            return Err(e);
        }
        if let Err(e) = self.finish(id) {
            self.edit(id)?.failed = Some(e);
            return Err(e);
        }
        self.paths.remove(key);
        self.edit(id)?.linked = false;
        self.discard(id);
        Ok(())
    }
    fn replace(&mut self, from: String, to: String, flags: u32) -> Result<()> {
        if flags & !libc::RENAME_NOREPLACE != 0 {
            return Err(EOPNOTSUPP);
        }
        let id = *self.paths.get(&from).ok_or(ENOENT)?;
        if self.node(id)?.dir {
            return Err(EISDIR);
        }
        if from == to {
            return Ok(());
        }
        let dest = self.paths.get(&to).copied();
        if let Some(d) = dest {
            if flags != 0 {
                return Err(EEXIST);
            }
            let old = self.node(d)?;
            if old.dir {
                return Err(EISDIR);
            }
            if old.dirty || old.failed.is_some() || self.writer(d) {
                return Err(EBUSY);
            }
            self.plain(d)?;
        }
        if self.writer(id) || self.node(id)?.dirty || self.node(id)?.failed.is_some() {
            return Err(EBUSY);
        }
        self.plain(id)?;
        self.stage(id)?;
        let src = self.node(id)?.tag.clone().ok_or(EIO)?;
        let mut intent = self.intent(id, Some(&to))?;
        let new = match self.publish(id, &mut intent, &mut SyncTimes::default()) {
            Ok(tag) => tag,
            Err(e) => {
                if intent.phase == Phase::Sending || intent.phase == Phase::Cleanup {
                    self.fail(id, &mut intent, e);
                    self.edit(id)?.failed = Some(e);
                } else {
                    self.discard(id)
                }
                return Err(e);
            }
        };
        if let Some(d) = dest {
            self.edit(d)?.linked = false;
            self.discard(d);
        }
        self.paths.remove(&from);
        self.paths.insert(to.clone(), id);
        let n = self.edit(id)?;
        n.key = to;
        n.tag = Some(new);
        n.base_size = n.size;
        if let Err(e) = self.rt.block_on(self.store.delete_version(&from, &src)) {
            self.edit(id)?.failed = Some(remote(e));
            self.cleanup_failed = true;
            eprintln!(
                "Destination committed, source cleanup failed. Inspect the bucket before remounting."
            );
            // The destination already changed. ESTALE can cause VFS to retry rename
            // against the now-absent old path and mask partial success as ENOENT.
            return Err(EIO);
        }
        if let Err(e) = self.finish(id) {
            self.edit(id)?.failed = Some(e);
            return Err(e);
        }
        self.discard(id);
        Ok(())
    }
}
pub async fn serve(store: S3Store, mount: PathBuf, stage: PathBuf, quota: u64) -> io::Result<()> {
    use fuser::{MountOption, Session};
    use tokio::signal::unix::{SignalKind, signal};
    let parent = stage
        .parent()
        .filter(|v| !v.as_os_str().is_empty())
        .unwrap_or(std::path::Path::new("."))
        .canonicalize()?;
    if parent.starts_with(mount.canonicalize()?) {
        return Err(io::Error::other("staging inside mount"));
    }
    let root = parent.join(
        stage
            .file_name()
            .ok_or_else(|| io::Error::other("invalid staging path"))?,
    );
    store.check_unversioned().await.map_err(|err| match err {
        StoreError::Service(501) => io::Error::other("versioned or suspended bucket unsupported"),
        _ => io::Error::other(
            "cannot verify bucket versioning, check GetBucketVersioning permission",
        ),
    })?;
    let mut workspace = Workspace {
        store,
        rt: Handle::current(),
        root: root.clone(),
        quota,
        paths: BTreeMap::new(),
        nodes: BTreeMap::new(),
        handles: BTreeMap::new(),
        next: 0,
        #[cfg(feature = "lab-multipart")]
        policy: Default::default(),
        #[cfg(feature = "lab-multipart")]
        clean: None,
        #[cfg(feature = "lab-multipart")]
        parked: None,
        cleanup_failed: false,
    };
    workspace
        .load()
        .await
        .map_err(io::Error::from_raw_os_error)?;
    fs::DirBuilder::new().mode(0o700).create(&root)?;
    let guard = File::open(&root)?;
    guard
        .try_lock()
        .map_err(|_| io::Error::other("staging busy"))?;
    File::open(root.parent().unwrap())?.sync_all()?;
    let mut interrupt = signal(SignalKind::interrupt())?;
    let mut terminate = signal(SignalKind::terminate())?;
    let mut session = Session::new(
        workspace,
        mount,
        &[
            MountOption::RW,
            MountOption::NoDev,
            MountOption::NoSuid,
            MountOption::NoExec,
            MountOption::DefaultPermissions,
        ],
    )?;
    let mut unmount = session.unmount_callable();
    let mut runner = tokio::task::spawn_blocking(move || session.run());
    tokio::select! {
        result=&mut runner=>result??,
        _=async{tokio::select!{_=interrupt.recv()=>(),_=terminate.recv()=>()}}=>{unmount.unmount()?;runner.await??;}
    }
    fs::remove_dir(root)
        .map_err(|_| io::Error::other("staged files remain, inspect the staging directory"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;
    async fn workspace(dir: &tempfile::TempDir) -> Workspace {
        let endpoint = url::Url::parse("http://127.0.0.1:1").unwrap();
        // Empty namespace, local operations only. No SDK request is required.
        let store = S3Store::connect("fixture".into(), "us-east-1".into(), &endpoint).await;
        let mut ws = Workspace {
            store,
            rt: Handle::current(),
            root: dir.path().to_owned(),
            quota: 32,
            paths: BTreeMap::new(),
            nodes: BTreeMap::new(),
            handles: BTreeMap::new(),
            next: 0,
            #[cfg(feature = "lab-multipart")]
            policy: Default::default(),
            #[cfg(feature = "lab-multipart")]
            clean: None,
            #[cfg(feature = "lab-multipart")]
            parked: None,
            cleanup_failed: false,
        };
        ws.insert(Node::new(String::new(), true)).unwrap();
        ws
    }
    #[cfg(feature = "lab-timing")]
    #[tokio::test]
    async fn paired_draft_failure_never_installs_sending() {
        let dir = tempfile::tempdir().unwrap();
        let ws = workspace(&dir).await;
        let file = tempfile::tempfile().unwrap();
        file.write_all_at(b"abc", 0).unwrap();
        let mut intent = ws.intent(1, None).unwrap();
        let active = dir.path().join("1.json");
        fs::write(&active, b"prior").unwrap();
        let failed = paired_snapshot(&file, 3, dir.path(), 1, &mut intent, |_| {
            Err(io::Error::from_raw_os_error(ENOSPC))
        });
        assert!(matches!(failed, Err(ENOSPC)));
        assert_eq!(fs::read(&active).unwrap(), b"prior");
        assert!(!dir.path().join("1.next").exists());
        let (snapshot, temp) =
            paired_snapshot(&file, 3, dir.path(), 1, &mut intent, File::sync_data).unwrap();
        assert_eq!(snapshot.bytes, b"abc");
        assert_eq!(
            serde_json::to_value(&intent).unwrap()["sha256"],
            journal::digest(b"abc")
        );
        assert_eq!(fs::read(&active).unwrap(), b"prior");
        drop(temp);
        assert!(!dir.path().join("1.next").exists());
    }

    #[tokio::test]
    async fn retire_only_after_verified_success() {
        let dir = tempfile::tempdir().unwrap();
        let mut ws = workspace(&dir).await;
        let mut n = Node::new("doc".into(), false);
        n.tag = Some("\"old\"".into());
        let id = ws.insert(n).unwrap();
        let mut intent = ws.intent(id, None).unwrap();
        let path = ws.root.join(format!("{id}.json"));
        assert_eq!(
            ws.unlink_confirmed(id, &mut intent, "\"new\"".into()),
            Err(EIO)
        );
        ws.sending(id, &mut intent, journal::digest(b"x"), Phase::Sending)
            .unwrap();
        assert_eq!(ws.unlink_confirmed(id, &mut intent, "".into()), Err(EIO));
        assert!(path.exists());
        ws.unlink_confirmed(id, &mut intent, "\"new\"".into())
            .unwrap();
        assert!(!path.exists());
        // Simulate the error branch after unlink and before durable cleanup.
        ws.fail(id, &mut intent, EIO);
        let record: serde_json::Value = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
        assert_eq!(record["phase"], "confirmed");
        assert_eq!(record["confirmed"], "\"new\"");
        assert_eq!(record["errno"], EIO);
    }
    #[cfg(feature = "lab-multipart")]
    #[test]
    fn streamed_digest_covers_clean_prefix_and_suffix() {
        let f = tempfile::tempfile().unwrap();
        let data: Vec<_> = (0..2 * MAX_READ + 37).map(|i| (i % 251) as u8).collect();
        f.write_all_at(&data, 0).unwrap();
        let lo = MAX_READ as usize - 2;
        for parallel in [false, true] {
            let snap = window_snapshot(&f, data.len(), lo, lo + 9, parallel).unwrap();
            assert_eq!(snap.bytes, &data[lo..lo + 9]);
            assert_eq!(snap.digest.unwrap(), journal::digest(&data));
            assert!(window_snapshot(&f, data.len() + 1, lo, lo + 9, parallel).is_err());
        }
    }
    // Withhold every reply until all three checks arrive. A serial implementation
    // times out. Deny HEAD and tagging together to check error precedence.
    #[tokio::test]
    async fn guards_overlap_and_fail_closed() {
        use tokio::{
            io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
            net::TcpListener,
            time::{Duration, timeout},
        };
        for (commit, damaged) in [(false, false), (true, false), (true, true)] {
            // Without overlap a local error returns before any request is sent.
            if damaged
                && (!cfg!(feature = "lab-timing")
                    || matches!(
                        std::env::var("RFF_SYNC_TRACE").as_deref(),
                        Ok("serial" | "journal")
                    ))
            {
                continue;
            }
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let dir = tempfile::tempdir().unwrap();
            let mut ws = workspace(&dir).await;
            ws.store = S3Store::fixture(listener.local_addr().unwrap());
            let mut node = Node::new("doc".into(), false);
            node.tag = Some("\"base\"".into());
            node.size = 4;
            node.base_size = 4;
            let id = ws.insert(node).unwrap();
            let operation = tokio::task::spawn_blocking(move || {
                let result = if commit {
                    ws.install_empty_stage(id).unwrap();
                    // A short local read must win over a simultaneous stale HEAD.
                    if damaged {
                        ws.edit(id).unwrap().size = 1;
                    }
                    ws.commit(id)
                } else {
                    ws.try_empty_stage(id).map(|_| ())
                };
                (ws, result)
            });
            let mut replies = vec![];
            let mut seen = vec![];
            timeout(Duration::from_secs(5), async {
                for _ in 0..3 {
                    let (socket, _) = listener.accept().await.unwrap();
                    let mut stream = BufReader::new(socket);
                    let mut request = String::new();
                    while !request.ends_with("\r\n\r\n") {
                        assert!(stream.read_line(&mut request).await.unwrap() > 0);
                    }
                    let req = request.to_ascii_lowercase();
                    let (name, status) = if req.starts_with("head ") {
                        assert!(req.contains("if-match: \"base\""));
                        ("head", 412)
                    } else if req.contains("?tagging") {
                        ("tags", 403)
                    } else if commit {
                        assert!(req.contains("list-type=2"));
                        ("list", 403)
                    } else {
                        assert!(req.contains("if-none-match: \"base\""));
                        assert!(req.contains("range: bytes=0-0"));
                        ("probe", 304)
                    };
                    seen.push(name);
                    replies.push((stream.into_inner(), status));
                }
            })
            .await
            .unwrap();
            seen.sort();
            assert_eq!(
                seen,
                ["head", if commit { "list" } else { "probe" }, "tags"]
            );
            replies.sort_by_key(|(_, status)| *status);
            for (mut socket, status) in replies {
                socket.write_all(format!("HTTP/1.1 {status} Test\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").as_bytes()).await.unwrap();
            }
            let (ws, result) = timeout(Duration::from_secs(5), operation)
                .await
                .unwrap()
                .unwrap();
            assert_eq!(result, Err(if damaged { EIO } else { ESTALE }));
            assert_eq!(ws.disk(id).exists(), commit);
            assert_eq!(
                ws.node(id).unwrap().size,
                if commit { u64::from(damaged) } else { 4 }
            );
        }
    }
    #[tokio::test]
    async fn exclusive_truncate_and_offsets() {
        let dir = tempfile::tempdir().unwrap();
        let mut ws = workspace(&dir).await;
        let id = ws.insert(Node::new("a".into(), false)).unwrap();
        let fh = ws.acquire(id, libc::O_RDWR).unwrap();
        assert_eq!(ws.write_at(id, fh, 4, b"abc"), Ok(3));
        assert_eq!(ws.acquire(id, libc::O_TRUNC | libc::O_WRONLY), Err(EBUSY));
        assert_eq!(ws.write_at(id, fh, 5, b"X"), Ok(1));
        assert_eq!(fs::read(ws.disk(id)).unwrap(), b"\0\0\0\0aXc");
        assert_eq!(
            fs::metadata(ws.disk(id)).unwrap().permissions().mode() & 0o777,
            0o600
        );
        let reader = ws.acquire(id, libc::O_RDONLY).unwrap();
        assert_eq!(ws.write_at(id, reader, 0, b"x"), Err(EBADF));
        assert_eq!(ws.write_at(id, fh, u64::MAX, b"x"), Err(EFBIG));
        ws.resize(id, 4).unwrap();
        assert_eq!(ws.node(id).unwrap().size, 4);
    }
    #[tokio::test]
    async fn aggregate_limit_and_failed_edit_never_publish() {
        let dir = tempfile::tempdir().unwrap();
        let mut ws = workspace(&dir).await;
        let a = ws.insert(Node::new("a".into(), false)).unwrap();
        let b = ws.insert(Node::new("b".into(), false)).unwrap();
        ws.resize(a, 24).unwrap();
        let fh = ws.acquire(b, libc::O_RDWR).unwrap();
        ws.write_at(b, fh, 0, b"partial").unwrap();
        let result = ws.write_at(b, fh, 8, b"x");
        assert_eq!(ws.check_edit(b, result), Err(ENOSPC));
        assert_eq!(ws.sync(b, fh), Err(ENOSPC));
        assert_eq!(ws.sync(b, fh), Err(ENOSPC));
        assert_eq!(ws.sync(a, fh), Err(EBADF));
        ws.handles.remove(&fh);
        ws.discard(b);
        assert_eq!(fs::read(ws.disk(b)).unwrap(), b"partial");
        assert_eq!(ws.capacity(a, FILE_LIMIT + 1), Err(EFBIG));
    }
    #[tokio::test]
    async fn truncate_intent_keeps_original_version_and_starts_empty() {
        let dir = tempfile::tempdir().unwrap();
        let mut ws = workspace(&dir).await;
        let mut n = Node::new("doc".into(), false);
        n.tag = Some("\"old\"".into());
        n.base_size = 12;
        n.size = 12;
        let id = ws.insert(n).unwrap();
        assert_eq!(
            ws.acquire(id, libc::O_RDONLY | libc::O_TRUNC),
            Err(libc::EACCES)
        );
        assert!(!ws.disk(id).exists());
        ws.install_empty_stage(id).unwrap();
        let n = ws.node(id).unwrap();
        assert!(n.dirty);
        assert_eq!((n.size, n.base_size), (0, 12));
        let file = fs::metadata(ws.disk(id)).unwrap();
        assert_eq!((file.len(), file.permissions().mode() & 0o777), (0, 0o600));
        let intent: serde_json::Value =
            serde_json::from_slice(&fs::read(dir.path().join(format!("{id}.json"))).unwrap())
                .unwrap();
        assert_eq!(intent["base_size"], 12);
        assert_eq!(intent["base"], "\"old\"");
        assert_eq!(intent["phase"], "editing");
        assert!(!ws.try_empty_stage(id).unwrap());
    }
    #[tokio::test]
    async fn failed_truncate_journal_does_not_install_empty_bytes() {
        let dir = tempfile::tempdir().unwrap();
        let mut ws = workspace(&dir).await;
        let mut n = Node::new("doc".into(), false);
        n.size = 8;
        let id = ws.insert(n).unwrap();
        fs::write(dir.path().join(format!("{id}.next")), b"occupied").unwrap();
        assert_eq!(ws.install_empty_stage(id), Err(EEXIST));
        let n = ws.node(id).unwrap();
        assert!(n.file.is_none() && !n.dirty && n.size == 8);
        assert!(!ws.disk(id).exists());
        assert_eq!(ws.commit(id), Err(EEXIST));
    }
    #[test]
    fn map_conflicts_and_permissions() {
        assert_eq!(remote(StoreError::Service(409)), ESTALE);
        assert_eq!(remote(StoreError::PreconditionFailed), ESTALE);
        assert_eq!(remote(StoreError::Forbidden), libc::EACCES);
        assert_eq!(remote(StoreError::Timeout), libc::ETIMEDOUT);
    }
}
