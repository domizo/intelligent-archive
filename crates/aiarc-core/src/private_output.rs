//! Publish sensitive derived data using the same staging guarantees as decrypted files.
use crate::{Error, Result, fsutil::Output};
use std::{fs::File, io::Write, path::Path};

/// The existing parent directory must be trusted by the caller. On Windows its
/// inherited file ACL must grant access only to the owner, SYSTEM and administrators.
pub fn publish_private_sidecar(path: &Path, header: &[u8], payload: &[u8]) -> Result<()> {
    let path = crate::fsutil::absolute_local_path(path)?;
    let parent = path
        .parent()
        .ok_or(Error::Policy("local index needs a parent directory"))?;
    // Keep the operator-selected spelling. The staging implementation opens the
    // parent without following links and publishes relative to that directory handle.
    let target = Output {
        parent: parent.to_path_buf(),
        path,
    };
    let write = |file: &mut File| {
        check_private(file)?;
        file.write_all(header)?;
        file.write_all(payload)?;
        Ok(())
    };
    #[cfg(any(target_os = "macos", target_os = "linux"))]
    {
        use std::os::unix::fs::MetadataExt;
        let parent = crate::fsutil::physical_dir(&target.parent)?
            .open(".")?
            .into_std();
        let meta = parent.metadata()?;
        if meta.uid() != rustix::process::geteuid().as_raw() || meta.mode() & 0o022 != 0 {
            return Err(Error::Policy(
                "local index needs a trusted output directory",
            ));
        }
        // On Darwin the clone destination can inherit ACLs independently of the
        // source. Validate its pinned parent before creating either name.
        #[cfg(target_os = "macos")]
        require_no_extended_acl(&parent)?;
        crate::plaintext_stage::stage_in(&target, &parent, write)
    }
    #[cfg(not(any(target_os = "macos", target_os = "linux")))]
    crate::plaintext_stage::stage(&target, write)
}

#[cfg(unix)]
pub(super) fn check_private(file: &File) -> Result<()> {
    use std::os::unix::fs::MetadataExt;
    let meta = file.metadata()?;
    if meta.uid() != rustix::process::geteuid().as_raw() || meta.mode() & 0o077 != 0 {
        return Err(Error::Policy("local index requires an owner-only file"));
    }
    #[cfg(target_os = "macos")]
    require_no_extended_acl(file)?;
    Ok(())
}

#[cfg(target_os = "macos")]
fn require_no_extended_acl(file: &File) -> Result<()> {
    use std::{ffi::c_void, os::fd::AsRawFd};
    // The Darwin mode bits do not account for explicit or inherited ACLs.
    // Require the absence of any extended ACL, including deny-only ACLs.
    unsafe extern "C" {
        fn acl_get_fd_np(fd: libc::c_int, kind: libc::c_int) -> *mut c_void;
        fn acl_free(acl: *mut c_void) -> libc::c_int;
    }
    const ACL_TYPE_EXTENDED: libc::c_int = 0x100;
    // SAFETY: borrow a live descriptor; a successful call returns an owned ACL.
    let acl = unsafe { acl_get_fd_np(file.as_raw_fd(), ACL_TYPE_EXTENDED) };
    if !acl.is_null() {
        // SAFETY: this pointer came from acl_get_fd_np and is freed once.
        unsafe {
            acl_free(acl);
        }
        return Err(Error::Policy("local index requires no extended ACL"));
    }
    let err = std::io::Error::last_os_error();
    if err.raw_os_error() != Some(libc::ENOENT) {
        return Err(err.into());
    }
    Ok(())
}

#[cfg(windows)]
pub(super) fn check_private(file: &File) -> Result<()> {
    use std::{os::windows::io::AsRawHandle, ptr};
    use windows_sys::Win32::Foundation::{CloseHandle, LocalFree};
    use windows_sys::Win32::Security::Authorization::{GetSecurityInfo, SE_FILE_OBJECT};
    use windows_sys::Win32::Security::{
        ACCESS_ALLOWED_ACE, ACE_HEADER, DACL_SECURITY_INFORMATION, EqualSid, GetAce,
        GetTokenInformation, IsWellKnownSid, OWNER_SECURITY_INFORMATION, PSID, TOKEN_QUERY,
        TOKEN_USER, TokenUser, WinBuiltinAdministratorsSid, WinLocalSystemSid,
    };
    use windows_sys::Win32::System::Threading::{GetCurrentProcess, OpenProcessToken};

    let mut token = ptr::null_mut();
    let mut length = 0;
    // TOKEN_USER followed by a SID (at most SECURITY_MAX_SID_SIZE = 68 bytes).
    // usize provides the pointer alignment required by TOKEN_USER.
    let mut token_info = [0usize; 32];
    // SAFETY: output pointers and token buffer live through both synchronous calls.
    if unsafe { OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) } == 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    let success = unsafe {
        GetTokenInformation(
            token,
            TokenUser,
            token_info.as_mut_ptr().cast(),
            std::mem::size_of_val(&token_info) as u32,
            &mut length,
        )
    };
    let token_error = std::io::Error::last_os_error();
    // SAFETY: OpenProcessToken returned this owned handle.
    unsafe {
        CloseHandle(token);
    }
    if success == 0 {
        return Err(token_error.into());
    }
    // SAFETY: successful TokenUser fills the buffer and its trailing user SID.
    let user = unsafe { (*token_info.as_ptr().cast::<TOKEN_USER>()).User.Sid };
    let trusted = |sid: PSID| {
        // SAFETY: caller supplies either the descriptor owner or an allow ACE SID.
        !sid.is_null()
            && unsafe {
                EqualSid(sid, user) != 0
                    || IsWellKnownSid(sid, WinLocalSystemSid) != 0
                    || IsWellKnownSid(sid, WinBuiltinAdministratorsSid) != 0
            }
    };
    let mut owner = ptr::null_mut();
    let mut acl = ptr::null_mut();
    let mut descriptor = ptr::null_mut();
    // SAFETY: out-pointers refer into the Windows-owned descriptor; the handle
    // remains open. Free the descriptor exactly once after inspecting all ACEs.
    let code = unsafe {
        GetSecurityInfo(
            file.as_raw_handle(),
            SE_FILE_OBJECT,
            OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
            &mut owner,
            ptr::null_mut(),
            &mut acl,
            ptr::null_mut(),
            &mut descriptor,
        )
    };
    if code != 0 {
        return Err(std::io::Error::from_raw_os_error(code as i32).into());
    }
    // SAFETY: GetSecurityInfo returned a kernel-validated ACL with its ACEs
    // and owner SID. GetAce bounds-checks the index. A standard allow ACE's
    // trailing SID begins at SidStart; other granting ACE types fail closed.
    let private = unsafe {
        trusted(owner)
            && !acl.is_null()
            && (0..u32::from((*acl).AceCount)).all(|i| {
                let mut ace = ptr::null_mut();
                if GetAce(acl, i, &mut ace) == 0 || ace.is_null() {
                    return false;
                }
                match (*ace.cast::<ACE_HEADER>()).AceType {
                    0 => {
                        let sid = (&raw mut (*ace.cast::<ACCESS_ALLOWED_ACE>()).SidStart).cast();
                        trusted(sid)
                    }
                    1 => true, // Standard deny ACE.
                    _ => false,
                }
            })
    };
    // SAFETY: successful GetSecurityInfo transfers ownership to this caller.
    unsafe {
        LocalFree(descriptor);
    }
    if !private {
        return Err(Error::Policy("local index requires a private NTFS ACL"));
    }
    Ok(())
}
