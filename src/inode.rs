//! The index is weak. Only lookup counts, children, snapshots and handles pin nodes.
use crate::namespace::Entry;
use std::{
    collections::HashMap,
    sync::{Arc, Mutex, Weak},
    time::SystemTime,
};

#[derive(Debug, PartialEq, Eq)]
pub enum TableError {
    Full,
    Unknown,
}

pub struct Node {
    pub id: u64,
    pub entry: Entry,
    parent: Option<Arc<Node>>,
    index: Weak<Mutex<Index>>,
}

impl Node {
    pub fn parent_id(&self) -> u64 {
        self.parent.as_ref().map_or(self.id, |p| p.id)
    }
}

#[derive(Default)]
struct Index {
    next: u64,
    by_id: HashMap<u64, Weak<Node>>,
    // Directory keys always have a trailing slash. File keys never do.
    by_key: HashMap<String, u64>,
}

impl Drop for Node {
    fn drop(&mut self) {
        if let Some(index) = self.index.upgrade() {
            let mut state = index.lock().unwrap();
            state.by_id.remove(&self.id);
            // A concurrent lookup may already have replaced our dying weak reference.
            if state.by_key.get(self.entry.key()) == Some(&self.id) {
                state.by_key.remove(self.entry.key());
            }
        }
    }
}

pub struct Inodes {
    index: Arc<Mutex<Index>>,
    lookups: Mutex<HashMap<u64, (Arc<Node>, u64)>>,
    pub root: Arc<Node>,
    limit: usize,
}
impl Inodes {
    pub fn new(limit: usize) -> Self {
        let index = Arc::new(Mutex::new(Index::default()));
        let root = Arc::new(Node {
            id: 1,
            entry: Entry::root(SystemTime::now()),
            parent: None,
            index: Arc::downgrade(&index),
        });
        index.lock().unwrap().by_id.insert(1, Arc::downgrade(&root));
        index.lock().unwrap().next = 2;
        Self {
            index,
            root,
            limit,
            lookups: Mutex::default(),
        }
    }
    pub fn get(&self, id: u64) -> Option<Arc<Node>> {
        self.index.lock().unwrap().by_id.get(&id)?.upgrade()
    }
    pub fn intern(&self, parent: &Arc<Node>, entry: Entry) -> Result<Arc<Node>, TableError> {
        let mut index = self.index.lock().unwrap();
        if let Some(node) = index
            .by_key
            .get(entry.key())
            .and_then(|id| index.by_id.get(id))
            .and_then(Weak::upgrade)
        {
            return Ok(node);
        }
        if index.by_id.len() >= self.limit {
            return Err(TableError::Full);
        }
        let id = index.next;
        index.next = id.checked_add(1).ok_or(TableError::Full)?;
        index.by_key.insert(entry.key().to_owned(), id);
        let node = Arc::new(Node {
            id,
            entry,
            parent: Some(parent.clone()),
            index: Arc::downgrade(&self.index),
        });
        index.by_id.insert(id, Arc::downgrade(&node));
        Ok(node)
    }
    pub fn remember(&self, node: &Arc<Node>) {
        let mut refs = self.lookups.lock().unwrap();
        let (_, count) = refs.entry(node.id).or_insert_with(|| (node.clone(), 0));
        *count += 1;
    }
    pub fn forget(&self, id: u64, n: u64) {
        let mut refs = self.lookups.lock().unwrap();
        if let Some((_, count)) = refs.get_mut(&id) {
            *count = count.saturating_sub(n);
            if *count == 0 {
                refs.remove(&id);
            }
        }
    }
}

pub struct Handle<T> {
    pub node: Arc<Node>,
    pub state: T,
}
pub struct Handles<T> {
    next: u64,
    limit: usize,
    items: HashMap<u64, Arc<Handle<T>>>,
}
impl<T> Handles<T> {
    pub fn new(limit: usize) -> Self {
        Self {
            next: 1,
            limit,
            items: HashMap::new(),
        }
    }
    #[cfg(target_os = "linux")]
    pub(crate) fn active_count(&self) -> usize {
        self.items.len()
    }
    /// A detached mount may never receive release for outstanding descriptors.
    /// Keep already borrowed Arc handles valid, but stop admitting new opens.
    pub fn close_all(&mut self) {
        self.limit = 0;
        self.items.clear();
    }
    pub fn open(&mut self, node: Arc<Node>, state: T) -> Result<u64, TableError> {
        if self.items.len() >= self.limit {
            return Err(TableError::Full);
        }
        let id = self.next;
        self.next = id.checked_add(1).ok_or(TableError::Full)?;
        self.items.insert(id, Arc::new(Handle { node, state }));
        Ok(id)
    }
    pub fn get(&self, id: u64, ino: u64) -> Result<Arc<Handle<T>>, TableError> {
        self.items
            .get(&id)
            .filter(|h| h.node.id == ino)
            .cloned()
            .ok_or(TableError::Unknown)
    }
    pub fn release(&mut self, id: u64, ino: u64) -> Result<(), TableError> {
        self.get(id, ino)?;
        self.items.remove(&id);
        Ok(())
    }
}
