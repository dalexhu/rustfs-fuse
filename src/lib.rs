//! Common read boundaries for the Linux probe and future S3 reader.

/// Return an inclusive S3 byte range. None represents EOF or a zero-length read.
pub fn read_range(length: u64, offset: u64, size: u32) -> Option<(u64, u64)> {
    let count = length.saturating_sub(offset).min(u64::from(size));
    (count > 0).then(|| (offset, offset + (count - 1)))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn boundaries() {
        assert_eq!(read_range(0, 0, 8), None);
        assert_eq!(read_range(4, 0, 0), None);
        assert_eq!(read_range(4, 4, 1), None);
        assert_eq!(read_range(4, 5, 1), None);
        assert_eq!(read_range(8, 2, 3), Some((2, 4)));
        assert_eq!(
            read_range(u64::MAX, u64::MAX - 1, 2),
            Some((u64::MAX - 1, u64::MAX - 1))
        );
    }
}

#[cfg(any(target_os = "linux", test))]
mod coalesce;
pub mod directory;
pub mod executor;
pub mod file;
mod hints;
pub mod inode;
#[cfg(target_os = "linux")]
pub mod mount;
pub mod namespace;
pub mod s3;
pub mod store;

/// Opt-in lab events. Only fixed operation labels, never request fields.
fn lab_event(operation: &'static str) {
    use std::{io::Write, sync::LazyLock};
    static ENABLED: LazyLock<bool> = LazyLock::new(|| {
        std::env::var_os("RUSTFS_FUSE_LAB_TRACE").as_deref() == Some("1".as_ref())
    });
    if *ENABLED {
        let _ = writeln!(std::io::stderr().lock(), "lab {operation}");
    }
}

#[cfg(target_os = "linux")]
pub mod writeback;
