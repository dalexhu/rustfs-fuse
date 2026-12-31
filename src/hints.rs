//! Positive LIST attributes for the opt-in experiment. One directory per mount.
use crate::{namespace::Entry, store::Meta};
use std::{
    collections::BTreeMap,
    sync::Mutex,
    time::{Duration, UNIX_EPOCH},
};
use tokio::time::Instant;

const MAX_FILES: usize = 12_000;
const MAX_BYTES: usize = 4 << 20;

#[derive(Default)]
struct State {
    generation: u64,
    expires: Option<Instant>,
    files: BTreeMap<String, (Entry, String)>,
}

pub(crate) struct Hints {
    ttl: Duration,
    state: Mutex<State>,
}

// Only a fully built snapshot calls finish. Dropping a cancelled batch publishes nothing.
pub(crate) struct Batch<'a> {
    owner: &'a Hints,
    generation: u64,
    remaining: usize,
    files: BTreeMap<String, (Entry, String)>,
}

impl Batch<'_> {
    pub(crate) fn add(&mut self, entry: &Entry, tag: String) -> bool {
        // Account for both keys, ETag, attributes and estimated tree overhead.
        let charge = 256 + 2 * entry.key().len() + tag.len();
        if self.files.len() >= MAX_FILES || self.remaining < charge {
            return false;
        }
        self.remaining -= charge;
        self.files
            .insert(entry.key().to_owned(), (entry.clone(), tag));
        true
    }
    pub(crate) fn finish(self) {
        let mut state = self.owner.state.lock().unwrap();
        if state.generation == self.generation && state.live() {
            state.files = self.files;
        }
    }
}

impl Hints {
    pub(crate) fn new(ms: u64) -> Option<Self> {
        (1..=5000).contains(&ms).then(|| Self {
            ttl: Duration::from_millis(ms),
            state: Mutex::default(),
        })
    }

    pub(crate) fn begin(&self) -> Batch<'_> {
        let mut state = self.state.lock().unwrap();
        state.generation = state.generation.wrapping_add(1);
        state.files.clear();
        state.expires = Some(Instant::now() + self.ttl);
        Batch {
            owner: self,
            generation: state.generation,
            remaining: MAX_BYTES,
            files: BTreeMap::new(),
        }
    }

    pub(crate) fn verified(&self, head: &Meta) -> Option<Entry> {
        let mut state = self.state.lock().unwrap();
        if !state.live() {
            state.files.clear();
            return None;
        }
        let (entry, tag) = state.files.get(&head.key)?;
        // HTTP Last-Modified has second resolution. Keep the authoritative
        // HEAD timestamp in replies even when LIST supplied fractions.
        if let Some(time) = head.modified
            && head.length == entry.length
            && head.etag.as_ref() == Some(tag)
            && let Ok(listed) = entry.modified.duration_since(UNIX_EPOCH)
            && let Ok(actual) = time.duration_since(UNIX_EPOCH)
            && listed.as_secs() == actual.as_secs()
        {
            let mut current = entry.clone();
            current.modified = time;
            return Some(current);
        }
        state.files.remove(&head.key);
        None
    }

    pub(crate) fn invalidate(&self, key: &str) {
        let mut state = self.state.lock().unwrap();
        state.generation = state.generation.wrapping_add(1);
        state.files.remove(key);
    }
}

impl State {
    fn live(&self) -> bool {
        self.expires.is_some_and(|t| Instant::now() < t)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        directory::{Budget, Snapshot},
        inode::Inodes,
        namespace::Kind,
        store::*,
    };
    use std::{collections::VecDeque, sync::Mutex};
    use tokio::time::advance;

    fn entry(name: &str) -> Entry {
        Entry::root(UNIX_EPOCH).listed(
            name,
            Kind::File,
            8,
            Some(UNIX_EPOCH + Duration::from_millis(999)),
        )
    }

    fn head(name: &str) -> Meta {
        Meta {
            key: name.into(),
            length: 8,
            modified: Some(UNIX_EPOCH),
            etag: Some("\"a\"".into()),
        }
    }

    #[tokio::test(start_paused = true)]
    async fn ttl_starts_before_listing_and_does_not_slide() {
        assert!(Hints::new(0).is_none() && Hints::new(5001).is_none());
        let cache = Hints::new(100).unwrap();
        let mut batch = cache.begin();
        batch.add(&entry("a"), "\"a\"".into());
        advance(Duration::from_millis(80)).await;
        batch.finish();
        let meta = head("a");
        assert_eq!(cache.verified(&meta).unwrap().modified, UNIX_EPOCH);
        advance(Duration::from_millis(20)).await;
        assert!(cache.verified(&meta).is_none());
    }

    #[test]
    fn cancelled_refresh_changed_version_and_out_of_order_publication() {
        let cache = Hints::new(5000).unwrap();
        let make = |key| {
            let mut b = cache.begin();
            assert!(b.add(&entry(key), "\"a\"".into()));
            b
        };
        let old = make("old");
        make("new").finish();
        old.finish();
        assert!(cache.verified(&head("old")).is_none());
        assert!(cache.verified(&head("new")).is_some());
        let mut changed = head("new");
        changed.etag = Some("\"b\"".into());
        assert!(cache.verified(&changed).is_none());
        assert!(cache.verified(&head("new")).is_none());
        make("old").finish();
        drop(make("new"));
        assert!(cache.verified(&head("old")).is_none());
        let pending = make("new");
        cache.invalidate("new");
        pending.finish();
        assert!(cache.verified(&head("new")).is_none());
    }

    #[test]
    fn count_and_byte_caps_reject_overflow() {
        let cache = Hints::new(5000).unwrap();
        let mut batch = cache.begin();
        for n in 0..MAX_FILES {
            assert!(batch.add(&entry(&n.to_string()), "\"a\"".into()));
        }
        assert!(!batch.add(&entry("overflow"), "\"a\"".into()));
        let mut batch = cache.begin();
        batch.remaining = 260;
        assert!(!batch.add(&entry("a"), "\"a\"".into()));
    }

    struct Pages(Mutex<VecDeque<Result<Page>>>);
    impl ReadStore for Pages {
        async fn list(&self, _: List) -> Result<Page> {
            self.0.lock().unwrap().pop_front().unwrap()
        }
        async fn head(&self, _: &str) -> Result<Meta> {
            panic!("unexpected HEAD")
        }
        async fn range(&self, _: Range) -> Result<RangeReply> {
            panic!("unexpected GET")
        }
    }
    #[tokio::test]
    async fn only_complete_unambiguous_files_from_successful_pages() {
        let cache = Hints::new(5000).unwrap();
        let nodes = Inodes::new(20);
        let mut missing = head("missing");
        missing.modified = None;
        let mut weak = head("weak");
        weak.etag = None;
        let first = Page {
            objects: vec![
                head("a"),
                head("conflict"),
                head("duplicate"),
                missing,
                weak,
            ],
            prefixes: vec![],
            truncated: true,
            next_token: Some("next".into()),
        };
        let last = Page {
            objects: vec![head("duplicate")],
            prefixes: vec!["conflict/".into()],
            truncated: false,
            next_token: None,
        };
        let store = Pages(Mutex::new(VecDeque::from([
            Ok(first.clone()),
            Ok(last),
            Ok(first),
            Err(StoreError::Forbidden),
        ])));
        let build = || {
            Snapshot::build_with_hints(
                &store,
                &nodes,
                &nodes.root,
                Budget::new(65536),
                (1000, 20),
                Some(&cache),
            )
        };
        let snapshot = build().await.unwrap();
        assert_eq!(snapshot.conflicts, 1);
        assert!(cache.verified(&head("a")).is_some());
        for name in ["duplicate", "conflict", "missing", "weak"] {
            assert!(cache.verified(&head(name)).is_none());
        }
        assert!(matches!(
            build().await,
            Err(crate::directory::DirectoryError::Store(
                StoreError::Forbidden
            ))
        ));
        assert!(cache.verified(&head("a")).is_none());
    }
}
