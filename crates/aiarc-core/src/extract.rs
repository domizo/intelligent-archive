use crate::fsutil::{Output, physical_dir, publication_error, publish_directory, record_parent};
use crate::{ArchiveReader, Error, FileRecord, ReadAt, Result};
use aiarc_format::{MAX_FILES, MAX_LOGICAL, validate_path};
use cap_fs_ext::{DirExt, FollowSymlinks, OpenOptionsFollowExt};
use cap_std::fs::{Dir, OpenOptions};
use std::collections::{BTreeSet, HashSet};
use std::fs::File;
use std::io::{self, Write};
use std::path::Path;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[derive(Clone, Debug)]
pub struct ExtractPolicy {
    pub max_bytes: u64,
    pub max_entries: usize,
    pub timeout: Duration,
}

impl Default for ExtractPolicy {
    fn default() -> Self {
        Self {
            max_bytes: MAX_LOGICAL,
            max_entries: MAX_FILES,
            timeout: Duration::from_secs(24 * 3600),
        }
    }
}

static EXTRACTING: AtomicUsize = AtomicUsize::new(0);

struct Permit;

impl Permit {
    fn acquire() -> Result<Self> {
        EXTRACTING
            .try_update(Ordering::AcqRel, Ordering::Acquire, |n| {
                (n < 4).then_some(n + 1)
            })
            .map_err(|_| Error::Limit("concurrent extractions"))?;
        Ok(Self)
    }
}

impl Drop for Permit {
    fn drop(&mut self) {
        EXTRACTING.fetch_sub(1, Ordering::Release);
    }
}

struct Selection<'a> {
    selected: HashSet<&'a str>,
    parents: HashSet<&'a str>,
}

impl<'a> Selection<'a> {
    fn new(paths: &'a [String], files: &[FileRecord]) -> Result<Self> {
        if paths.len() > MAX_FILES {
            return Err(Error::Limit("selection size"));
        }
        let mut selected = HashSet::new();
        let mut parents = HashSet::new();
        for path in paths {
            validate_path(path)?;
            files
                .binary_search_by(|entry| entry.path.as_str().cmp(path))
                .map_err(|_| Error::Policy("selection does not exist"))?;
            selected.insert(path.as_str());
            parents.extend(path.match_indices('/').map(|(i, _)| &path[..i]));
        }
        Ok(Self { selected, parents })
    }

    fn includes(&self, path: &str) -> bool {
        self.selected.is_empty()
            || self.parents.contains(path)
            || self.selected.contains(path)
            || path
                .match_indices('/')
                .any(|(i, _)| self.selected.contains(&path[..i]))
    }
}

struct DeadlineWriter<'a> {
    file: &'a mut File,
    start: Instant,
    timeout: Duration,
}

impl Write for DeadlineWriter<'_> {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        if self.start.elapsed() >= self.timeout {
            return Err(io::ErrorKind::TimedOut.into());
        }
        self.file.write(buf)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.file.flush()
    }
}

fn timestamp(seconds: i64, nanos: u32) -> Option<SystemTime> {
    let seconds = if seconds < 0 {
        UNIX_EPOCH.checked_sub(Duration::from_secs(seconds.unsigned_abs()))
    } else {
        UNIX_EPOCH.checked_add(Duration::from_secs(seconds as u64))
    }?;
    seconds.checked_add(Duration::from_nanos(nanos.into()))
}

fn attributes(
    file: &File,
    record: &FileRecord,
    warnings: &mut BTreeSet<&'static str>,
) -> Result<()> {
    if let (Some(sec), Some(nsec)) = (record.mtime_sec, record.mtime_nsec) {
        let requested = timestamp(sec, nsec);
        match requested {
            Some(time) if file.set_modified(time).is_ok() => {
                if file.metadata()?.modified().ok() != Some(time) {
                    warnings.insert("filesystem rounded a modification timestamp");
                }
            }
            _ => {
                warnings.insert("filesystem could not restore a modification timestamp");
            }
        }
    }
    if let Some(mode) = record.mode {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let safe_mode = (mode & 0o755) | if record.kind == 1 { 0o700 } else { 0o600 };
            if safe_mode != mode {
                warnings.insert("permissions restricted by the local extraction policy");
            }
            file.set_permissions(std::fs::Permissions::from_mode(u32::from(safe_mode)))?;
        }
        #[cfg(not(unix))]
        {
            let _ = mode;
            warnings.insert("POSIX permissions unavailable on this platform");
        }
    }
    Ok(())
}

enum StagingSync {
    PerEntry,
    #[cfg(target_os = "macos")]
    LocalApfs {
        device: u64,
    },
}

impl StagingSync {
    fn for_directory(_root: &Dir) -> Self {
        #[cfg(target_os = "macos")]
        {
            use cap_std::fs::MetadataExt;
            if let Ok(mount) = rustix::fs::fstatfs(_root)
                && mount.f_flags & libc::MNT_LOCAL as u32 != 0
                && mount.f_fstypename.map(|c| c as u8).starts_with(b"apfs\0")
                && let Ok(meta) = _root.dir_metadata()
            {
                return Self::LocalApfs { device: meta.dev() };
            }
        }
        Self::PerEntry
    }

    fn sync_entry(&self, file: &File) -> io::Result<()> {
        #[cfg(target_os = "macos")]
        {
            use std::os::unix::fs::MetadataExt;
            if let Self::LocalApfs { device } = self
                && file.metadata()?.dev() == *device
            {
                return rustix::io::retry_on_intr(|| rustix::fs::fsync(file)).map_err(Into::into);
            }
        }
        file.sync_all()
    }

    #[cfg(unix)]
    fn sync_root(&self, root: &Dir) -> io::Result<()> {
        let dir = root.open(".")?.into_std();
        #[cfg(target_os = "macos")]
        if matches!(self, Self::LocalApfs { .. }) {
            // Darwin's F_FULLFSYNC also makes earlier fsyncs on this device durable.
            // Complete it before the rename makes any member visible at the final name.
            return rustix::io::retry_on_intr(|| rustix::fs::fcntl_fullfsync(&dir))
                .map_err(Into::into);
        }
        dir.sync_all()
    }
}

#[cfg(target_os = "macos")]
const SMALL_FILE_BYTES: u64 = 1 << 20;
#[cfg(target_os = "macos")]
const MIN_PARALLEL_SIBLINGS: usize = 32;

#[cfg(target_os = "macos")]
fn restore_siblings(
    records: &[&FileRecord],
    restore: impl Fn(&FileRecord, &mut BTreeSet<&'static str>) -> Result<()> + Sync,
    warnings: &mut BTreeSet<&'static str>,
) -> Result<()> {
    use std::{sync::atomic::AtomicBool, thread};

    let stopped = AtomicBool::new(false);
    let run = |part: &[&FileRecord]| -> Result<BTreeSet<&'static str>> {
        let mut local = BTreeSet::new();
        for record in part {
            if stopped.load(Ordering::Relaxed) {
                break;
            }
            restore(record, &mut local).inspect_err(|_| stopped.store(true, Ordering::Relaxed))?;
        }
        Ok(local)
    };
    const MAX_WORKERS: usize = 4;
    let stride = records.len().div_ceil(MAX_WORKERS);
    thread::scope(|scope| {
        let mut workers = Vec::with_capacity(MAX_WORKERS - 1);
        let mut remaining = records;
        while remaining.len() > stride {
            let (part, tail) = remaining.split_at(stride);
            let Ok(worker) = thread::Builder::new().spawn_scoped(scope, || run(part)) else {
                // If thread creation is unavailable, the caller handles the unscheduled tail.
                break;
            };
            workers.push(worker);
            remaining = tail;
        }

        let mut result = run(remaining).map(|found| warnings.extend(found));
        // Always join every worker before returning the first error and dropping staging.
        for worker in workers {
            let outcome = worker
                .join()
                .unwrap_or_else(|_| Err(io::Error::other("extraction worker panicked").into()));
            result = result.and(outcome.map(|found| warnings.extend(found)));
        }
        result
    })
}

impl<R: ReadAt> ArchiveReader<R> {
    pub fn extract(&self, selection: &[String], output: &Path) -> Result<Vec<String>> {
        self.extract_with_policy(selection, output, &ExtractPolicy::default())
    }

    pub fn extract_with_policy(
        &self,
        selection: &[String],
        output: &Path,
        policy: &ExtractPolicy,
    ) -> Result<Vec<String>> {
        self.extract_reporting(selection, output, policy, None)
    }

    /// Returning an error from progress aborts staging; the last check occurs before publication.
    pub fn extract_with_progress(
        &self,
        selection: &[String],
        output: &Path,
        policy: &ExtractPolicy,
        progress: &(dyn Fn(u64, u64) -> Result<()> + Sync),
    ) -> Result<Vec<String>> {
        self.extract_reporting(selection, output, policy, Some(progress))
    }

    fn extract_reporting(
        &self,
        selection: &[String],
        output: &Path,
        policy: &ExtractPolicy,
        progress: Option<&(dyn Fn(u64, u64) -> Result<()> + Sync)>,
    ) -> Result<Vec<String>> {
        self.check_identity()?;
        let _permit = Permit::acquire()?;
        let start = Instant::now();
        let completed = AtomicU64::new(0);
        let total = AtomicU64::new(0);
        let deadline = || {
            if let Some(report) = progress {
                report(
                    completed.load(Ordering::Relaxed),
                    total.load(Ordering::Relaxed),
                )?;
            }
            if start.elapsed() >= policy.timeout {
                Err(Error::Limit("extraction deadline"))
            } else {
                Ok(())
            }
        };
        let target = Output::new(output)?;
        let selection = Selection::new(selection, self.files())?;
        let mut planned = Vec::new();
        let mut bytes = 0u64;
        for entry in self.files() {
            deadline()?;
            if selection.includes(&entry.path) {
                if planned.len() >= policy.max_entries.min(MAX_FILES) {
                    return Err(Error::Limit("extraction entry count"));
                }
                bytes = bytes
                    .checked_add(entry.size)
                    .filter(|v| *v <= policy.max_bytes.min(MAX_LOGICAL))
                    .ok_or(Error::Limit("extraction bytes"))?;
                planned.push(entry);
            }
        }
        if fs2::available_space(&target.parent)? < bytes {
            return Err(Error::Limit("insufficient free disk space"));
        }
        total.store(bytes, Ordering::Relaxed);
        let mut builder = tempfile::Builder::new();
        builder.prefix(".aiarc-extract-");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            builder.permissions(std::fs::Permissions::from_mode(0o700));
        }
        let staging = builder.tempdir_in(&target.parent)?;
        let root = physical_dir(staging.path())?;
        let sync = StagingSync::for_directory(&root);
        let mut warnings = BTreeSet::new();
        #[cfg(target_os = "macos")]
        let groups = planned.chunk_by(|a, b| {
            matches!(sync, StagingSync::LocalApfs { .. })
                && a.kind == 0
                && b.kind == 0
                && a.size <= SMALL_FILE_BYTES
                && b.size <= SMALL_FILE_BYTES
                && a.path.rsplit_once('/').map(|(p, _)| p)
                    == b.path.rsplit_once('/').map(|(p, _)| p)
        });
        #[cfg(not(target_os = "macos"))]
        let groups = planned.chunks(1);
        for group in groups {
            deadline()?;
            let first = group[0];
            let (parent, name) = record_parent(&root, &first.path)?;
            if first.kind == 1 {
                parent.create_dir(name).map_err(publication_error)?;
                continue;
            }
            let restore =
                |record: &FileRecord, warnings: &mut BTreeSet<&'static str>| -> Result<()> {
                    deadline()?;
                    let name = record
                        .path
                        .rsplit_once('/')
                        .map_or(record.path.as_str(), |(_, name)| name);
                    let mut opts = OpenOptions::new();
                    opts.create_new(true).write(true).follow(FollowSymlinks::No);
                    let mut file = parent
                        .open_with(name, &opts)
                        .map_err(publication_error)?
                        .into_std();
                    let mut sink = DeadlineWriter {
                        file: &mut file,
                        start,
                        timeout: policy.timeout,
                    };
                    match self.copy_file_to_progress(&record.path, &mut sink, |written| {
                        if let Some(report) = progress {
                            report(
                                completed.fetch_add(written, Ordering::Relaxed) + written,
                                bytes,
                            )?;
                        }
                        Ok(())
                    }) {
                        Err(Error::Io(e)) if e.kind() == io::ErrorKind::TimedOut => {
                            return Err(Error::Limit("extraction deadline"));
                        }
                        result => result?,
                    }
                    attributes(&file, record, warnings)?;
                    sync.sync_entry(&file)?;
                    Ok(())
                };
            #[cfg(target_os = "macos")]
            if group.len() >= MIN_PARALLEL_SIBLINGS {
                restore_siblings(group, restore, &mut warnings)?;
                continue;
            }
            for record in group {
                restore(record, &mut warnings)?;
            }
        }
        // Children must exist before restoring their parent's mtime and permissions.
        for record in planned.iter().rev().filter(|r| r.kind == 1) {
            deadline()?;
            let (parent, name) = record_parent(&root, &record.path)?;
            let dir = parent.open_dir_nofollow(name)?;
            // On Linux a capability may be O_PATH. Acquire a read descriptor
            // relative to the same directory for times, permissions and fsync.
            #[cfg(unix)]
            let dir = dir.open(".")?.into_std();
            #[cfg(not(unix))]
            let dir = dir.into_std_file();
            attributes(&dir, record, &mut warnings)?;
            #[cfg(unix)]
            sync.sync_entry(&dir)?;
        }
        #[cfg(unix)]
        sync.sync_root(&root)?;
        drop(root);
        self.check_identity()?;
        deadline()?;
        publish_directory(staging.path(), &target)?;
        // Disarm TempDir after moving it, so cleanup never acts on its old name.
        let _ = staging.keep();
        Ok(warnings.into_iter().map(str::to_owned).collect())
    }
}
