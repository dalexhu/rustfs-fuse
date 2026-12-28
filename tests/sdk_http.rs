//! Count actual HTTP requests across the CLI, executor and SDK retry layers.
use std::{
    io::{BufRead, BufReader, Write},
    net::TcpListener,
    process::{Command, Stdio},
    thread,
    time::Duration,
};

#[test]
fn count_sdk_attempts_on_loopback() {
    for (failure, expected) in [(503, 2), (403, 1)] {
        let dir = tempfile::tempdir().unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        listener.set_nonblocking(true).unwrap();
        let mut child = Command::new(env!("CARGO_BIN_EXE_rustfs-fuse"))
            .env_clear()
            .env("AWS_ACCESS_KEY_ID", "fixture")
            .env("AWS_SECRET_ACCESS_KEY", "test-only")
            .env("AWS_EC2_METADATA_DISABLED", "true")
            .args(["mount", "test-bucket"])
            .arg(dir.path())
            .args([
                "--check-s3",
                "--allow-http",
                "--endpoint",
                &format!("http://{}", listener.local_addr().unwrap()),
            ])
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        let mut count = 0;
        while child.try_wait().unwrap().is_none() {
            let (mut socket, _) = match listener.accept() {
                Ok(pair) => pair,
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(5));
                    continue;
                }
                Err(e) => panic!("{e}"),
            };
            socket
                .set_read_timeout(Some(Duration::from_secs(2)))
                .unwrap();
            let mut lines = BufReader::new(&socket).lines();
            let request = lines.next().unwrap().unwrap();
            assert!(
                request
                    .split_once('?')
                    .is_some_and(|(p, _)| p.trim_end_matches('/') == "GET /test-bucket")
                    && request.contains("list-type=2")
            );
            for line in lines {
                if line.unwrap().is_empty() {
                    break;
                }
            }
            count += 1;
            let body = "<Error><Code>TestFailure</Code></Error>";
            write!(
                socket,
                "HTTP/1.1 {failure} Error\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{body}",
                body.len()
            )
            .unwrap();
        }
        assert!(!child.wait().unwrap().success());
        assert_eq!(count, expected);
    }
}
