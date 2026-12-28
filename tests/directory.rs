pub mod support;
use rustfs_fuse::{directory::*, inode::*, namespace::Kind, store::*};
use std::time::Duration;
use support::{Reply, Script};
fn page(s: &Script, keys: &[&str], dirs: &[&str], next: Option<&str>) {
    s.push(
        Duration::ZERO,
        Reply::List(Ok(Page {
            objects: keys
                .iter()
                .map(|k| Meta {
                    key: k.to_string(),
                    length: 9,
                    modified: None,
                    etag: None,
                })
                .collect(),
            prefixes: dirs.iter().map(|d| d.to_string()).collect(),
            truncated: next.is_some(),
            next_token: next.map(str::to_owned),
        })),
    );
}
async fn snapshot(
    s: &Script,
    t: &Inodes,
    b: Budget,
) -> std::result::Result<Snapshot, DirectoryError> {
    Snapshot::build(s, t, &t.root, b, 1000, 10).await
}
#[tokio::test]
async fn stable_order_cookies_and_independent_handles() {
    for size in [1, 2, 1000] {
        let s = Script::default();
        let data = ["z", "a", "a-1", "b/", "a/", "z", "../", "bad/name", "%2F"];
        let mut pages = data.chunks(size).peekable();
        let mut i = 0;
        while let Some(chunk) = pages.next() {
            let (dirs, files): (Vec<_>, Vec<_>) =
                chunk.iter().copied().partition(|k| k.ends_with('/'));
            i += 1;
            page(
                &s,
                &files,
                &dirs,
                pages.peek().map(|_| i.to_string()).as_deref(),
            );
        }
        let t = Inodes::new(10);
        let snap = Snapshot::build(&s, &t, &t.root, Budget::new(65536), size as u16, 5)
            .await
            .unwrap();
        assert_eq!((snap.skipped, snap.conflicts), (2, 1));
        let mut names = vec![];
        let mut pos = 0;
        loop {
            let start = pos;
            snap.emit(pos, |row, next| {
                if pos != start {
                    return true;
                }
                names.push(row.name.clone());
                pos = next;
                if row.name == "a" {
                    assert_eq!(row.kind, Kind::Directory)
                }
                false
            })
            .unwrap();
            if start == pos {
                break;
            }
        }
        assert_eq!(names, [".", "..", "%2F", "a", "a-1", "b", "z"]);
        snap.emit(3, |r, n| {
            assert_eq!((&*r.name, n), ("a", 4));
            true
        })
        .unwrap();
        for invalid in [-1, 8] {
            assert_eq!(
                snap.emit(invalid, |_, _| false),
                Err(DirectoryError::Offset)
            )
        }
    }
}
#[tokio::test]
async fn failed_build_releases_all_pins_and_budget() {
    let s = Script::default();
    let t = Inodes::new(2);
    let b = Budget::new(2500);
    page(&s, &["a", "b"], &[], None);
    assert!(matches!(
        snapshot(&s, &t, b.clone()).await,
        Err(DirectoryError::Inodes)
    ));
    assert!(t.get(2).is_none());
    page(&s, &["a"], &[], Some("token"));
    page(&s, &[], &[], Some("token"));
    assert!(matches!(
        snapshot(&s, &t, b.clone()).await,
        Err(DirectoryError::Store(StoreError::InvalidResponse))
    ));
    page(&s, &["a"], &[], Some("next"));
    s.push(Duration::ZERO, Reply::List(Err(StoreError::Forbidden)));
    assert!(matches!(
        snapshot(&s, &t, b.clone()).await,
        Err(DirectoryError::Store(StoreError::Forbidden))
    ));
    page(&s, &["a", "b"], &[], None);
    assert!(matches!(
        Snapshot::build(&s, &t, &t.root, b.clone(), 1000, 1).await,
        Err(DirectoryError::TooMany)
    ));
    page(&s, &["a"], &[], None);
    let hold = snapshot(&s, &t, b.clone()).await.unwrap();
    page(&s, &["a"], &[], None);
    assert!(matches!(
        snapshot(&s, &t, b.clone()).await,
        Err(DirectoryError::Memory)
    ));
    drop(hold);
    page(&s, &["b"], &[], None);
    assert!(snapshot(&s, &t, b).await.is_ok());
}

#[tokio::test]
async fn forget_and_handle_lifetimes() {
    let t = Inodes::new(3);
    let s = Script::default();
    page(&s, &[], &["dir/"], None);
    let snap = snapshot(&s, &t, Budget::new(5000)).await.unwrap();
    let dir = t.get(2).unwrap();
    let again = t.intern(&t.root, dir.entry.clone()).unwrap();
    assert_eq!(dir.id, again.id);
    t.remember(&dir);
    t.remember(&again);
    drop(again);
    page(&s, &["dir/", "dir/file"], &[], None);
    let children = Snapshot::build(&s, &t, &dir, Budget::new(5000), 1000, 1)
        .await
        .unwrap();
    let child = t.get(3).unwrap();
    let mut h = Handles::new(1);
    let id = h.open(child.clone(), 42).unwrap();
    assert_eq!(h.open(child.clone(), 0), Err(TableError::Full));
    t.remember(&child);
    drop((child, children, dir, snap));
    t.forget(2, 2);
    t.forget(3, 1);
    assert!(t.get(2).is_some());
    let read = h.get(id, 3).unwrap();
    assert_eq!(read.state, 42);
    assert!(h.release(id, 2).is_err());
    h.release(id, 3).unwrap();
    assert!(h.release(id, 3).is_err());
    assert!(t.get(3).is_some());
    drop(read);
    assert!(t.get(3).is_none() && t.get(2).is_none());
    assert!(t.get(1).is_some());
}

#[tokio::test]
async fn malformed_page_cannot_publish_a_partial_snapshot() {
    let s = Script::default();
    let table = Inodes::new(10);
    let budget = Budget::new(4096);
    page(&s, &["ok"], &[], Some("one"));
    s.push(
        Duration::ZERO,
        Reply::List(Ok(Page {
            objects: vec![],
            prefixes: vec![],
            truncated: true,
            next_token: None,
        })),
    );
    assert!(matches!(
        snapshot(&s, &table, budget.clone()).await,
        Err(DirectoryError::Store(StoreError::InvalidResponse))
    ));
    assert!(table.get(2).is_none());
    page(&s, &[], &["dir/"], None);
    let parent = snapshot(&s, &table, budget.clone()).await.unwrap();
    let dir = table.get(2).unwrap();
    page(&s, &["unrelated/object"], &[], None);
    assert!(matches!(
        Snapshot::build(&s, &table, &dir, budget, 1000, 10).await,
        Err(DirectoryError::Store(StoreError::InvalidResponse))
    ));
    drop(parent);
}

#[tokio::test]
async fn production_limit_rejects_item_50001() {
    let s = Script::default();
    let t = Inodes::new(100_000);
    for i in 0..=50 {
        let count = if i == 50 { 1 } else { 1000 };
        let keys = (0..count).map(|j| format!("{i}-{j}")).collect::<Vec<_>>();
        page(
            &s,
            &keys.iter().map(String::as_str).collect::<Vec<_>>(),
            &[],
            (i < 50).then(|| i.to_string()).as_deref(),
        );
    }
    let budget = Budget::new(64 << 20);
    assert!(matches!(
        Snapshot::build(&s, &t, &t.root, budget, 1000, 50_000).await,
        Err(DirectoryError::TooMany)
    ));
    assert!(t.get(2).is_none());
}

#[tokio::test(start_paused = true)]
async fn cancel_second_page_then_retry_conflict_from_start() {
    let store = Script::default();
    let nodes = Inodes::new(2);
    let budget = Budget::new(1800);
    page(&store, &["a"], &[], Some("next"));
    store.push(
        Duration::from_secs(60),
        Reply::List(Err(StoreError::Forbidden)),
    );
    // Drop the in-flight page future while a file and token consume the budget.
    assert!(
        tokio::time::timeout(
            Duration::from_millis(1),
            snapshot(&store, &nodes, budget.clone())
        )
        .await
        .is_err()
    );
    assert_eq!(store.requests.lock().unwrap().len(), 2);
    assert!(nodes.get(2).is_none());

    for reverse in [false, true] {
        if reverse {
            page(&store, &[], &["a/"], Some("fresh"));
            page(&store, &["a"], &[], None);
        } else {
            page(&store, &["a"], &[], Some("fresh"));
            page(&store, &[], &["a/"], None);
        }
        let snap = snapshot(&store, &nodes, budget.clone()).await.unwrap();
        assert_eq!(snap.conflicts, 1);
        let mut children = Vec::new();
        snap.emit(2, |row, _| {
            children.push((row.name.clone(), row.kind));
            false
        })
        .unwrap();
        assert_eq!(children, [("a".to_owned(), Kind::Directory)]);
    }
    let calls = store.requests.lock().unwrap();
    let tokens: Vec<_> = calls
        .iter()
        .map(|call| match call {
            support::Request::List(req) => req.token.as_deref(),
            _ => panic!("unexpected non-list request"),
        })
        .collect();
    assert_eq!(
        tokens,
        [None, Some("next"), None, Some("fresh"), None, Some("fresh")]
    );
}
