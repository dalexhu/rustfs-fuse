//! Read-only checks against the ephemeral lab/s3.sh fixtures.
use rustfs_fuse::{s3::S3Store, store::*};
use std::{collections::HashSet, env, fs};

#[tokio::main]
async fn main() {
    let client = S3Store::connect(
        env::var("BUCKET").unwrap(),
        "us-east-1".into(),
        &"http://127.0.0.1:9000".parse().unwrap(),
    )
    .await;
    let stale = env::args().nth(1).as_deref() == Some("stale");
    if !stale {
        use rustfs_fuse::namespace::{Entry, Kind};
        let root = Entry::root(std::time::SystemTime::now());
        let dir = root.lookup(&client, b"a").await.unwrap();
        assert_eq!(dir.kind(), Kind::Directory);
        assert_eq!(dir.lookup(&client, b"b").await.unwrap().length, 1);
        assert_eq!(
            root.lookup(&client, b"empty").await.unwrap().kind(),
            Kind::Directory
        );
        assert_eq!(
            root.lookup(&client, "中文 空格+%2F".as_bytes())
                .await
                .unwrap()
                .length,
            1
        );
        println!("M3 directory precedence, nested lookup, marker and encoded key OK");

        let mut token = None;
        let mut seen = HashSet::new();
        let mut names = vec![];
        loop {
            let page = client
                .list(List {
                    prefix: String::new(),
                    delimiter: Some("/".into()),
                    limit: 1,
                    token,
                })
                .await
                .unwrap();
            names.extend(page.objects.into_iter().map(|v| v.key));
            names.extend(page.prefixes);
            if !page.truncated {
                break;
            }
            token = page.next_token;
            assert!(seen.insert(token.clone()) && seen.len() < 20);
        }
        names.sort();
        assert_eq!(
            names,
            [
                "a",
                "a-1",
                "a/",
                "empty/",
                "multi",
                "plain",
                "中文 空格+%2F"
            ]
        );
        assert_eq!(client.head("中文 空格+%2F").await.unwrap().length, 1);
        assert_eq!(client.head("a/b").await.unwrap().length, 1);
        assert_eq!(
            client.head("absent").await.unwrap_err(),
            StoreError::NotFound
        );
        println!("SDK path-style pagination, encoded key, implicit directory, missing key OK");
    }
    let nodes = rustfs_fuse::inode::Inodes::new(8);
    let files = rustfs_fuse::file::Files::new(4);
    for (key, length) in [("plain", 65539), ("multi", 5243213)] {
        let entry = nodes
            .root
            .entry
            .lookup(&client, key.as_bytes())
            .await
            .unwrap();
        let node = nodes.intern(&nodes.root, entry).unwrap();
        let fh = files.open(&client, node.clone(), false).await.unwrap();
        let opened = files.get(fh, node.id).unwrap();
        assert_eq!(opened.state.length, length);
        files.release(fh, node.id).unwrap();
        assert!(files.get(fh, node.id).is_err());
        let tag = fs::read_to_string(format!("/fixtures/{key}.etag")).unwrap();
        assert_eq!(opened.state.etag != tag, stale);
        println!("M4 {key} open/release, changed={stale}");
        assert!(tag.starts_with('"') && tag.ends_with('"'));
        if !stale {
            let meta = client.head(key).await.unwrap();
            assert_eq!(meta.length, length);
            assert_eq!(meta.etag.as_ref(), Some(&tag));
        }
        for start in [0, length - 31] {
            let result = client
                .range(Range {
                    key: key.into(),
                    start,
                    end_inclusive: start + 30,
                    if_match: tag.clone(),
                })
                .await;
            if stale {
                assert_eq!(result.unwrap_err(), StoreError::PreconditionFailed);
                continue;
            }
            let response = result.unwrap();
            assert_eq!(response.status, 206);
            assert_eq!(response.content_length, Some(31));
            assert_eq!(
                response.content_range.unwrap(),
                format!("bytes {start}-{}/{length}", start + 30)
            );
            assert_eq!(response.etag.as_ref(), Some(&tag));
            assert_eq!(
                response.body,
                fs::read(format!("/fixtures/{key}.{start}")).unwrap()
            );
        }
        println!("{key} first/last status {}", if stale { 412 } else { 206 });
    }
}
