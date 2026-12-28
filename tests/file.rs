pub mod support;
use rustfs_fuse::{
    file::{Files, OpenError},
    inode::{Inodes, Node, TableError},
    store::*,
};
use std::{sync::Arc, time::Duration};
use support::{Reply, Script};

fn head(s: &Script, len: u64, tag: Option<&str>) {
    s.push(
        Duration::ZERO,
        Reply::Head(Ok(Meta {
            key: "item".to_owned(),
            length: len,
            etag: tag.map(str::to_owned),
            modified: None,
        })),
    )
}
async fn fixture(s: &Script, table: &Inodes) -> Arc<Node> {
    s.push(
        Duration::ZERO,
        Reply::List(Ok(Page {
            objects: vec![],
            prefixes: vec![],
            next_token: None,
            truncated: false,
        })),
    );
    head(s, 123, None);
    let entry = table.root.entry.lookup(s, b"item").await.unwrap();
    table.intern(&table.root, entry).unwrap()
}

#[tokio::test]
async fn handles_pin_independent_versions_after_forget() {
    let table = Inodes::new(3);
    let files = Files::new(2);
    let s = Script::default();
    let node = fixture(&s, &table).await;
    table.remember(&node);
    let ino = node.id;
    head(&s, 0, Some(r#""zero""#));
    head(&s, 8, Some(r#""new-2""#));
    let a = files.open(&s, node.clone(), false).await.unwrap();
    let b = files.open(&s, node, false).await.unwrap();
    table.forget(ino, 1);
    assert_ne!(a, b);
    let first = files.get(a, ino).unwrap();
    assert_eq!(
        (first.state.length, first.state.etag.as_str()),
        (0, r#""zero""#)
    );
    files.release(a, ino).unwrap();
    assert_eq!(files.release(a, ino), Err(TableError::Unknown));
    let second = files.get(b, ino).unwrap();
    assert_eq!(
        (second.state.length, second.state.etag.as_str()),
        (8, r#""new-2""#)
    );
    files.release(b, ino).unwrap();
    assert!(table.get(ino).is_some());
    drop((first, second));
    assert!(table.get(ino).is_none());
}

#[tokio::test]
async fn reject_writes_directories_invalid_etags_and_deleted_objects() {
    let table = Inodes::new(3);
    let files = Files::new(1);
    let s = Script::default();
    let node = fixture(&s, &table).await;
    assert_eq!(
        files.open(&s, node.clone(), true).await,
        Err(OpenError::ReadOnly)
    );
    assert_eq!(
        files.open(&s, table.root.clone(), false).await,
        Err(OpenError::IsDirectory)
    );
    assert_eq!(s.requests.lock().unwrap().len(), 2);
    for tag in [
        None,
        Some(""),
        Some("*"),
        Some("unquoted"),
        Some(r#"W/"weak""#),
        Some(r#""a","b""#),
        Some("\"a\nb\""),
    ] {
        head(&s, 1, tag);
        assert_eq!(
            files.open(&s, node.clone(), false).await,
            Err(OpenError::Store(StoreError::InvalidResponse))
        );
    }
    s.push(Duration::ZERO, Reply::Head(Err(StoreError::NotFound)));
    assert_eq!(
        files.open(&s, node.clone(), false).await,
        Err(OpenError::Store(StoreError::NotFound))
    );
    head(&s, 1, Some(r#""valid""#));
    assert_eq!(files.open(&s, node, false).await, Ok(1));
}

use rustfs_fuse::{file::Version, inode::Handle, s3::MAX_READ};
async fn opened(s: &Script, len: u64) -> Arc<Handle<Version>> {
    let t = Inodes::new(3);
    let node = fixture(s, &t).await;
    let ino = node.id;
    let files = Files::new(1);
    head(s, len, Some("\"v1\""));
    let fh = files.open(s, node, false).await.unwrap();
    files.get(fh, ino).unwrap()
}

fn reply(off: u64, total: u64, body: Vec<u8>) -> RangeReply {
    let len = body.len() as u64;
    RangeReply {
        status: 206,
        content_range: Some(format!("bytes {off}-{}/{total}", off + (len - 1))),
        etag: Some("\"v1\"".into()),
        content_length: Some(len),
        body,
    }
}

#[tokio::test]
async fn generated_offsets_match_slices_and_preserve_conditions() {
    let s = Script::default();
    let data: Vec<u8> = (0..16381).map(|i| (i % 251) as u8).collect();
    let file = opened(&s, data.len() as u64).await;
    let mut seed = 42u64;
    let mut expected = vec![];
    for _ in 0..1000 {
        seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
        let off = (seed % 20000) as usize;
        let size = ((seed >> 32) % 2048) as usize;
        let slice = &data[off.min(data.len())..(off + size).min(data.len())];
        if !slice.is_empty() {
            s.push(
                Duration::ZERO,
                Reply::Range(Ok(reply(off as u64, data.len() as u64, slice.to_vec()))),
            );
            expected.push(support::Request::Range(Range {
                key: "item".into(),
                start: off as u64,
                end_inclusive: (off + slice.len() - 1) as u64,
                if_match: "\"v1\"".into(),
            }));
        }
        assert_eq!(file.read(&s, off as u64, size as u32).await.unwrap(), slice);
    }
    assert!(file.read(&s, 0, 0).await.unwrap().is_empty());
    assert!(file.read(&s, u64::MAX, u32::MAX).await.unwrap().is_empty());
    assert_eq!(&s.requests.lock().unwrap()[3..], expected);
}

#[tokio::test]
async fn rejects_corrupt_responses_and_preserves_stale_state() {
    let s = Script::default();
    let file = opened(&s, 20).await;
    for fault in 0..6 {
        let mut r = reply(3, 20, vec![1, 2]);
        match fault {
            0 => r.status = 200,
            1 => r.content_range = Some("bytes 4-5/20".into()),
            2 => r.content_range = Some("bytes 3-4/21".into()),
            3 => r.content_length = None,
            4 => r.body.push(3),
            _ => r.body.clear(),
        }
        s.push(Duration::ZERO, Reply::Range(Ok(r)));
        assert_eq!(file.read(&s, 3, 2).await, Err(StoreError::InvalidResponse));
    }
    let mut r = reply(3, 20, vec![1, 2]);
    r.etag = Some("\"new\"".into());
    s.push(Duration::ZERO, Reply::Range(Ok(r)));
    for _ in 0..2 {
        assert_eq!(
            file.read(&s, 3, 2).await,
            Err(StoreError::PreconditionFailed)
        );
    }
}

#[tokio::test]
async fn segment_boundaries_and_atomic_failure() {
    let s = Script::default();
    let file = opened(&s, u64::MAX).await;
    let off = u64::MAX - MAX_READ - 2;
    for fail in [false, true] {
        s.push(
            Duration::ZERO,
            Reply::Range(Ok(reply(off, u64::MAX, vec![1; MAX_READ as usize]))),
        );
        s.push(
            Duration::ZERO,
            Reply::Range(if fail {
                Err(StoreError::NotFound)
            } else {
                Ok(reply(u64::MAX - 2, u64::MAX, vec![2, 3]))
            }),
        );
        let result = file.read(&s, off, (MAX_READ + 20) as u32).await;
        if fail {
            assert_eq!(result, Err(StoreError::PreconditionFailed));
        } else {
            let bytes = result.unwrap();
            assert!(bytes[..MAX_READ as usize].iter().all(|v| *v == 1));
            assert_eq!(&bytes[MAX_READ as usize..], &[2, 3]);
        }
    }
    assert_eq!(
        file.read(&s, off, 4).await,
        Err(StoreError::PreconditionFailed)
    );
}

#[tokio::test]
async fn only_version_failures_poison_an_open_handle() {
    for reason in [
        StoreError::PreconditionFailed,
        StoreError::NotFound,
        StoreError::InvalidRange,
    ] {
        let s = Script::default();
        let file = opened(&s, 1).await;
        s.push(Duration::ZERO, Reply::Range(Err(StoreError::Transport)));
        assert_eq!(file.read(&s, 0, 1).await, Err(StoreError::Transport));
        s.push(Duration::ZERO, Reply::Range(Ok(reply(0, 1, vec![42]))));
        assert_eq!(file.read(&s, 0, 1).await.unwrap(), vec![42]);
        s.push(Duration::ZERO, Reply::Range(Err(reason)));
        for _ in 0..2 {
            assert_eq!(
                file.read(&s, 0, 1).await,
                Err(StoreError::PreconditionFailed)
            );
        }
    }
}

#[tokio::test]
async fn detached_handles_drain_and_late_opens_cannot_repopulate_the_table() {
    let s = Script::default();
    let table = Inodes::new(3);
    let node = fixture(&s, &table).await;
    let files = Files::new(2);
    head(&s, 2, Some("\"v1\""));
    let id = files.open(&s, node.clone(), false).await.unwrap();
    let in_flight = files.get(id, node.id).unwrap();
    files.close_all();
    assert!(files.get(id, node.id).is_err());
    assert_eq!(in_flight.state.length, 2);
    head(&s, 2, Some("\"v1\""));
    assert_eq!(
        files.open(&s, node, false).await,
        Err(OpenError::Table(TableError::Full))
    );
}

#[tokio::test(start_paused = true)]
async fn cancelled_open_and_revocation_never_reuse_lookup_metadata() {
    let table = Inodes::new(2);
    let files = Files::new(1);
    let s = Script::default();
    let node = fixture(&s, &table).await;
    s.push(
        Duration::from_secs(60),
        Reply::Head(Err(StoreError::Timeout)),
    );
    assert!(
        tokio::time::timeout(
            Duration::from_millis(1),
            files.open(&s, node.clone(), false)
        )
        .await
        .is_err()
    );
    s.push(Duration::ZERO, Reply::Head(Err(StoreError::Forbidden)));
    assert_eq!(
        files.open(&s, node.clone(), false).await,
        Err(OpenError::Store(StoreError::Forbidden))
    );
    head(&s, 4, Some("\"fresh\""));
    let id = files.open(&s, node.clone(), false).await.unwrap();
    let handle = files.get(id, node.id).unwrap();
    assert_eq!(handle.state.length, 4);
    s.push(Duration::ZERO, Reply::Range(Err(StoreError::Forbidden)));
    assert_eq!(handle.read(&s, 0, 4).await, Err(StoreError::Forbidden));
    files.release(id, node.id).unwrap();
    head(&s, 8, Some("\"restored\""));
    let reopened = files.open(&s, node.clone(), false).await.unwrap();
    let current = files.get(reopened, node.id).unwrap();
    assert_eq!(current.state.etag, "\"restored\"");
    assert_eq!(current.state.length, 8);
    assert_eq!(s.requests.lock().unwrap().len(), 7);
}
