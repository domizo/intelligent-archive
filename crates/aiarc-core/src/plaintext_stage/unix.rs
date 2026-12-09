#[cfg(any(feature = "protection", test))]
use crate::fsutil::physical_dir;
use crate::fsutil::{Output, publication_error};
use crate::{Error, Result};
use std::{ffi::OsStr, fs::File, io};

#[cfg(any(feature = "protection", test))]
pub(crate) fn stage(target: &Output, write: impl FnOnce(&mut File) -> Result<()>) -> Result<()> {
    // An O_PATH capability may not support fsync. Acquire a read handle to the same directory.
    let parent = physical_dir(&target.parent)?.open(".")?.into_std();
    stage_in(target, &parent, write)
}

pub(crate) fn stage_in(
    target: &Output,
    parent: &File,
    write: impl FnOnce(&mut File) -> Result<()>,
) -> Result<()> {
    let name = target
        .path
        .file_name()
        .ok_or(Error::Policy("output needs a new name"))?;
    stage_and_publish(parent, &target.parent, name, write)?;
    parent.sync_all().map_err(|error| {
        io::Error::new(
            error.kind(),
            format!("output published, parent directory sync failed: {error}"),
        )
    })?;
    Ok(())
}

#[cfg(target_os = "linux")]
fn stage_and_publish(
    parent: &File,
    _parent_path: &std::path::Path,
    name: &OsStr,
    write: impl FnOnce(&mut File) -> Result<()>,
) -> Result<()> {
    use rustix::fs::{AtFlags, Mode, OFlags, fstat, linkat, openat, statat};
    use std::os::fd::AsRawFd;

    // The kernel allows ordinary users to link an O_TMPFILE inode via a procfs magic link.
    // Use the existing procfs validator instead of resolving an unchecked absolute path.
    let proc_fds = rustix_linux_procfs::proc_self_fd().map_err(|error| {
        stage_error(
            "cannot open verified procfs for unnamed plaintext staging",
            error,
        )
    })?;
    let mut file = File::from(
        openat(
            parent,
            ".",
            OFlags::TMPFILE | OFlags::RDWR | OFlags::CLOEXEC,
            Mode::RUSR | Mode::WUSR,
        )
        .map_err(|error| stage_error("cannot create unnamed plaintext stage", error))?,
    );
    let fd_name = file.as_raw_fd().to_string();
    let stage_info = fstat(&file).map_err(io::Error::from)?;
    let linked_info = statat(proc_fds, fd_name.as_str(), AtFlags::empty())
        .map_err(|error| stage_error("cannot verify procfs plaintext stage handle", error))?;
    if stage_info.st_nlink != 0
        || (stage_info.st_dev, stage_info.st_ino) != (linked_info.st_dev, linked_info.st_ino)
    {
        return Err(Error::Policy("unexpected unnamed plaintext stage identity"));
    }
    write(&mut file)?;
    file.sync_all()?;
    linkat(
        proc_fds,
        fd_name.as_str(),
        parent,
        name,
        AtFlags::SYMLINK_FOLLOW,
    )
    .map_err(|error| publication_error(error.into()))
}

#[cfg(target_os = "macos")]
fn stage_and_publish(
    parent: &File,
    parent_path: &std::path::Path,
    name: &OsStr,
    write: impl FnOnce(&mut File) -> Result<()>,
) -> Result<()> {
    use std::ffi::CString;
    use std::os::{fd::AsRawFd, unix::ffi::OsStrExt, unix::fs::MetadataExt};

    let name = CString::new(name.as_bytes()).map_err(|_| Error::Policy("invalid output name"))?;
    let mut file = tempfile::tempfile_in(parent_path)
        .map_err(|error| stage_error("cannot create unnamed plaintext stage", error))?;
    // tempfile opens a fresh empty file and unlinks it. Confirm the unlink succeeded before any
    // plaintext is written, and that the stage and the retained parent are on the same volume.
    let metadata = file.metadata()?;
    if metadata.nlink() != 0 || metadata.dev() != parent.metadata()?.dev() {
        return Err(Error::Policy("unexpected unnamed plaintext stage identity"));
    }
    write(&mut file)?;
    file.sync_all()?;
    // SAFETY: Both descriptors remain open during the call and name is a NUL-terminated basename.
    // fclonefileat either creates a complete copy-on-write clone or fails without replacing it.
    let result =
        unsafe { libc::fclonefileat(file.as_raw_fd(), parent.as_raw_fd(), name.as_ptr(), 0) };
    if result == 0 {
        Ok(())
    } else {
        let error = io::Error::last_os_error();
        if error.kind() == io::ErrorKind::Unsupported {
            return Err(stage_error(
                "cannot publish unnamed plaintext stage with clonefile",
                error,
            ));
        }
        Err(publication_error(error))
    }
}

fn stage_error(message: &str, error: impl Into<io::Error>) -> Error {
    let error = error.into();
    io::Error::new(error.kind(), format!("{message}: {error}")).into()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::io::Write;

    #[test]
    fn staging_is_unnamed_and_cancellation_preserves_other_files() -> Result<()> {
        let workspace = tempfile::tempdir_in(std::env::temp_dir().canonicalize()?)?;
        let destination = workspace.path().join("final.aiarc");
        let other = workspace.path().join("keep.txt");
        fs::write(&other, b"keep")?;
        let failure = stage(&Output::new(&destination)?, |file| {
            file.write_all(b"partial plaintext")?;
            let entries = fs::read_dir(workspace.path())?.collect::<io::Result<Vec<_>>>()?;
            assert_eq!(entries.len(), 1);
            assert_eq!(entries[0].path(), other);
            Err(Error::Policy("cancel staging"))
        });
        assert!(matches!(failure, Err(Error::Policy("cancel staging"))));
        assert_eq!(fs::read_dir(workspace.path())?.count(), 1);
        assert_eq!(fs::read(other)?, b"keep");
        Ok(())
    }

    #[test]
    fn late_output_conflict_is_preserved_and_retry_publishes() -> Result<()> {
        let workspace = tempfile::tempdir_in(std::env::temp_dir().canonicalize()?)?;
        let destination = workspace.path().join("final.aiarc");
        let planned = Output::new(&destination)?;
        let failure = stage(&planned, |file| {
            file.write_all(b"new archive")?;
            File::create_new(&destination)?.write_all(b"winner archive")?;
            Ok(())
        });
        assert!(matches!(
            failure,
            Err(Error::Policy("output already exists"))
        ));
        assert_eq!(fs::read(&destination)?, b"winner archive");
        assert_eq!(fs::read_dir(workspace.path())?.count(), 1);

        let retry = workspace.path().join("retried.aiarc");
        stage(&Output::new(&retry)?, |file| {
            Ok(file.write_all(b"new archive")?)
        })?;
        assert_eq!(fs::read(retry)?, b"new archive");
        assert_eq!(fs::read(destination)?, b"winner archive");
        assert_eq!(fs::read_dir(workspace.path())?.count(), 2);
        Ok(())
    }
}
