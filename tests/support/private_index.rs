//! A private cache folder inside a test-owned temporary directory.
use std::path::{Path, PathBuf};
#[cfg(windows)]
use std::{os::windows::ffi::OsStrExt, ptr};
#[cfg(windows)]
use windows_sys::Win32::{
    Foundation::LocalFree,
    Security::{
        Authorization::{
            EXPLICIT_ACCESS_W, GetNamedSecurityInfoW, SE_FILE_OBJECT, SET_ACCESS, SetEntriesInAclW,
            SetNamedSecurityInfoW, TRUSTEE_IS_SID, TRUSTEE_IS_USER, TRUSTEE_W,
        },
        DACL_SECURITY_INFORMATION, OWNER_SECURITY_INFORMATION, PROTECTED_DACL_SECURITY_INFORMATION,
        SUB_CONTAINERS_AND_OBJECTS_INHERIT,
    },
    Storage::FileSystem::FILE_ALL_ACCESS,
};

pub fn create(parent: &Path) -> PathBuf {
    let path = parent.join("private-index");
    std::fs::create_dir(&path).unwrap();
    #[cfg(windows)]
    restrict(&path);
    path
}

#[cfg(windows)]
fn restrict(path: &Path) {
    let name: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
    let mut owner = ptr::null_mut();
    let mut security = ptr::null_mut();
    let mut acl = ptr::null_mut();
    // SAFETY: name and output storage stay live. GetNamedSecurityInfoW owns the
    // owner SID in its returned descriptor until we free it after SetEntriesInAclW.
    unsafe {
        assert_eq!(
            GetNamedSecurityInfoW(
                name.as_ptr(),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION,
                &mut owner,
                ptr::null_mut(),
                ptr::null_mut(),
                ptr::null_mut(),
                &mut security
            ),
            0
        );
        let permission = EXPLICIT_ACCESS_W {
            grfAccessPermissions: FILE_ALL_ACCESS,
            grfAccessMode: SET_ACCESS,
            grfInheritance: SUB_CONTAINERS_AND_OBJECTS_INHERIT,
            Trustee: TRUSTEE_W {
                TrusteeForm: TRUSTEE_IS_SID,
                TrusteeType: TRUSTEE_IS_USER,
                ptstrName: owner.cast(),
                ..Default::default()
            },
        };
        let result = SetEntriesInAclW(1, &permission, ptr::null(), &mut acl);
        LocalFree(security);
        assert_eq!(result, 0);
        let result = SetNamedSecurityInfoW(
            name.as_ptr(),
            SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
            ptr::null_mut(),
            ptr::null_mut(),
            acl,
            ptr::null(),
        );
        LocalFree(acl.cast());
        assert_eq!(result, 0);
    }
}
