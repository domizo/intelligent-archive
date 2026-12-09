use crate::fsutil::{Output, physical_dir, publication_error};
use crate::{Error, Result};
use cap_std::fs::{Dir, OpenOptions, OpenOptionsExt};
use std::fs::File;
use std::io;
use std::mem::{offset_of, size_of};
use std::os::windows::{ffi::OsStrExt, io::AsRawHandle};
use windows_sys::Wdk::Storage::FileSystem::{
    FILE_LINK_INFORMATION, FileLinkInformation, NtSetInformationFile,
};
use windows_sys::Win32::Foundation::{HANDLE, RtlNtStatusToDosError, STATUS_SUCCESS};
use windows_sys::Win32::Storage::FileSystem::{FILE_FLAG_DELETE_ON_CLOSE, FILE_SHARE_READ};
use windows_sys::Win32::System::IO::IO_STATUS_BLOCK;

// FILE_LINK_INFORMATION ends in a variable-length UTF-16 name. Reserve space for one NTFS
// basename and keep the native field offsets on both 32-bit and 64-bit Windows.
const MAX_BASENAME: usize = 255;
const INVALID_NAME_UNITS: [u16; 4] = [0, b'/' as u16, b':' as u16, b'\\' as u16];

#[repr(C)]
struct LinkInformation {
    replace_if_exists: u32,
    root_directory: HANDLE,
    name_bytes: u32,
    name: [u16; MAX_BASENAME],
}

const _: () = {
    assert!(
        offset_of!(LinkInformation, root_directory)
            == offset_of!(FILE_LINK_INFORMATION, RootDirectory)
    );
    assert!(
        offset_of!(LinkInformation, name_bytes)
            == offset_of!(FILE_LINK_INFORMATION, FileNameLength)
    );
    assert!(offset_of!(LinkInformation, name) == offset_of!(FILE_LINK_INFORMATION, FileName));
};

pub(crate) fn stage(target: &Output, write: impl FnOnce(&mut File) -> Result<()>) -> Result<()> {
    let basename = target
        .path
        .file_name()
        .ok_or(Error::Policy("output needs a new name"))?;
    let wide: Vec<u16> = basename.encode_wide().take(MAX_BASENAME + 1).collect();
    if wide.is_empty()
        || wide.len() > MAX_BASENAME
        || wide.iter().any(|unit| INVALID_NAME_UNITS.contains(unit))
    {
        return Err(Error::Policy("invalid plaintext output name"));
    }

    let parent = physical_dir(&target.parent)?;
    let mut file = tempfile::Builder::new()
        .prefix(".aiarc-decrypt-")
        // Let Windows remove the link bound to the handle. In particular, do not ask
        // the tempfile path guard to delete a potentially reused path by name.
        .disable_cleanup(true)
        .make_in(&target.parent, |path| {
            let name = path
                .file_name()
                .ok_or_else(|| io::Error::other("temporary file needs a name"))?;
            let file = parent.open_with(
                name,
                OpenOptions::new()
                    .read(true)
                    .write(true)
                    .create_new(true)
                    .share_mode(FILE_SHARE_READ)
                    .custom_flags(FILE_FLAG_DELETE_ON_CLOSE),
            )?;
            Ok(file.into_std())
        })?
        .into_file();
    // The requested output must still be missing after the empty stage exists. In particular,
    // never write through a stage reachable by the output name or its NTFS short-name alias.
    match parent.symlink_metadata(basename) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(error.into()),
        Ok(_) => return Err(Error::Policy("output already exists")),
    }
    write(&mut file)?;
    file.sync_all()?;
    publish(&parent, &file, &wide)?;
    // Delete-on-close removes the original link; the new link is retained.
    drop(file);
    Ok(())
}

fn publish(parent: &Dir, file: &File, name: &[u16]) -> Result<()> {
    let mut information = LinkInformation {
        replace_if_exists: 0,
        root_directory: parent.as_raw_handle(),
        name_bytes: size_of_val(name) as u32,
        name: [0; MAX_BASENAME],
    };
    information.name[..name.len()].copy_from_slice(name);
    let length = size_of::<FILE_LINK_INFORMATION>()
        .max(offset_of!(LinkInformation, name) + size_of_val(name)) as u32;
    let mut status_block = IO_STATUS_BLOCK::default();
    // SAFETY: both file and parent remain open. The file handle is synchronous, the C-layout
    // buffer contains length bytes and the IO_STATUS_BLOCK stays live until completion.
    let status = unsafe {
        NtSetInformationFile(
            file.as_raw_handle(),
            &mut status_block,
            (&raw const information).cast(),
            length,
            FileLinkInformation,
        )
    };
    if status != STATUS_SUCCESS {
        // SAFETY: this call only converts the returned NTSTATUS value.
        let error = unsafe { RtlNtStatusToDosError(status) };
        return Err(publication_error(io::Error::from_raw_os_error(
            error as i32,
        )));
    }
    Ok(())
}
