//! Durable per-inode intents. Recovery is read-only against S3 and the journal.
use super::*;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    io::{Read, Write},
    os::unix::fs::MetadataExt,
    path::Path,
};

#[derive(Serialize, Deserialize, Clone, Copy, Debug, PartialEq)]
#[serde(rename_all = "snake_case")]
pub(super) enum Phase {
    Editing,
    Sending,
    Conflict,
    Rejected,
    Confirmed,
    Cleanup,
    Deleting,
}
#[derive(Clone, Serialize, Deserialize, Debug, PartialEq)]
#[serde(deny_unknown_fields)]
pub(super) struct Intent {
    version: u8,
    #[cfg(feature = "lab-multipart")]
    #[serde(skip_serializing_if = "Option::is_none")]
    multipart: Option<crate::s3::multipart::Progress>,
    endpoint: String,
    bucket: String,
    pub(super) key: String,
    pub(super) base: Option<String>,
    base_size: u64,
    source: Option<(String, String)>,
    pub phase: Phase,
    sha256: Option<String>,
    confirmed: Option<String>,
    errno: Option<i32>,
}
#[cfg(feature = "lab-timing")]
impl Intent {
    pub(super) fn set_empty_send(&mut self, hash: String) {
        self.phase = Phase::Sending;
        self.sha256 = Some(hash);
    }
}
pub(super) fn digest(bytes: &[u8]) -> String {
    digest_text(&Sha256::digest(bytes))
}
pub(super) fn digest_text(hash: &[u8]) -> String {
    use std::fmt::Write;
    let mut text = String::with_capacity(64);
    for b in hash {
        write!(text, "{b:02x}").unwrap();
    }
    text
}
fn private(path: &Path) -> io::Result<File> {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)
}
fn sync_dir(dir: &Path) -> io::Result<()> {
    sync_parent(&File::open(dir)?)
}
fn sync_parent(dir: &File) -> io::Result<()> {
    let timer = (cfg!(feature = "lab-timing")
        && std::env::var("RFF_BARRIER_TRACE").as_deref() == Ok("1"))
    .then(std::time::Instant::now);
    dir.sync_all()?;
    if let Some(start) = timer {
        eprintln!("dir_ns {}", start.elapsed().as_nanos());
    }
    Ok(())
}
fn persist(dir: &Path, id: u64, record: &Intent) -> io::Result<()> {
    let sync_write =
        cfg!(feature = "lab-timing") && std::env::var("RFF_SYNC_TRACE").as_deref() == Ok("journal");
    persist_with(dir, id, record, sync_write)
}

// Each replacement is one contiguous write. O_SYNC covers the temporary
// file's data and metadata. The rename still requires its own directory sync.
fn persist_with(dir: &Path, id: u64, record: &Intent, sync_write: bool) -> io::Result<()> {
    replace_record(
        dir,
        id,
        record,
        if sync_write { libc::O_SYNC } else { 0 },
        false,
    )
}

fn replace_record(dir: &Path, id: u64, record: &Intent, flags: i32, trace: bool) -> io::Result<()> {
    let start = trace.then(std::time::Instant::now);
    let bytes = serde_json::to_vec(record)?;
    let temp = dir.join(format!("{id}.next"));
    let mut f = if flags != 0 {
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .custom_flags(flags)
            .open(&temp)?
    } else {
        private(&temp)?
    };
    let result = (|| {
        f.write_all(&bytes)?;
        if flags == 0 {
            f.sync_all()?;
        }
        let written = start.map(|s| s.elapsed().as_nanos());
        fs::rename(&temp, dir.join(format!("{id}.json")))?;
        sync_dir(dir)?;
        if let (Some(s), Some(write)) = (start, written) {
            let install = s.elapsed().as_nanos() - write;
            eprintln!("editing_ns {write} {install}");
        }
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}
// The guard future may reject the edit. Never install Sending until it succeeds.
pub(super) struct Prepared {
    temp: PathBuf,
    #[cfg(feature = "lab-timing")]
    anonymous: Option<(File, bool)>,
}

impl Prepared {
    #[cfg(feature = "lab-timing")]
    fn unnamed(dir: &Path, bytes: &[u8]) -> Result<Self> {
        let mut file = OpenOptions::new()
            .write(true)
            .mode(0o600)
            .custom_flags(libc::O_TMPFILE)
            .open(dir)
            .map_err(local)?;
        file.write_all(bytes).map_err(local)?;
        file.sync_data().map_err(local)?;
        Ok(Self {
            temp: PathBuf::new(),
            anonymous: Some((file, false)),
        })
    }

    #[cfg(feature = "lab-timing")]
    pub(super) fn empty_send(dir: &Path, mut intent: Intent) -> Result<(Intent, Self)> {
        intent.set_empty_send(digest(&[]));
        let mut prepared = Self::unnamed(dir, &serde_json::to_vec(&intent).map_err(|_| EIO)?)?;
        // Link to .next first. The live Editing record must survive until rename.
        prepared.anonymous.as_mut().ok_or(EIO)?.1 = true;
        Ok((intent, prepared))
    }

    pub(super) fn sync(dir: &Path, id: u64, record: &mut Intent, hash: String) -> Result<Self> {
        record.phase = Phase::Sending;
        record.sha256 = Some(hash);
        Self::write(dir, id, record)
    }

    pub(super) fn write(dir: &Path, id: u64, record: &Intent) -> Result<Self> {
        #[cfg(feature = "lab-timing")]
        if record.phase == Phase::Editing
            && std::env::var("RFF_SYNC_TRACE").as_deref() == Ok("linked")
        {
            return Self::unnamed(dir, &serde_json::to_vec(record).map_err(|_| EIO)?);
        }
        let temp = dir.join(format!("{id}.next"));
        // O_DSYNC covers the bytes and length of the private journal.
        // Keep the rename and directory barrier in install.
        let direct = cfg!(feature = "lab-timing")
            && matches!(
                std::env::var("RFF_SYNC_TRACE").as_deref(),
                Ok("direct" | "barrier")
            );
        let mut file = if direct {
            OpenOptions::new()
                .write(true)
                .create_new(true)
                .mode(0o600)
                .custom_flags(libc::O_DSYNC)
                .open(&temp)
        } else {
            private(&temp)
        }
        .map_err(local)?;
        let pending = Self {
            temp,
            #[cfg(feature = "lab-timing")]
            anonymous: None,
        };
        file.write_all(&serde_json::to_vec(record).map_err(|_| EIO)?)
            .map_err(local)?;
        // Isolate buffered write followed by fdatasync from O_DSYNC.
        if cfg!(feature = "lab-timing")
            && matches!(
                std::env::var("RFF_SYNC_TRACE").as_deref(),
                Ok("buffered" | "linked")
            )
        {
            file.sync_data().map_err(local)?;
        } else if !direct {
            file.sync_all().map_err(local)?;
        }
        Ok(pending)
    }

    pub(super) fn install(mut self, dir: &Path, id: u64) -> Result<()> {
        #[cfg(feature = "lab-timing")]
        if let Some((file, replace)) = self.anonymous.take() {
            use std::{ffi::CString, os::fd::AsRawFd};
            let parent = File::open(dir).map_err(local)?;
            let src =
                CString::new(format!("/proc/self/fd/{}", file.as_raw_fd())).map_err(|_| EIO)?;
            let leaf = if replace {
                format!("{id}.next")
            } else {
                format!("{id}.json")
            };
            let name = CString::new(leaf.as_bytes()).map_err(|_| EIO)?;
            // SAFETY: both paths and descriptors remain live. Only follow the
            // kernel fd link. linkat refuses to replace an existing intent.
            if unsafe {
                libc::linkat(
                    libc::AT_FDCWD,
                    src.as_ptr(),
                    parent.as_raw_fd(),
                    name.as_ptr(),
                    libc::AT_SYMLINK_FOLLOW,
                )
            } != 0
            {
                return Err(local(io::Error::last_os_error()));
            }
            if replace {
                self.temp = dir.join(leaf);
                fs::rename(&self.temp, dir.join(format!("{id}.json"))).map_err(local)?;
                self.temp.clear();
            }
            return sync_parent(&parent).map_err(local);
        }
        fs::rename(&self.temp, dir.join(format!("{id}.json"))).map_err(local)?;
        self.temp.clear();
        sync_dir(dir).map_err(local)
    }
}

impl Drop for Prepared {
    fn drop(&mut self) {
        if !self.temp.as_os_str().is_empty() {
            let _ = fs::remove_file(&self.temp);
        }
    }
}

impl Workspace {
    pub(super) fn intent(&self, id: u64, target: Option<&str>) -> Result<Intent> {
        let n = self.node(id)?;
        let dest = match target {
            Some(k) => self.paths.get(k).and_then(|d| self.nodes.get(d)),
            None => Some(n),
        };
        let (endpoint, bucket) = self.store.identity();
        Ok(Intent {
            version: 1,
            #[cfg(feature = "lab-multipart")]
            multipart: None,
            endpoint: endpoint.into(),
            bucket: bucket.into(),
            key: target.unwrap_or(&n.key).into(),
            base: dest.and_then(|d| d.tag.clone()),
            base_size: dest.map_or(0, |d| d.base_size),
            source: if target.is_some() {
                Some((n.key.clone(), n.tag.clone().ok_or(EIO)?))
            } else {
                None
            },
            phase: Phase::Editing,
            sha256: None,
            confirmed: None,
            errno: None,
        })
    }
    pub(super) fn begin(&self, id: u64) -> Result<()> {
        let n = self.node(id)?;
        if let Some(e) = n.failed {
            return Err(e);
        }
        if !n.dirty {
            let record = self.intent(id, None)?;
            #[cfg(feature = "lab-multipart")]
            if record.base.is_some()
                && self.store.lab_copy_enabled(&record.key)
                && let Ok(mode) = std::env::var("RUSTFS_FUSE_LAB_COPY")
                && matches!(mode.as_str(), "w17-wave" | "w17-dsync")
            {
                let flags = if mode == "w17-dsync" {
                    libc::O_DSYNC
                } else {
                    0
                };
                return replace_record(
                    &self.root,
                    id,
                    &record,
                    flags,
                    std::env::var("RFF_EDIT_TRACE").as_deref() == Ok("1"),
                )
                .map_err(local);
            }
            #[cfg(feature = "lab-timing")]
            if record.base.is_some() && n.base_size <= MAX_READ {
                if std::env::var("RFF_SYNC_TRACE").as_deref() == Ok("linked") {
                    let start = std::time::Instant::now();
                    let prepared = Prepared::write(&self.root, id, &record)?;
                    let write = start.elapsed().as_nanos();
                    prepared.install(&self.root, id)?;
                    if std::env::var("RFF_BARRIER_TRACE").as_deref() == Ok("1") {
                        let install = start.elapsed().as_nanos() - write;
                        eprintln!("editing_ns {write} {install}");
                    }
                    return Ok(());
                }
                let barrier = matches!(
                    std::env::var("RFF_SYNC_TRACE").as_deref(),
                    Ok("barrier" | "buffered")
                );
                let trace = std::env::var("RFF_BARRIER_TRACE").as_deref() == Ok("1");
                if barrier || trace {
                    let flags = if barrier { libc::O_DSYNC } else { 0 };
                    return replace_record(&self.root, id, &record, flags, trace).map_err(local);
                }
            }
            persist(&self.root, id, &record).map_err(local)?;
        }
        Ok(())
    }
    pub(super) fn sending(
        &self,
        id: u64,
        intent: &mut Intent,
        hash: String,
        phase: Phase,
    ) -> Result<()> {
        intent.phase = phase;
        intent.sha256 = Some(hash);
        persist(&self.root, id, intent).map_err(local)
    }
    #[cfg(feature = "lab-multipart")]
    pub(super) fn checkpoint_parts(
        &self,
        id: u64,
        intent: &mut Intent,
        progress: &crate::s3::multipart::Progress,
    ) -> Result<()> {
        intent.version = 2;
        intent.multipart = Some(progress.clone());
        persist(&self.root, id, intent).map_err(local)
    }
    pub(super) fn fail(&self, id: u64, intent: &mut Intent, code: i32) {
        intent.errno = Some(code);
        // A local journal error after a successful response cannot undo the PUT.
        if intent.confirmed.is_none() {
            if code == ESTALE {
                intent.phase = Phase::Conflict
            } else if matches!(code, libc::EACCES | EOPNOTSUPP | ENOSPC | EFBIG) {
                intent.phase = Phase::Rejected
            }
        }
        // An older durable intent is still useful if the disk is now full.
        let _ = persist(&self.root, id, intent);
    }
    pub(super) fn acknowledge(&self, id: u64, intent: &mut Intent, etag: String) -> Result<()> {
        intent.confirmed = Some(etag);
        intent.phase = if intent.source.is_some() {
            Phase::Cleanup
        } else {
            Phase::Confirmed
        };
        persist(&self.root, id, intent).map_err(local)
    }
    // Same-key conditional PUT only. Until a successful directory sync a
    // crash may leave Sending. Recovery must still treat it as uncertain.
    pub(super) fn unlink_confirmed(
        &self,
        id: u64,
        intent: &mut Intent,
        etag: String,
    ) -> Result<()> {
        if intent.source.is_some()
            || intent.phase != Phase::Sending
            || intent.sha256.is_none()
            || !crate::file::strong_tag(&etag)
        {
            return Err(EIO);
        }
        intent.confirmed = Some(etag);
        intent.phase = Phase::Confirmed;
        fs::remove_file(self.root.join(format!("{id}.json"))).map_err(local)
    }

    pub(super) fn sync_retirement(&self) -> Result<()> {
        sync_dir(&self.root).map_err(local)
    }

    pub(super) fn finish(&self, id: u64) -> Result<()> {
        fs::remove_file(self.root.join(format!("{id}.json"))).map_err(local)?;
        sync_dir(&self.root).map_err(local)
    }
}
fn load(path: &Path, limit: u64) -> io::Result<Vec<u8>> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)?;
    if !file.metadata()?.is_file() {
        return Err(io::Error::other("not a regular file"));
    }
    let mut bytes = Vec::new();
    file.take(limit + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > limit {
        return Err(io::Error::other("recovery file exceeds limit"));
    }
    Ok(bytes)
}
async fn inspect(
    store: &S3Store,
    intent: &Intent,
    data: &[u8],
) -> std::result::Result<&'static str, StoreError> {
    let meta = match store.head(&intent.key).await {
        Ok(m) => m,
        Err(StoreError::NotFound) => return Ok("absent"),
        Err(e) => return Err(e),
    };
    let tag = meta.etag.ok_or(StoreError::InvalidResponse)?;
    let different = if Some(&tag) == intent.base.as_ref() && meta.length == intent.base_size {
        "base_present"
    } else {
        "different"
    };
    if meta.length != data.len() as u64 {
        return Ok(different);
    }
    for (i, chunk) in data.chunks(MAX_READ as usize).enumerate() {
        let start = i as u64 * MAX_READ;
        let r = store
            .range(Range {
                key: intent.key.clone(),
                start,
                end_inclusive: start + chunk.len() as u64 - 1,
                if_match: tag.clone(),
            })
            .await?;
        if r.body != chunk {
            return Ok(different);
        }
    }
    Ok(if Some(&tag) == intent.confirmed.as_ref() {
        "confirmed_match"
    } else {
        "bytes_match"
    })
}
fn save(path: &Path, data: &[u8]) -> io::Result<()> {
    let mut f = private(path)?;
    f.write_all(data)?;
    f.sync_all()
}
pub async fn recover(root: PathBuf, out: PathBuf, store: Option<S3Store>) -> io::Result<()> {
    let dir = File::open(&root)?;
    let meta = dir.metadata()?;
    // SAFETY: geteuid has no arguments.
    if !meta.is_dir()
        || meta.uid() != unsafe { libc::geteuid() }
        || meta.mode() & 0o077 != 0
        || root.symlink_metadata()?.is_symlink()
    {
        return Err(io::Error::other("expected private staging directory"));
    }
    dir.try_lock()
        .map_err(|_| io::Error::other("staging directory busy"))?;
    let parent = out
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."))
        .canonicalize()?;
    if parent.starts_with(root.canonicalize()?) {
        return Err(io::Error::other("export outside staging directory"));
    }
    let mut entries = BTreeMap::new();
    let mut errors = false;
    for e in fs::read_dir(&root)? {
        let p = e?.path();
        if p.extension() != Some(OsStr::new("json")) {
            continue;
        }
        let id = p
            .file_stem()
            .and_then(OsStr::to_str)
            .and_then(|v| v.parse::<u64>().ok())
            .ok_or_else(|| io::Error::other("invalid intent id"))?;
        let Ok(intent) = load(&p, 65536).and_then(|b| Ok(serde_json::from_slice::<Intent>(&b)?))
        else {
            eprintln!("Cannot read intent {id}, preserve staging files");
            errors = true;
            continue;
        };
        #[cfg(feature = "lab-multipart")]
        let supported = matches!(
            (intent.version, intent.multipart.is_some()),
            (1, false) | (2, true)
        );
        #[cfg(not(feature = "lab-multipart"))]
        let supported = intent.version == 1;
        if !supported
            || store
                .as_ref()
                .is_some_and(|s| s.identity() != (intent.endpoint.as_str(), intent.bucket.as_str()))
            || entries.insert(id, intent).is_some()
        {
            return Err(io::Error::other(
                "unsupported or mismatched recovery identity",
            ));
        }
    }
    if entries.is_empty() {
        return Err(io::Error::other(
            "no durable intents, inspect remaining staging files manually",
        ));
    }
    fs::DirBuilder::new().mode(0o700).create(&out)?;
    sync_dir(&parent)?;

    for (id, intent) in entries {
        let Ok(data) = load(&root.join(format!("{id}.data")), FILE_LIMIT) else {
            eprintln!("Cannot read data {id}, preserve staging files");
            errors = true;
            continue;
        };
        let hash = digest(&data);
        let intact = intent.sha256.as_ref().is_none_or(|v| v == &hash);
        save(&out.join(format!("{id}.data")), &data)?;
        save(
            &out.join(format!("{id}.json")),
            &serde_json::to_vec_pretty(&intent)?,
        )?;
        sync_dir(&out)?;
        let mut target = "offline";
        let mut source = "none";
        if !intact {
            target = "damaged";
            errors = true
        } else if let Some(s) = &store {
            target = inspect(s, &intent, &data).await.unwrap_or("unverified");
            if let Some((key, tag)) = &intent.source {
                source = match s.head(key).await {
                    Ok(m) if m.etag.as_ref() == Some(tag) => "base_present",
                    Ok(_) => "different",
                    Err(StoreError::NotFound) => "absent",
                    Err(_) => "unverified",
                }
            }
            errors |= source == "unverified" || target == "unverified";
        } else if intent.source.is_some() {
            source = "offline"
        }
        let summary = serde_json::json!({"id":id,"phase":intent.phase,"target":target,"source":source,"export_sha256":hash});
        save(
            &out.join(format!("{id}.status")),
            &serde_json::to_vec(&summary)?,
        )?;
        println!("{summary}");
    }
    sync_dir(&out)?;
    if errors {
        return Err(io::Error::other("exported with verification errors"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(feature = "lab-timing")]
    #[test]
    fn first_link_is_private_and_never_replaces_an_existing_intent() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path();
        let first = match Prepared::unnamed(dir, b"first") {
            Err(EOPNOTSUPP) => return,
            other => other.unwrap(),
        };
        assert_eq!(fs::read_dir(dir).unwrap().count(), 0);
        drop(Prepared::unnamed(dir, b"abandoned").unwrap());
        assert_eq!(fs::read_dir(dir).unwrap().count(), 0);
        first.install(dir, 7).unwrap();
        let next = Prepared::unnamed(dir, b"next").unwrap();
        assert_eq!(next.install(dir, 7), Err(EEXIST));
        let p = dir.join("7.json");
        assert_eq!(fs::read(&p).unwrap(), b"first");
        assert_eq!(fs::metadata(p).unwrap().mode() & 0o777, 0o600);
    }

    #[test]
    fn abandoned_preparation_keeps_editing_record() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path();
        let mut value = record();
        persist(dir, 7, &value).unwrap();
        let old = fs::read(dir.join("7.json")).unwrap();
        let pending = Prepared::sync(dir, 7, &mut value, digest(b"x")).unwrap();
        assert!(Prepared::sync(dir, 7, &mut value, digest(b"x")).is_err());
        assert!(dir.join("7.next").exists());
        drop(pending);
        assert!(!dir.join("7.next").exists());
        assert_eq!(fs::read(dir.join("7.json")).unwrap(), old);
        Prepared::sync(dir, 7, &mut value, digest(b"x"))
            .unwrap()
            .install(dir, 7)
            .unwrap();
        assert_eq!(
            fs::read(dir.join("7.json")).unwrap(),
            serde_json::to_vec(&value).unwrap()
        );
    }

    #[cfg(feature = "lab-timing")]
    #[test]
    fn speculative_sending_is_private_until_install_and_invalidated_by_edits() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path();
        let saved = record();
        persist(dir, 7, &saved).unwrap();
        let candidate = match Prepared::empty_send(dir, saved.clone()) {
            Err(EOPNOTSUPP) => return,
            other => other.unwrap(),
        };
        let mut n = Node::new(saved.key.clone(), false);
        n.empty_send.set(Some(candidate));
        n.changed(1);
        n.changed(0);
        assert!(n.empty_send.take().is_none());
        assert_eq!(fs::read_dir(dir).unwrap().count(), 1);
        let file = dir.join("7.json");
        let next = dir.join("7.next");
        let (_, pending) = Prepared::empty_send(dir, saved.clone()).unwrap();
        fs::write(&next, b"existing").unwrap();
        assert_eq!(pending.install(dir, 7), Err(libc::EEXIST));
        assert_eq!(fs::read(&next).unwrap(), b"existing");
        fs::remove_file(&next).unwrap();
        let (expected, pending) = Prepared::empty_send(dir, saved.clone()).unwrap();
        assert_eq!(
            fs::read(&file).unwrap(),
            serde_json::to_vec(&saved).unwrap()
        );
        pending.install(dir, 7).unwrap();
        assert!(!next.exists());
        assert_eq!(expected.phase, Phase::Sending);
        assert_eq!(expected.sha256, Some(digest(&[])));
        assert_eq!(
            fs::read(file).unwrap(),
            serde_json::to_vec(&expected).unwrap()
        );
    }

    fn record() -> Intent {
        Intent {
            version: 1,
            #[cfg(feature = "lab-multipart")]
            multipart: None,
            endpoint: "http://localhost/".into(),
            bucket: "lab".into(),
            key: "parent/中文".into(),
            base: None,
            base_size: 0,
            source: None,
            phase: Phase::Editing,
            sha256: None,
            confirmed: None,
            errno: None,
        }
    }
    #[test]
    fn journal_modes_keep_format_and_refuse_existing_temp() {
        for flags in [0, libc::O_SYNC, libc::O_DSYNC] {
            let dir = tempfile::tempdir().unwrap();
            let mut intent = record();
            let base = dir.path().join("2.json");
            let next = dir.path().join("2.next");
            replace_record(dir.path(), 2, &intent, flags, false).unwrap();
            let old = fs::read(&base).unwrap();
            assert_eq!(old, serde_json::to_vec(&intent).unwrap());
            assert_eq!(base.metadata().unwrap().mode() & 0o777, 0o600);
            fs::write(&next, b"other").unwrap();
            intent.phase = Phase::Sending;
            assert_eq!(
                replace_record(dir.path(), 2, &intent, flags, false)
                    .unwrap_err()
                    .kind(),
                io::ErrorKind::AlreadyExists
            );
            assert_eq!(fs::read(&base).unwrap(), old);
            assert_eq!(fs::read(&next).unwrap(), b"other");
            fs::remove_file(&next).unwrap();
            replace_record(dir.path(), 2, &intent, flags, false).unwrap();
            assert_eq!(
                fs::read(&base).unwrap(),
                serde_json::to_vec(&intent).unwrap()
            );
            assert!(!next.exists());
        }
    }

    #[tokio::test]
    async fn multipart_export_requires_matching_schema_and_build() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path().join("stage");
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        save(&dir.join("2.data"), b"draft").unwrap();
        let mut value = serde_json::to_value(record()).unwrap();
        value["phase"] = "sending".into();
        value["sha256"] = digest(b"draft").into();
        value["version"] = 2.into();
        let path = dir.join("2.json");
        save(&path, &serde_json::to_vec(&value).unwrap()).unwrap();
        let bad = temp.path().join("bad");
        assert!(recover(dir.clone(), bad, None).await.is_err());
        value["multipart"] = serde_json::json!({
            "step": "completing", "upload_id": "lab", "dirty_mask": 1,
            "parts": ["a", "b"]
        });
        fs::write(&path, serde_json::to_vec(&value).unwrap()).unwrap();
        let out = temp.path().join("export");
        let result = recover(dir.clone(), out.clone(), None).await;
        if cfg!(feature = "lab-multipart") {
            result.unwrap();
            assert_eq!(fs::read(out.join("2.data")).unwrap(), b"draft");
        } else {
            assert!(result.is_err());
            assert!(!out.join("2.data").exists());
        }
        assert_eq!(fs::read(dir.join("2.data")).unwrap(), b"draft");
    }
    #[tokio::test]
    async fn export_uses_numeric_names_and_never_overwrites() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path().join("stage");
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        let mut intent = record();
        persist(&dir, 2, &intent).unwrap();
        intent.phase = Phase::Sending;
        intent.sha256 = Some(digest(b"draft"));
        persist(&dir, 2, &intent).unwrap();
        save(&dir.join("2.data"), b"draft").unwrap();
        let out = temp.path().join("export");
        recover(dir.clone(), out.clone(), None).await.unwrap();
        assert_eq!(fs::read(out.join("2.data")).unwrap(), b"draft");
        assert_eq!(
            fs::metadata(out.join("2.data")).unwrap().mode() & 0o777,
            0o600
        );
        assert!(recover(dir.clone(), out, None).await.is_err());
        assert!(
            recover(dir.clone(), dir.join("nested"), None)
                .await
                .is_err()
        );
        assert!(dir.join("2.json").exists());
    }
    #[tokio::test]
    async fn reject_symlinks_and_damaged_records_but_export_other_edits() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path().join("stage");
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        persist(&dir, 1, &record()).unwrap();
        persist(&dir, 3, &record()).unwrap();
        save(&dir.join("2.json"), b"{").unwrap();
        save(&dir.join("3.data"), b"ok").unwrap();
        std::os::unix::fs::symlink("3.data", dir.join("1.data")).unwrap();
        let out = temp.path().join("export");
        assert!(recover(dir, out.clone(), None).await.is_err());
        assert!(!out.join("1.data").exists());
        assert_eq!(fs::read(out.join("3.data")).unwrap(), b"ok");
    }
}
