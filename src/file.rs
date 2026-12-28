//! Read handles pin the metadata observed by HEAD at open, never LIST metadata.
use crate::{
    inode::{Handle, Handles, Node, TableError},
    namespace::Kind,
    store::{Range, ReadStore, StoreError},
};
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicBool, Ordering},
};

pub(crate) fn strong_tag(tag: &str) -> bool {
    tag.len() >= 3
        && tag.starts_with('"')
        && tag.ends_with('"')
        && tag[1..tag.len() - 1]
            .bytes()
            .all(|b| b.is_ascii_graphic() && b != b'"')
}

#[derive(Debug, PartialEq, Eq)]
pub enum OpenError {
    ReadOnly,
    IsDirectory,
    Store(StoreError),
    Table(TableError),
}

pub struct Version {
    pub length: u64,
    pub etag: String,
    stale: AtomicBool,
}

pub struct Files(Mutex<Handles<Version>>);
impl Files {
    #[cfg(target_os = "linux")]
    pub(crate) fn active_count(&self) -> usize {
        self.0.lock().unwrap().active_count()
    }
    pub fn close_all(&self) {
        self.0.lock().unwrap().close_all();
    }
    pub fn new(limit: usize) -> Self {
        Self(Mutex::new(Handles::new(limit)))
    }
    pub async fn open(
        &self,
        store: &impl ReadStore,
        node: Arc<Node>,
        write_intent: bool,
    ) -> Result<u64, OpenError> {
        if write_intent {
            return Err(OpenError::ReadOnly);
        }
        if node.entry.kind() != Kind::File {
            return Err(OpenError::IsDirectory);
        }
        let key = node.entry.key();
        let meta = store.head(key).await.map_err(OpenError::Store)?;
        let invalid = OpenError::Store(StoreError::InvalidResponse);
        if meta.key != key {
            return Err(invalid);
        }
        let etag = meta.etag.filter(|tag| strong_tag(tag)).ok_or(invalid)?;
        let version = Version {
            length: meta.length,
            etag,
            stale: AtomicBool::new(false),
        };
        self.0
            .lock()
            .unwrap()
            .open(node, version)
            .map_err(OpenError::Table)
    }
    pub fn get(&self, fh: u64, ino: u64) -> Result<Arc<Handle<Version>>, TableError> {
        self.0.lock().unwrap().get(fh, ino)
    }
    pub fn release(&self, fh: u64, ino: u64) -> Result<(), TableError> {
        self.0.lock().unwrap().release(fh, ino)
    }
}

impl Handle<Version> {
    fn check_version(&self) -> Result<(), StoreError> {
        if self.state.stale.load(Ordering::Acquire) {
            Err(StoreError::PreconditionFailed)
        } else {
            Ok(())
        }
    }
    fn invalidate(&self) -> StoreError {
        self.state.stale.store(true, Ordering::Release);
        StoreError::PreconditionFailed
    }
    /// Validate the entire request before returning any bytes. The FUSE adapter
    /// limits requests to 1 MiB. Other callers may aggregate up to 16 segments.
    pub async fn read(
        &self,
        store: &impl ReadStore,
        offset: u64,
        size: u32,
    ) -> Result<Vec<u8>, StoreError> {
        use crate::s3::MAX_READ;
        self.check_version()?;
        let Some((mut start, last)) = crate::read_range(self.state.length, offset, size) else {
            return Ok(Vec::new());
        };
        let count = last - start + 1;
        if count > 16 * MAX_READ {
            return Err(StoreError::InvalidRange);
        }
        let mut data = if count > MAX_READ {
            Vec::with_capacity(count as usize)
        } else {
            Vec::new()
        };
        while start <= last {
            self.check_version()?;
            let end = last.min(start.saturating_add(MAX_READ - 1));
            let range = Range {
                key: self.node.entry.key().to_owned(),
                start,
                end_inclusive: end,
                if_match: self.state.etag.clone(),
            };
            let response = match store.range(range).await {
                Err(
                    StoreError::NotFound
                    | StoreError::PreconditionFailed
                    | StoreError::InvalidRange,
                ) => return Err(self.invalidate()),
                other => other?,
            };
            if response.status != 206 {
                return Err(StoreError::InvalidResponse);
            }
            if response.etag.as_ref() != Some(&self.state.etag) {
                return Err(self.invalidate());
            }
            let expected = format!("bytes {start}-{end}/{}", self.state.length);
            let length = end - start + 1;
            if response.content_range.as_ref() != Some(&expected)
                || response.content_length != Some(length)
                || response.body.len() as u64 != length
            {
                return Err(StoreError::InvalidResponse);
            }
            if count == length {
                // The common single-segment case can hand the SDK buffer to FUSE.
                self.check_version()?;
                return Ok(response.body);
            }
            data.extend_from_slice(&response.body);
            // last is strictly below the object length, including for u64::MAX.
            start = end + 1;
        }
        self.check_version()?;
        Ok(data)
    }
}
