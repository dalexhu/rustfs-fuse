use std::path::Path;
use std::process::{Command, Output};
fn check(dir: &Path, bucket: &str, url: &str, extra: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_rustfs-fuse"))
        .args(["mount", bucket])
        .arg(dir)
        .args(["--endpoint", url])
        .args(extra)
        .output()
        .unwrap()
}
#[test]
fn check_only_and_mountpoint() {
    let dir = tempfile::tempdir().unwrap();
    let run = |extra: &[&str]| check(dir.path(), "bucket", "https://example.test", extra);
    assert!(run(&["--check-config"]).status.success());
    assert!(!run(&[]).status.success());
    assert!(
        !check(dir.path(), "", "https://example.test", &["--check-config"])
            .status
            .success()
    );
    assert!(!run(&["--check-config", "--region", ""]).status.success());
    std::fs::write(dir.path().join(".hidden"), "x").unwrap();
    assert!(!run(&["--check-config"]).status.success());
    assert!(
        !check(
            &dir.path().join("missing"),
            "bucket",
            "https://example.test",
            &["--check-config"]
        )
        .status
        .success()
    );
}
#[test]
fn origins_and_redaction() {
    let dir = tempfile::tempdir().unwrap();
    let run = |url: &str| {
        check(
            dir.path(),
            "bucket",
            url,
            &["--check-config", "--allow-http"],
        )
    };
    for url in ["http://127.0.0.1:9000", "http://[::1]", "http://localhost/"] {
        assert!(run(url).status.success());
        assert!(
            !check(dir.path(), "bucket", url, &["--check-config"])
                .status
                .success()
        );
    }
    for url in [
        "http://example.test",
        "https://user:private-value@example.test",
        "https://example.test/?private-value",
        "https://example.test/#private-value",
        "https://example.test/path/..",
        "https:///missing",
        "ftp://example.test",
        "private-value",
    ] {
        let out = run(url);
        assert!(!out.status.success());
        assert!(out.stdout.is_empty());
        assert!(!String::from_utf8_lossy(&out.stderr).contains("private-value"));
    }
}
#[test]
fn help() {
    let help = Command::new(env!("CARGO_BIN_EXE_rustfs-fuse"))
        .args(["mount", "--help"])
        .output()
        .unwrap();
    assert!(help.status.success());
    assert!(String::from_utf8_lossy(&help.stdout).contains("--check-config"));
}

#[test]
fn mount_modes_are_mutually_exclusive() {
    let dir = tempfile::tempdir().unwrap();
    for mode in ["--directories-only", "--check-config", "--check-s3"] {
        let out = check(
            dir.path(),
            "bucket",
            "https://example.test",
            &["--read-only", mode],
        );
        assert_eq!(out.status.code(), Some(2));
    }
}

#[test]
fn writable_requires_both_flags_and_excludes_other_modes() {
    let dir = tempfile::tempdir().unwrap();
    let run = |extra: &[&str]| check(dir.path(), "bucket", "https://example.test", extra);
    let rw = "--experimental-read-write";
    assert_eq!(run(&[rw]).status.code(), Some(2));
    assert_eq!(run(&["--staging-dir", "test"]).status.code(), Some(2));
    for mode in [
        "--check-config",
        "--check-s3",
        "--read-only",
        "--directories-only",
    ] {
        assert_eq!(
            run(&[rw, "--staging-dir", "test", mode]).status.code(),
            Some(2)
        );
    }
    for size in ["0", "4097"] {
        assert_eq!(
            run(&[rw, "--staging-dir", "test", "--staging-mib", size])
                .status
                .code(),
            Some(2)
        );
    }
}
