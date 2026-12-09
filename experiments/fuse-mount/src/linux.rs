use aiarc_core::{ArchiveReader, FileRecord, LocalFile, ReadLimits};
use fuser::{
    Config, Errno, FileAttr, FileHandle, FileType, Filesystem, FopenFlags, Generation, INodeNo,
    LockOwner, MountOption, OpenAccMode, OpenFlags, ReplyAttr, ReplyData, ReplyDirectory,
    ReplyEntry, ReplyOpen, Request,
};
use rustix::fs::{AtFlags, CWD, StatxAttributes, StatxFlags, statx};
use rustix::process::{getegid, geteuid};
use std::ffi::OsStr;
use std::io;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const MAX_ENTRIES: usize = 100_000;
const MAX_READ: usize = 16 << 20;
const TTL: Duration = Duration::ZERO;

#[derive(Default)]
struct DirectoryEntry {
    parent: usize,
    children: Vec<usize>,
    child_directories: u32,
}

struct View {
    reader: ArchiveReader<LocalFile>,
    // Index 0 is the virtual root, and index n corresponds to file ID n.
    entries: Vec<DirectoryEntry>,
    uid: u32,
    gid: u32,
}

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message)
}

fn inode(index: usize) -> INodeNo {
    INodeNo(index as u64 + 1)
}

fn modified(record: &FileRecord) -> SystemTime {
    let seconds = record.mtime_sec.unwrap_or(0);
    let nanos = Duration::from_nanos(u64::from(record.mtime_nsec.unwrap_or(0)));
    let whole = Duration::from_secs(seconds.unsigned_abs());
    let time = if seconds < 0 {
        UNIX_EPOCH.checked_sub(whole)
    } else {
        UNIX_EPOCH.checked_add(whole)
    };
    time.and_then(|time| time.checked_add(nanos))
        .unwrap_or(UNIX_EPOCH)
}

impl View {
    fn new(reader: ArchiveReader<LocalFile>) -> io::Result<Self> {
        let records = reader.files();
        if records.len() > MAX_ENTRIES {
            return Err(invalid("more than 100000 archive entries"));
        }
        let mut entries: Vec<DirectoryEntry> = (0..=records.len())
            .map(|_| DirectoryEntry::default())
            .collect();
        for (index, record) in (1..).zip(records) {
            let parent = match record.path.rsplit_once('/') {
                Some((path, _)) => {
                    records
                        .binary_search_by(|record| record.path.as_str().cmp(path))
                        .map_err(|_| invalid("missing parent directory"))?
                        + 1
                }
                None => 0,
            };
            entries[index].parent = parent;
            entries[parent].children.push(index);
            entries[parent].child_directories += u32::from(record.kind == 1);
        }
        Ok(Self {
            reader,
            entries,
            uid: geteuid().as_raw(),
            gid: getegid().as_raw(),
        })
    }

    fn index(&self, ino: INodeNo) -> Result<usize, Errno> {
        self.reader.check_identity().map_err(|_| Errno::EIO)?;
        ino.0
            .checked_sub(1)
            .and_then(|value| usize::try_from(value).ok())
            .filter(|&index| index < self.entries.len())
            .ok_or(Errno::ENOENT)
    }

    fn record(&self, index: usize) -> Option<&FileRecord> {
        index
            .checked_sub(1)
            .map(|index| &self.reader.files()[index])
    }

    fn name(&self, index: usize) -> &str {
        self.reader.files()[index - 1]
            .path
            .rsplit('/')
            .next()
            .unwrap_or_default()
    }

    fn kind(&self, index: usize) -> FileType {
        if self.record(index).is_none_or(|record| record.kind == 1) {
            FileType::Directory
        } else {
            FileType::RegularFile
        }
    }

    fn attr(&self, index: usize) -> FileAttr {
        let kind = self.kind(index);
        let (size, mtime) = self
            .record(index)
            .map_or((0, UNIX_EPOCH), |record| (record.size, modified(record)));
        let (perm, nlink) = if kind == FileType::Directory {
            (0o555, 2 + self.entries[index].child_directories)
        } else {
            (0o444, 1)
        };
        FileAttr {
            ino: inode(index),
            size,
            blocks: size.div_ceil(512),
            atime: mtime,
            mtime,
            ctime: mtime,
            crtime: mtime,
            kind,
            perm,
            nlink,
            uid: self.uid,
            gid: self.gid,
            rdev: 0,
            blksize: 4096,
            flags: 0,
        }
    }

    fn child(&self, index: usize, name: &OsStr) -> Result<usize, Errno> {
        if self.kind(index) != FileType::Directory {
            return Err(Errno::ENOTDIR);
        }
        let name = name.to_str().ok_or(Errno::ENOENT)?;
        let entry = &self.entries[index];
        match name {
            "." => Ok(index),
            ".." => Ok(entry.parent),
            _ => entry
                .children
                .binary_search_by(|&child| self.name(child).cmp(name))
                .map(|position| entry.children[position])
                .map_err(|_| Errno::ENOENT),
        }
    }
}

impl Filesystem for View {
    fn lookup(&self, _request: &Request, parent: INodeNo, name: &OsStr, reply: ReplyEntry) {
        match self.index(parent).and_then(|index| self.child(index, name)) {
            Ok(index) => reply.entry(&TTL, &self.attr(index), Generation(0)),
            Err(error) => reply.error(error),
        }
    }

    fn getattr(
        &self,
        _request: &Request,
        ino: INodeNo,
        _handle: Option<FileHandle>,
        reply: ReplyAttr,
    ) {
        match self.index(ino) {
            Ok(index) => reply.attr(&TTL, &self.attr(index)),
            Err(error) => reply.error(error),
        }
    }

    fn open(&self, _request: &Request, ino: INodeNo, flags: OpenFlags, reply: ReplyOpen) {
        match self.index(ino) {
            Err(error) => reply.error(error),
            Ok(index) if self.kind(index) == FileType::Directory => reply.error(Errno::EISDIR),
            Ok(_) if flags.acc_mode() != OpenAccMode::O_RDONLY => reply.error(Errno::EROFS),
            Ok(_) => reply.opened(FileHandle(ino.0), FopenFlags::FOPEN_DIRECT_IO),
        }
    }

    fn read(
        &self,
        _request: &Request,
        ino: INodeNo,
        handle: FileHandle,
        offset: u64,
        size: u32,
        _flags: OpenFlags,
        _lock_owner: Option<LockOwner>,
        reply: ReplyData,
    ) {
        let result = self.index(ino).and_then(|index| {
            let record = self
                .record(index)
                .filter(|record| record.kind == 0)
                .ok_or(Errno::EISDIR)?;
            if handle != FileHandle(ino.0) {
                return Err(Errno::EBADF);
            }
            if offset >= record.size || size == 0 {
                return Ok(Vec::new());
            }
            let length = u64::from(size).min(record.size - offset);
            self.reader
                .read_range(&record.path, offset, length)
                .map_err(|_| Errno::EIO)
        });
        match result {
            Ok(bytes) => reply.data(&bytes),
            Err(error) => reply.error(error),
        }
    }

    fn readdir(
        &self,
        _request: &Request,
        ino: INodeNo,
        _handle: FileHandle,
        offset: u64,
        mut reply: ReplyDirectory,
    ) {
        let index = match self.index(ino) {
            Ok(index) if self.kind(index) == FileType::Directory => index,
            Ok(_) => return reply.error(Errno::ENOTDIR),
            Err(error) => return reply.error(error),
        };
        let entry = &self.entries[index];
        let special = [(index, "."), (entry.parent, "..")];
        let children = entry
            .children
            .iter()
            .map(|&child| (child, self.name(child)));
        let start = usize::try_from(offset).unwrap_or(usize::MAX);
        for (ordinal, (child, name)) in special.into_iter().chain(children).enumerate().skip(start)
        {
            if reply.add(inode(child), ordinal as u64 + 1, self.kind(child), name) {
                break;
            }
        }
        reply.ok();
    }
}

fn physical_mountpoint(path: &Path) -> io::Result<PathBuf> {
    let name = path
        .file_name()
        .ok_or_else(|| invalid("provide an existing empty mount directory"))?;
    let parent = path
        .parent()
        .filter(|path| !path.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let parent = parent.canonicalize()?;
    let caller = geteuid().as_raw();
    // fuser mounts by pathname. Check the ancestors from the root down so
    // another user cannot swap a checked directory in an untrusted parent.
    let ancestors: Vec<_> = parent.ancestors().collect();
    for path in ancestors.into_iter().rev() {
        let metadata = path.symlink_metadata()?;
        let mode = metadata.mode();
        if !metadata.is_dir()
            || (metadata.uid() != 0 && metadata.uid() != caller)
            || (mode & 0o022 != 0 && mode & 0o1000 == 0)
        {
            return Err(invalid("mount directory needs trusted ancestors"));
        }
    }
    let target = parent.join(name);
    let metadata = target.symlink_metadata()?;
    if !metadata.is_dir() || metadata.uid() != caller || metadata.mode() & 0o022 != 0 {
        return Err(invalid(
            "mount directory must be physical, owned by the caller, and writable only by its owner",
        ));
    }
    let mount_stat = statx(
        CWD,
        &target,
        AtFlags::NO_AUTOMOUNT | AtFlags::SYMLINK_NOFOLLOW,
        StatxFlags::empty(),
    )?;
    let attribute = StatxAttributes::MOUNT_ROOT;
    if !mount_stat.stx_attributes_mask.contains(attribute) {
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "kernel does not report mount roots (Linux 5.8 or newer required)",
        ));
    }
    if mount_stat.stx_attributes.contains(attribute) {
        return Err(invalid("mount directory is already a mountpoint"));
    }
    if target.read_dir()?.next().transpose()?.is_some() {
        return Err(invalid("mount directory must be empty"));
    }
    Ok(target)
}

pub fn run() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args == ["--help"] {
        println!("Usage: aiarc-mount ARCHIVE MOUNT_DIRECTORY");
        return Ok(());
    }
    let [archive, directory] = args.as_slice() else {
        return Err(invalid("usage: aiarc-mount ARCHIVE MOUNT_DIRECTORY").into());
    };
    let reader = ArchiveReader::open_with_memory_limit(
        LocalFile::open(Path::new(archive))?,
        ReadLimits {
            archive_bytes: 64 << 30,
            metadata_bytes: 32 << 20,
            range_bytes: MAX_READ,
            cache_bytes: 32 << 20,
        },
        128 << 20,
    )?;
    let view = View::new(reader)?;
    let directory = physical_mountpoint(Path::new(directory))?;
    let mut config = Config::default();
    config.mount_options = vec![
        MountOption::FSName("aiarc".into()),
        MountOption::RO,
        MountOption::DefaultPermissions,
        MountOption::NoExec,
        MountOption::NoSuid,
        MountOption::NoDev,
    ];
    fuser::mount(view, directory, &config)?;
    Ok(())
}
