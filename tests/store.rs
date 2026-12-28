mod support;
use rustfs_fuse::store::*;
use std::time::Duration;
use support::{Reply, Request, Script};

#[test]
fn preserves_wire_values_and_failures() {
    tokio::runtime::Builder::new_current_thread()
        .enable_time()
        .build()
        .unwrap()
        .block_on(async {
            let store = Script::default();
            let zero = Duration::ZERO;
            let token = Some("a+b/c==".to_owned());
            let list = List {
                prefix: "a/".into(),
                delimiter: Some("/".into()),
                limit: 1,
                token: None,
            };
            for next_token in [token.clone(), None] {
                store.push(
                    zero,
                    Reply::List(Ok(Page {
                        objects: vec![],
                        prefixes: vec![],
                        truncated: next_token.is_some(),
                        next_token,
                    })),
                );
            }
            let page = store.list(list.clone()).await.unwrap();
            let more = List {
                token: page.next_token,
                ..list.clone()
            };
            assert!(!store.list(more.clone()).await.unwrap().truncated);
            store.push(zero, Reply::Head(Err(StoreError::Forbidden)));
            assert_eq!(store.head("a/b").await, Err(StoreError::Forbidden));
            let get = Range {
                key: "a/b".into(),
                start: 0,
                end_inclusive: 1,
                if_match: r#""quoted""#.into(),
            };
            let short = RangeReply {
                status: 206,
                etag: Some(get.if_match.clone()),
                content_range: Some("bytes 0-1/2".into()),
                content_length: Some(2),
                body: vec![1],
            };
            store.push(zero, Reply::Range(Ok(short.clone())));
            assert_eq!(store.range(get.clone()).await, Ok(short));
            store.push(
                Duration::from_secs(60),
                Reply::Head(Err(StoreError::Timeout)),
            );
            assert!(
                tokio::time::timeout(Duration::from_millis(5), store.head("slow"))
                    .await
                    .is_err()
            );
            assert_eq!(
                *store.requests.lock().unwrap(),
                [
                    Request::List(list),
                    Request::List(more),
                    Request::Head("a/b".into()),
                    Request::Range(get),
                    Request::Head("slow".into())
                ]
            );
        });
}

use rustfs_fuse::namespace::{Entry, Kind, LookupError, component};
use std::time::UNIX_EPOCH;
#[test]
fn names_are_exact_utf8_components() {
    for v in ["中文 空格", "a+b", "%2F", "é", "e\u{301}", "A", "a"] {
        assert_eq!(component(v.as_bytes()), Ok(v));
    }
    for v in [b"".as_slice(), b".", b"..", b"foo/bar", b"\0", b"\xff"] {
        assert_eq!(component(v), Err(LookupError::InvalidName))
    }
    assert!(component(&[b'x'; 255]).is_ok());
    assert_eq!(
        component("é".repeat(128).as_bytes()),
        Err(LookupError::NameTooLong)
    );
}
fn meta(key: &str, length: u64) -> Meta {
    Meta {
        key: key.to_owned(),
        length,
        modified: Some(UNIX_EPOCH + Duration::from_secs(15)),
        etag: None,
    }
}
fn listed(objects: Vec<Meta>) -> Reply {
    Reply::List(Ok(Page {
        objects,
        prefixes: vec![],
        truncated: false,
        next_token: None,
    }))
}
#[tokio::test]
async fn directory_wins_for_markers_and_implicit_prefixes() {
    for item in [meta("a/", 0), meta("a/", 17), meta("a/b", 9)] {
        let s = Script::default();
        s.push(Duration::ZERO, listed(vec![item]));
        let dir = Entry::root(UNIX_EPOCH).lookup(&s, b"a").await.unwrap();
        assert_eq!(
            (dir.kind(), dir.key(), dir.mode(), dir.length, dir.modified),
            (Kind::Directory, "a/", 0o555, 0, UNIX_EPOCH)
        );
        assert_eq!(
            *s.requests.lock().unwrap(),
            [Request::List(List {
                prefix: "a/".into(),
                delimiter: None,
                token: None,
                limit: 1
            })]
        );
        s.push(Duration::ZERO, listed(vec![]));
        let file = meta("a/%2F", 42);
        s.push(Duration::ZERO, Reply::Head(Ok(file.clone())));
        let child = dir.lookup(&s, b"%2F").await.unwrap();
        assert_eq!(
            (
                child.kind(),
                child.key(),
                child.length,
                child.mode(),
                child.modified
            ),
            (Kind::File, "a/%2F", 42, 0o444, file.modified.unwrap())
        );
        assert_eq!(child.lookup(&s, b"x").await, Err(LookupError::NotDirectory));
    }
}
#[tokio::test]
async fn probe_errors_never_fall_back_to_head() {
    let root = Entry::root(UNIX_EPOCH);
    let store = Script::default();
    assert_eq!(
        root.lookup(&store, b"..").await,
        Err(LookupError::InvalidName)
    );
    store.push(Duration::ZERO, Reply::List(Err(StoreError::Forbidden)));
    assert_eq!(
        root.lookup(&store, b"a").await,
        Err(StoreError::Forbidden.into())
    );
    store.push(Duration::ZERO, listed(vec![meta("other/a", 0)]));
    assert_eq!(
        root.lookup(&store, b"a").await,
        Err(StoreError::InvalidResponse.into())
    );
    assert_eq!(store.requests.lock().unwrap().len(), 2);
}
