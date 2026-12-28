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
