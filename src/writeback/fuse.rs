use super::*;
use fuser::{
    FileAttr, FileType, Filesystem, KernelConfig, ReplyAttr, ReplyCreate, ReplyData,
    ReplyDirectory, ReplyEmpty, ReplyEntry, ReplyOpen, ReplyWrite, Request, TimeOrNow,
    consts::{FOPEN_DIRECT_IO, FUSE_ATOMIC_O_TRUNC},
};
use std::time::{Duration, UNIX_EPOCH};
const TTL: Duration = Duration::ZERO;

fn finish(reply: ReplyEmpty, result: Result<()>) {
    match result {
        Ok(()) => reply.ok(),
        Err(e) => reply.error(e),
    }
}
impl Workspace {
    fn attr(&self, id: u64) -> Result<FileAttr> {
        let n = self.node(id)?;
        Ok(FileAttr {
            ino: id,
            size: n.size,
            blocks: n.size.div_ceil(512),
            atime: n.modified,
            mtime: n.modified,
            ctime: n.modified,
            crtime: UNIX_EPOCH,
            kind: if n.dir {
                FileType::Directory
            } else {
                FileType::RegularFile
            },
            perm: n.mode,
            nlink: if n.dir { 2 } else { u32::from(n.linked) },
            // SAFETY: the effective ID getters have no arguments.
            uid: unsafe { libc::geteuid() },
            gid: unsafe { libc::getegid() },
            rdev: 0,
            blksize: 4096,
            flags: 0,
        })
    }
    fn new_file(
        &mut self,
        parent: u64,
        name: &OsStr,
        mode: u32,
        flags: i32,
    ) -> Result<(FileAttr, u64)> {
        let key = self.child(parent, name)?;
        if self.paths.contains_key(&key) {
            return Err(EEXIST);
        }
        let mut node = Node::new(key.clone(), false);
        node.mode = mode as u16 & 0o777;
        let id = self.insert(node)?;
        let fh = match self.acquire(id, flags) {
            Ok(fh) => fh,
            Err(e) => {
                self.paths.remove(&key);
                self.nodes.remove(&id);
                return Err(e);
            }
        };
        if let Err(e) = self.begin(id) {
            self.handles.remove(&fh);
            self.paths.remove(&key);
            self.discard(id);
            self.nodes.remove(&id);
            return Err(e);
        }
        self.edit(id)?.dirty = true;
        if !self.handles[&fh].write
            && let Err(e) = self.commit(id)
        {
            self.handles.remove(&fh);
            return Err(e);
        }
        Ok((self.attr(id)?, fh))
    }
}
impl Filesystem for Workspace {
    fn init(&mut self, _: &Request<'_>, cfg: &mut KernelConfig) -> Result<()> {
        cfg.add_capabilities(FUSE_ATOMIC_O_TRUNC)
            .map_err(|_| EOPNOTSUPP)?;
        Ok(())
    }
    fn lookup(&mut self, _: &Request<'_>, parent: u64, name: &OsStr, r: ReplyEntry) {
        match self
            .child(parent, name)
            .and_then(|k| self.attr(*self.paths.get(&k).ok_or(ENOENT)?))
        {
            Ok(a) => r.entry(&TTL, &a, 0),
            Err(e) => r.error(e),
        }
    }
    fn getattr(&mut self, _: &Request<'_>, id: u64, _: Option<u64>, r: ReplyAttr) {
        match self.attr(id) {
            Ok(a) => r.attr(&TTL, &a),
            Err(e) => r.error(e),
        }
    }
    fn readdir(&mut self, _: &Request<'_>, id: u64, _: u64, off: i64, mut r: ReplyDirectory) {
        let Ok(n) = self.node(id) else {
            return r.error(ENOENT);
        };
        if !n.dir {
            return r.error(libc::ENOTDIR);
        }
        if off < 0 {
            return r.error(EINVAL);
        }
        let parent = n.key.rsplit_once('/').map_or("", |x| x.0);
        // Cookies 1 and 2 are reserved for dot entries. Node IDs increase
        // monotonically and are never reused during a mount. Removing any
        // previously returned name therefore cannot shift the next cookie.
        if (off == 0 && r.add(id, 1, FileType::Directory, "."))
            || (off < 2 && r.add(self.paths[parent], 2, FileType::Directory, ".."))
        {
            return r.ok();
        }
        let first = (off as u64).saturating_sub(1);
        for (&ino, child) in self.nodes.range(first..) {
            if !child.linked || child.key.is_empty() {
                continue;
            }
            let (dir, name) = child.key.rsplit_once('/').unwrap_or(("", &child.key));
            if dir != n.key {
                continue;
            }
            let kind = if child.dir {
                FileType::Directory
            } else {
                FileType::RegularFile
            };
            let Some(cookie) = i64::try_from(ino).ok().and_then(|v| v.checked_add(2)) else {
                return r.error(libc::EOVERFLOW);
            };
            if r.add(ino, cookie, kind, name) {
                break;
            }
        }
        r.ok()
    }
    fn open(&mut self, _: &Request<'_>, id: u64, flags: i32, r: ReplyOpen) {
        match self.acquire(id, flags) {
            Ok(fh) => r.opened(fh, FOPEN_DIRECT_IO),
            Err(e) => r.error(e),
        }
    }
    fn create(
        &mut self,
        _: &Request<'_>,
        parent: u64,
        name: &OsStr,
        mode: u32,
        mask: u32,
        flags: i32,
        r: ReplyCreate,
    ) {
        match self.new_file(parent, name, mode & !mask, flags) {
            Ok((a, fh)) => r.created(&TTL, &a, 0, fh, FOPEN_DIRECT_IO),
            Err(e) => r.error(e),
        }
    }
    fn read(
        &mut self,
        _: &Request<'_>,
        id: u64,
        fh: u64,
        off: i64,
        size: u32,
        _: i32,
        _: Option<u64>,
        r: ReplyData,
    ) {
        let mut buf = vec![0; size.min(MAX_READ as u32) as usize];
        let result = (|| {
            if !self.handle(id, fh)?.read {
                return Err(EBADF);
            }
            self.node(id)?
                .staged()?
                .read_at(&mut buf, off.try_into().map_err(|_| EINVAL)?)
                .map_err(local)
        })();
        match result {
            Ok(n) => r.data(&buf[..n]),
            Err(e) => r.error(e),
        }
    }
    fn write(
        &mut self,
        _: &Request<'_>,
        id: u64,
        fh: u64,
        off: i64,
        data: &[u8],
        _: u32,
        _: i32,
        _: Option<u64>,
        r: ReplyWrite,
    ) {
        if off < 0 {
            return r.error(EINVAL);
        }
        let result = self.write_at(id, fh, off as u64, data);
        match self.check_edit(id, result) {
            Ok(n) => r.written(n),
            Err(e) => r.error(e),
        }
    }
    fn setattr(
        &mut self,
        _: &Request<'_>,
        id: u64,
        mode: Option<u32>,
        uid: Option<u32>,
        gid: Option<u32>,
        size: Option<u64>,
        _: Option<TimeOrNow>,
        mtime: Option<TimeOrNow>,
        _: Option<SystemTime>,
        fh: Option<u64>,
        _: Option<SystemTime>,
        _: Option<SystemTime>,
        _: Option<SystemTime>,
        _: Option<u32>,
        r: ReplyAttr,
    ) {
        let result = (|| {
            let attr = self.attr(id)?;
            if uid.is_some_and(|u| u != attr.uid) || gid.is_some_and(|g| g != attr.gid) {
                return Err(libc::EPERM);
            }
            if let Some(size) = size {
                if let Some(h) = fh {
                    if !self.handle(id, h)?.write {
                        return Err(EBADF);
                    }
                } else if self.writer(id) {
                    return Err(EBUSY);
                }
                let resized = self.resize(id, size);
                self.check_edit(id, resized)?;
                if fh.is_none() {
                    self.commit(id)?;
                    self.discard(id);
                }
            }
            let n = self.edit(id)?;
            if let Some(mode) = mode {
                n.mode = mode as u16 & 0o777
            }
            if let Some(t) = mtime {
                n.modified = match t {
                    TimeOrNow::SpecificTime(v) => v,
                    TimeOrNow::Now => SystemTime::now(),
                }
            }
            self.attr(id)
        })();
        match result {
            Ok(a) => r.attr(&TTL, &a),
            Err(e) => r.error(e),
        }
    }
    fn flush(&mut self, _: &Request<'_>, id: u64, fh: u64, _: u64, r: ReplyEmpty) {
        finish(r, self.sync(id, fh))
    }
    fn fsync(&mut self, _: &Request<'_>, id: u64, fh: u64, _: bool, r: ReplyEmpty) {
        finish(
            r,
            self.handle(id, fh)
                .map(|_| ())
                .and_then(|_| self.commit(id)),
        )
    }
    fn release(
        &mut self,
        _: &Request<'_>,
        id: u64,
        fh: u64,
        _: i32,
        _: Option<u64>,
        _: bool,
        r: ReplyEmpty,
    ) {
        if self.handle(id, fh).is_err() {
            return r.error(EBADF);
        }
        self.handles.remove(&fh);
        #[cfg(feature = "lab-multipart")]
        if self.park(id) {
            return r.ok();
        }
        self.discard(id);
        r.ok()
    }
    fn unlink(&mut self, _: &Request<'_>, parent: u64, name: &OsStr, r: ReplyEmpty) {
        finish(r, self.child(parent, name).and_then(|k| self.remove(&k)))
    }
    fn rename(
        &mut self,
        _: &Request<'_>,
        parent: u64,
        name: &OsStr,
        new_parent: u64,
        new_name: &OsStr,
        flags: u32,
        r: ReplyEmpty,
    ) {
        if parent != new_parent {
            return r.error(libc::EXDEV);
        }
        finish(
            r,
            (|| {
                self.replace(
                    self.child(parent, name)?,
                    self.child(parent, new_name)?,
                    flags,
                )
            })(),
        )
    }
    fn destroy(&mut self) {
        self.handles.clear();
        for i in self.nodes.keys().copied().collect::<Vec<_>>() {
            self.retain_name(i);
            self.discard(i)
        }
        if self.cleanup_failed {
            let _ = fs::write(
                self.root.join("cleanup-required"),
                b"Inspect source and destination objects before remounting.\n",
            );
        }
    }
}
