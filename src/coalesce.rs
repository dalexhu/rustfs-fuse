//! Per-mount, in-flight metadata only. No background tasks or retained results.
use crate::store::*;
use futures_util::future::{BoxFuture, FutureExt, Shared, WeakShared};
use std::{
    collections::HashMap,
    future::Future,
    sync::{Arc, Mutex},
};

// Includes the initiator. Overflow takes the ordinary executor-bounded path.
const MAX_CALLERS: usize = 8;
type Query<T> = BoxFuture<'static, Result<T>>;
type Table<T> = Arc<Mutex<HashMap<String, Flight<T>>>>;

struct Flight<T> {
    id: Arc<()>,
    work: WeakShared<Query<T>>,
}

// Owned by the underlying future, not by the caller who first polled it.
struct Registration<T> {
    table: Table<T>,
    key: String,
    id: Arc<()>,
}

impl<T> Drop for Registration<T> {
    fn drop(&mut self) {
        let mut table = self.table.lock().unwrap();
        // Last-waiter cancellation can race a new request for the same key.
        if table
            .get(&self.key)
            .is_some_and(|f| Arc::ptr_eq(&f.id, &self.id))
        {
            table.remove(&self.key);
        }
    }
}

fn join<T: Clone + Send + Sync + 'static>(
    table: &Table<T>,
    key: &str,
    request: impl Future<Output = Result<T>> + Send + 'static,
) -> Shared<Query<T>> {
    let mut entries = table.lock().unwrap();
    if let Some(work) = entries.get(key).and_then(|f| f.work.upgrade()) {
        // Only upgrades under this lock add callers. Concurrent drops can
        // only reduce the count. Never poll or drop the last owner under lock.
        let full = work.strong_count().unwrap() > MAX_CALLERS;
        drop(entries);
        if full {
            crate::lab_event("bypass");
            return request.boxed().shared();
        }
        crate::lab_event("joined");
        return work;
    }
    let id = Arc::new(());
    let registration = Registration {
        table: table.clone(),
        key: key.into(),
        id: id.clone(),
    };
    let work = async move {
        let result = request.await;
        // Unpublish before waking waiters, including on store errors.
        drop(registration);
        result
    }
    .boxed()
    .shared();
    entries.insert(
        key.into(),
        Flight {
            id,
            work: work.downgrade().unwrap(),
        },
    );
    work
}

#[derive(Default)]
struct Groups {
    probes: Table<Page>,
    attrs: Table<Meta>,
}

#[derive(Clone)]
pub(crate) struct Metadata<S> {
    store: S,
    groups: Option<Arc<Groups>>,
}

impl<S> Metadata<S> {
    pub(crate) fn new(store: S, enabled: bool) -> Self {
        Self {
            store,
            groups: enabled.then(Arc::default),
        }
    }
}

impl<S: ReadStore + Clone + 'static> ReadStore for Metadata<S> {
    async fn list(&self, req: List) -> Result<Page> {
        // Only namespace::lookup uses this exact shape. The prefix is then
        // the only variable part of the request within one mount.
        if let Some(groups) = &self.groups
            && req.limit == 1
            && req.delimiter.is_none()
            && req.token.is_none()
        {
            let key = req.prefix.clone();
            let store = self.store.clone();
            return join(&groups.probes, &key, async move { store.list(req).await }).await;
        }
        self.store.list(req).await
    }

    async fn head(&self, key: &str) -> Result<Meta> {
        if let Some(groups) = &self.groups {
            let store = self.store.clone();
            let name = key.to_owned();
            return join(&groups.attrs, key, async move { store.head(&name).await }).await;
        }
        self.store.head(key).await
    }

    async fn range(&self, req: Range) -> Result<RangeReply> {
        self.store.range(req).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use futures_util::{future::join_all, poll};
    use std::{
        sync::atomic::{AtomicUsize, Ordering},
        time::Duration,
    };
    use tokio::time::{sleep, timeout};

    #[derive(Clone, Default)]
    struct Mock(Arc<AtomicUsize>);
    impl Mock {
        async fn count(&self) {
            self.0.fetch_add(1, Ordering::Relaxed);
            sleep(Duration::from_secs(1)).await;
        }
        fn calls(&self) -> usize {
            self.0.load(Ordering::Relaxed)
        }
    }
    impl ReadStore for Mock {
        async fn head(&self, key: &str) -> Result<Meta> {
            self.count().await;
            if key == "denied" {
                return Err(StoreError::Forbidden);
            }
            Ok(Meta {
                key: key.into(),
                length: 1,
                etag: None,
                modified: None,
            })
        }
        async fn list(&self, _: List) -> Result<Page> {
            self.count().await;
            Err(StoreError::NotFound)
        }
        async fn range(&self, _: Range) -> Result<RangeReply> {
            self.count().await;
            Err(StoreError::InvalidRange)
        }
    }

    #[tokio::test(start_paused = true)]
    async fn only_overlapping_identical_probes_within_one_mount() {
        let backend = Mock::default();
        let a = Metadata::new(backend.clone(), true);
        let b = Metadata::new(backend.clone(), true);
        let probe = List {
            prefix: "p/".into(),
            delimiter: None,
            token: None,
            limit: 1,
        };
        let calls = [
            a.list(probe.clone()),
            a.list(probe.clone()),
            b.list(probe.clone()),
            a.list(List {
                prefix: "q/".into(),
                ..probe.clone()
            }),
        ];
        assert!(
            join_all(calls)
                .await
                .iter()
                .all(|r| *r == Err(StoreError::NotFound))
        );
        assert_eq!(backend.calls(), 3);
        assert_eq!(a.list(probe.clone()).await, Err(StoreError::NotFound));
        for req in [
            List {
                limit: 2,
                ..probe.clone()
            },
            List {
                token: Some("next".into()),
                ..probe.clone()
            },
            List {
                delimiter: Some("/".into()),
                ..probe.clone()
            },
        ] {
            let _ = tokio::join!(a.list(req.clone()), a.list(req));
        }
        assert_eq!(backend.calls(), 10);
        let raw = Metadata::new(backend.clone(), false);
        let (_, _, k, v, _) = tokio::join!(
            raw.head("k"),
            raw.head("k"),
            a.head("k"),
            a.head("v"),
            b.head("k")
        );
        assert_eq!(k.unwrap().key, "k");
        assert_eq!(v.unwrap().key, "v");
        assert_eq!(backend.calls(), 15);
        let get = Range {
            key: "k".into(),
            start: 0,
            end_inclusive: 0,
            if_match: "\"tag\"".into(),
        };
        let _ = tokio::join!(a.range(get.clone()), a.range(get));
        assert_eq!(backend.calls(), 17);
    }

    #[tokio::test(start_paused = true)]
    async fn cap_and_no_reuse_before_last_waiter_consumes_result() {
        let backend = Mock::default();
        let a = Metadata::new(backend.clone(), true);
        let results = join_all((0..MAX_CALLERS + 1).map(|_| a.head("k"))).await;
        assert!(results.iter().all(Result::is_ok));
        assert_eq!(backend.calls(), 2);
        let mut delayed = Box::pin(a.head("denied"));
        assert!(poll!(&mut delayed).is_pending());
        assert_eq!(a.head("denied").await, Err(StoreError::Forbidden));
        assert!(a.groups.as_ref().unwrap().attrs.lock().unwrap().is_empty());
        assert_eq!(a.head("denied").await, Err(StoreError::Forbidden));
        assert_eq!(delayed.await, Err(StoreError::Forbidden));
        assert_eq!(backend.calls(), 4);
    }

    #[tokio::test(start_paused = true)]
    async fn deadlines_and_cancellation_are_local_to_each_caller() {
        let backend = Mock::default();
        let a = Metadata::new(backend.clone(), true);
        let mut first = Box::pin(a.head("k"));
        assert!(poll!(&mut first).is_pending());
        let mut second = Box::pin(a.head("k"));
        assert!(poll!(&mut second).is_pending());
        drop(first);
        assert!(
            timeout(Duration::from_millis(5), a.head("k"))
                .await
                .is_err()
        );
        assert_eq!(second.await.unwrap().key, "k");
        assert_eq!(backend.calls(), 1);
        assert!(
            timeout(Duration::from_millis(5), a.head("k"))
                .await
                .is_err()
        );
        assert!(a.groups.as_ref().unwrap().attrs.lock().unwrap().is_empty());
        assert!(a.head("k").await.is_ok());
        assert_eq!(backend.calls(), 3);
    }

    #[tokio::test(start_paused = true)]
    async fn executor_timeout_does_not_cancel_later_waiter() {
        use crate::executor::{Executor, Failure};
        use tokio::{runtime::Handle, sync::oneshot, time::Instant};

        let backend = Mock::default();
        let group = Metadata::new(backend.clone(), true);
        let executor = Executor::new(Handle::current(), 2, 0);
        let submit = |deadline| {
            let store = group.clone();
            let (tx, rx) = oneshot::channel();
            executor.submit(
                deadline,
                move || {
                    let store = store.clone();
                    async move { store.head("key").await }
                },
                move |result| tx.send(result).unwrap(),
            );
            rx
        };
        let first = submit(Instant::now() + Duration::from_millis(50));
        tokio::task::yield_now().await;
        let second = submit(Instant::now() + Duration::from_secs(2));
        assert_eq!(
            first.await.unwrap(),
            Err(Failure::Store(StoreError::Timeout))
        );
        assert_eq!(second.await.unwrap().unwrap().key, "key");
        assert_eq!(backend.calls(), 1);
        assert!(
            group
                .groups
                .as_ref()
                .unwrap()
                .attrs
                .lock()
                .unwrap()
                .is_empty()
        );
        executor.shutdown().await;
    }
}
