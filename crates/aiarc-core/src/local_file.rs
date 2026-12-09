use crate::{Error, ReadAt, Result};
use std::fs::{File, Metadata, OpenOptions};
use std::io;
use std::path::Path;
use std::time::SystemTime;

#[derive(PartialEq, Eq)]
struct Stamp {
    length: u64,
    modified: SystemTime,
    #[cfg(unix)]
    change: (i64, i64),
}
impl Stamp {
    fn from(meta: &Metadata) -> io::Result<Self> {
        #[cfg(unix)]
        use std::os::unix::fs::MetadataExt;
        Ok(Self {
            length: meta.len(),
            modified: meta.modified()?,
            #[cfg(unix)]
            change: (meta.ctime(), meta.ctime_nsec()),
        })
    }
}

pub struct LocalFile {
    file: File,
    stamp: Stamp,
    #[cfg(not(unix))]
    cursor: std::sync::Mutex<()>,
}
impl LocalFile {
    pub fn open(path: &Path) -> Result<Self> {
        Self::from_file(Self::read_options().open(path)?)
    }

    /// Pin a regular input without following links in any component. For a
    /// local allowlist, a Windows UNC or device namespace could trigger remote
    /// I/O or device access, so accept only local disk paths there.
    pub fn open_nofollow(path: &Path) -> Result<Self> {
        let absolute = crate::fsutil::absolute_local_path(path)?;
        let name = absolute
            .file_name()
            .ok_or(Error::Policy("expected a file name"))?;
        let parent = crate::fsutil::search_dir(
            absolute
                .parent()
                .ok_or(Error::Policy("expected a parent directory"))?,
        )?;
        let options = cap_std::fs::OpenOptions::new();
        #[cfg(windows)]
        let options = {
            use cap_std::fs::OpenOptionsExt;
            let mut options = options;
            options.share_mode(windows_sys::Win32::Storage::FileSystem::FILE_SHARE_READ);
            options
        };
        Self::from_file(crate::fsutil::open_regular_nofollow(&parent, name, options)?.into_std())
    }

    /// Open a security-sensitive input for the lifetime of the operation.
    ///
    /// On Windows, open with read-only sharing so incompatible write and delete
    /// handles cannot coexist. On Unix, use the usual pinned handle and checks
    /// for changes to the opened file.
    #[cfg(feature = "protection")]
    pub fn open_stable(path: &Path) -> Result<Self> {
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            use windows_sys::Win32::Storage::FileSystem::FILE_SHARE_READ;
            let mut options = Self::read_options();
            options.share_mode(FILE_SHARE_READ);
            Self::from_file(options.open(path)?)
        }
        #[cfg(not(windows))]
        Self::open(path)
    }

    /// Confirm that this pinned file is private before reading derived plaintext.
    #[cfg(feature = "private-output")]
    pub fn check_private(&self) -> Result<()> {
        crate::private_output::check_private(&self.file)
    }

    fn read_options() -> OpenOptions {
        let mut options = OpenOptions::new();
        options.read(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.custom_flags(rustix::fs::OFlags::NONBLOCK.bits() as i32);
        }
        options
    }

    pub(crate) fn from_file(file: File) -> Result<Self> {
        let meta = file.metadata()?;
        if !meta.is_file() {
            return Err(Error::Policy("archive must be a regular file"));
        }
        Ok(Self {
            file,
            stamp: Stamp::from(&meta)?,
            #[cfg(not(unix))]
            cursor: std::sync::Mutex::new(()),
        })
    }
}

#[cfg(all(test, windows, feature = "protection"))]
mod tests {
    use super::*;
    use std::os::windows::fs::OpenOptionsExt;
    use windows_sys::Win32::Foundation::ERROR_SHARING_VIOLATION;
    use windows_sys::Win32::Storage::FileSystem::DELETE;

    #[test]
    fn stable_open_shares_reads_but_excludes_write_and_delete_handles() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("stable-input");
        std::fs::write(&path, b"synthetic input").unwrap();

        let mut write_options = OpenOptions::new();
        write_options.write(true);
        let mut delete_options = OpenOptions::new();
        delete_options.access_mode(DELETE);
        for incompatible in [write_options, delete_options] {
            let stable = LocalFile::open_stable(&path).unwrap();
            assert!(LocalFile::open(&path).is_ok());
            let error = incompatible.open(&path).unwrap_err();
            assert_eq!(error.raw_os_error(), Some(ERROR_SHARING_VIOLATION as i32));
            drop(stable);

            let competing_handle = incompatible.open(&path).unwrap();
            assert!(
                matches!(LocalFile::open_stable(&path), Err(Error::Io(error))
                if error.raw_os_error() == Some(ERROR_SHARING_VIOLATION as i32))
            );
            drop(competing_handle);
        }
        assert!(LocalFile::open_stable(&path).is_ok());
    }
}
impl ReadAt for LocalFile {
    fn len(&self) -> Result<u64> {
        self.check_identity()?;
        Ok(self.stamp.length)
    }
    fn check_identity(&self) -> Result<()> {
        if Stamp::from(&self.file.metadata()?)? != self.stamp {
            return Err(Error::Policy("opened archive has changed"));
        }
        Ok(())
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        self.check_identity()?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::FileExt;
            self.file.read_exact_at(buf, offset)?;
        }
        #[cfg(not(unix))]
        {
            use std::io::{Read, Seek, SeekFrom};
            let _guard = self
                .cursor
                .lock()
                .map_err(|_| Error::Policy("file cursor unavailable"))?;
            let mut file = &self.file;
            file.seek(SeekFrom::Start(offset))?;
            file.read_exact(buf)?;
        }
        self.check_identity()
    }
}
