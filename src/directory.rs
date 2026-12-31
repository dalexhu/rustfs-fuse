//! One immutable, sorted snapshot per directory handle.
use crate::{
    inode::{Inodes, Node},
    namespace::{Kind, component},
    store::{List, ReadStore, StoreError},
};
use std::{
    collections::{BTreeMap, HashSet},
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    },
    time::SystemTime,
};

#[derive(Debug, PartialEq, Eq)]
pub enum DirectoryError {
    Store(StoreError),
    TooMany,
    Memory,
    Inodes,
    Offset,
}
impl From<StoreError> for DirectoryError {
    fn from(e: StoreError) -> Self {
        Self::Store(e)
    }
}

#[derive(Clone)]
pub struct Budget(Arc<AtomicUsize>);
impl Budget {
    pub fn new(bytes: usize) -> Self {
        Self(Arc::new(AtomicUsize::new(bytes)))
    }
}
struct Charge {
    budget: Budget,
    bytes: usize,
}
impl Charge {
    fn reserve(&mut self, n: usize) -> Result<(), DirectoryError> {
        self.budget
            .0
            .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |v| v.checked_sub(n))
            .map_err(|_| DirectoryError::Memory)?;
        self.bytes += n;
        Ok(())
    }
}
impl Drop for Charge {
    fn drop(&mut self) {
        self.budget.0.fetch_add(self.bytes, Ordering::Relaxed);
    }
}

struct Item {
    kind: Kind,
    size: u64,
    time: Option<SystemTime>,
    tag: Option<String>,
}
struct Listing {
    items: BTreeMap<String, Item>,
    charge: Charge,
    limit: usize,
    skipped: usize,
    conflicts: usize,
}
impl Listing {
    fn add(
        &mut self,
        prefix: &str,
        key: &str,
        size: u64,
        time: Option<SystemTime>,
        common: bool,
        tag: Option<String>,
    ) -> Result<(), DirectoryError> {
        let tail = key
            .strip_prefix(prefix)
            .ok_or(StoreError::InvalidResponse)?;
        if tail.is_empty() {
            return Ok(());
        }
        let (name, item) = if let Some(name) = tail.strip_suffix('/') {
            (
                name,
                Item {
                    kind: Kind::Directory,
                    size: 0,
                    time: None,
                    tag: None,
                },
            )
        } else if common {
            return Err(StoreError::InvalidResponse.into());
        } else {
            (
                tail,
                Item {
                    kind: Kind::File,
                    size,
                    time,
                    tag: tag.filter(|_| time.is_some()),
                },
            )
        };
        if component(name.as_bytes()).is_err() {
            self.skipped += 1;
            return Ok(());
        }
        if let Some(old) = self.items.get_mut(name) {
            old.tag = None;
            if old.kind != item.kind {
                self.conflicts += 1;
                if item.kind == Kind::Directory {
                    *old = item
                }
            }
            return Ok(());
        }
        if self.items.len() >= self.limit {
            return Err(DirectoryError::TooMany);
        }
        // Include map slots, node, array row, name and two full key copies.
        self.charge.reserve(768 + name.len() + 2 * key.len())?;
        self.items.insert(name.to_owned(), item);
        Ok(())
    }
}

pub struct Row {
    pub name: String,
    pub ino: u64,
    pub kind: Kind,
    _pin: Option<Arc<Node>>,
}
pub struct Snapshot {
    rows: Vec<Row>,
    _charge: Charge,
    pub skipped: usize,
    pub conflicts: usize,
}
impl Snapshot {
    pub async fn build(
        store: &impl ReadStore,
        table: &Inodes,
        dir: &Arc<Node>,
        budget: Budget,
        page_size: u16,
        limit: usize,
    ) -> Result<Self, DirectoryError> {
        Self::build_with_hints(store, table, dir, budget, (page_size, limit), None).await
    }
    pub(crate) async fn build_with_hints(
        store: &impl ReadStore,
        table: &Inodes,
        dir: &Arc<Node>,
        budget: Budget,
        (page_size, limit): (u16, usize),
        hints: Option<&crate::hints::Hints>,
    ) -> Result<Self, DirectoryError> {
        let mut batch = hints.map(crate::hints::Hints::begin);
        let prefix = dir.entry.key();
        let mut listing = Listing {
            charge: Charge { budget, bytes: 0 },
            items: BTreeMap::new(),
            limit,
            skipped: 0,
            conflicts: 0,
        };
        listing.charge.reserve(512)?;
        let mut seen = HashSet::new();
        let mut token = None;
        loop {
            let page = store
                .list(List {
                    prefix: prefix.to_owned(),
                    delimiter: Some("/".into()),
                    token,
                    limit: page_size,
                })
                .await?;
            for object in page.objects {
                listing.add(
                    prefix,
                    &object.key,
                    object.length,
                    object.modified,
                    false,
                    object.etag.filter(|t| {
                        batch.is_some() && t.len() <= 128 && crate::file::strong_tag(t)
                    }),
                )?;
            }
            for key in page.prefixes {
                listing.add(prefix, &key, 0, None, true, None)?;
            }
            if !page.truncated {
                break;
            }
            let next = page
                .next_token
                .filter(|s| !s.is_empty())
                .ok_or(StoreError::InvalidResponse)?;
            listing.charge.reserve(128 + next.len() * 2)?;
            if !seen.insert(next.clone()) {
                return Err(StoreError::InvalidResponse.into());
            }
            token = Some(next);
        }
        let mut rows = Vec::with_capacity(listing.items.len() + 2);
        for (name, ino) in [(".", dir.id), ("..", dir.parent_id())] {
            rows.push(Row {
                name: name.into(),
                ino,
                kind: Kind::Directory,
                _pin: None,
            });
        }
        for (name, item) in listing.items {
            let entry = dir.entry.listed(&name, item.kind, item.size, item.time);
            if let (Some(b), Some(tag)) = (&mut batch, item.tag)
                && !b.add(&entry, tag)
            {
                batch = None;
            }
            let node = table
                .intern(dir, entry)
                .map_err(|_| DirectoryError::Inodes)?;
            rows.push(Row {
                name,
                ino: node.id,
                kind: item.kind,
                _pin: Some(node),
            });
        }
        if let Some(b) = batch
            && listing.skipped == 0
        {
            b.finish();
        }
        Ok(Self {
            rows,
            _charge: listing.charge,
            skipped: listing.skipped,
            conflicts: listing.conflicts,
        })
    }
    /// The cookie is the index of the next row, independent of S3 pagination.
    pub fn emit(
        &self,
        offset: i64,
        mut full: impl FnMut(&Row, i64) -> bool,
    ) -> Result<(), DirectoryError> {
        let start = usize::try_from(offset).map_err(|_| DirectoryError::Offset)?;
        let slice = self.rows.get(start..).ok_or(DirectoryError::Offset)?;
        for (i, row) in slice.iter().enumerate() {
            if full(row, offset + i as i64 + 1) {
                break;
            }
        }
        Ok(())
    }
}
