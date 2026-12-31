//! Translate single path components into exact object keys, never local paths.
use crate::store::{List, ReadStore, StoreError};
use std::time::SystemTime;

#[derive(Debug, PartialEq, Eq)]
pub enum LookupError {
    InvalidName,
    NameTooLong,
    NotDirectory,
    Store(StoreError),
}
impl From<StoreError> for LookupError {
    fn from(e: StoreError) -> Self {
        Self::Store(e)
    }
}

pub fn component(name: &[u8]) -> Result<&str, LookupError> {
    if name.len() > 255 {
        return Err(LookupError::NameTooLong);
    }
    if matches!(name, b"" | b"." | b"..") || name.contains(&0) || name.contains(&b'/') {
        return Err(LookupError::InvalidName);
    }
    std::str::from_utf8(name).map_err(|_| LookupError::InvalidName)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Directory,
    File,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
    key: String,
    kind: Kind,
    pub length: u64,
    pub modified: SystemTime,
}
impl Entry {
    pub(crate) fn listed(
        &self,
        name: &str,
        kind: Kind,
        length: u64,
        modified: Option<SystemTime>,
    ) -> Self {
        let suffix = if kind == Kind::Directory { "/" } else { "" };
        Self {
            key: format!("{}{name}{suffix}", self.key),
            kind,
            length,
            modified: modified.unwrap_or(self.modified),
        }
    }
    pub fn root(mounted: SystemTime) -> Self {
        Self {
            key: String::new(),
            kind: Kind::Directory,
            length: 0,
            modified: mounted,
        }
    }
    /// Directory keys include the final slash except for the root.
    pub fn key(&self) -> &str {
        &self.key
    }
    pub fn kind(&self) -> Kind {
        self.kind
    }
    pub fn mode(&self) -> u16 {
        match self.kind {
            Kind::Directory => 0o555,
            Kind::File => 0o444,
        }
    }
    pub async fn lookup(&self, store: &impl ReadStore, name: &[u8]) -> Result<Self, LookupError> {
        self.lookup_with_hints(store, name, None).await
    }
    pub(crate) async fn lookup_with_hints(
        &self,
        store: &impl ReadStore,
        name: &[u8],
        hints: Option<&crate::hints::Hints>,
    ) -> Result<Self, LookupError> {
        if self.kind != Kind::Directory {
            return Err(LookupError::NotDirectory);
        }
        let key = format!("{}{}", self.key, component(name)?);
        let prefix = format!("{key}/");
        let page = store
            .list(List {
                prefix: prefix.clone(),
                delimiter: None,
                limit: 1,
                token: None,
            })
            .await?;
        // A marker (even with a payload) or any descendant takes precedence.
        if !page.prefixes.is_empty()
            || page.objects.len() > 1
            || page.objects.iter().any(|o| !o.key.starts_with(&prefix))
            || (page.truncated && page.objects.is_empty())
        {
            return Err(StoreError::InvalidResponse.into());
        }
        if !page.objects.is_empty() {
            if let Some(h) = hints {
                h.invalidate(&key);
            }
            return Ok(Self {
                key: prefix,
                kind: Kind::Directory,
                length: 0,
                modified: self.modified,
            });
        }
        // O_PATH can finish at lookup without issuing getattr or open.
        // A LIST entry alone cannot authorize even this path-only handle.
        let file = store.head(&key).await.inspect_err(|_| {
            if let Some(h) = hints {
                h.invalidate(&key);
            }
        })?;
        if file.key != key {
            return Err(StoreError::InvalidResponse.into());
        }
        if let Some(entry) = hints.and_then(|h| h.verified(&file)) {
            crate::lab_event("list_attr_hit");
            return Ok(entry);
        }
        Ok(Self {
            key,
            kind: Kind::File,
            length: file.length,
            modified: file.modified.unwrap_or(self.modified),
        })
    }
}
