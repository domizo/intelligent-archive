//! Stage plaintext with an OS-managed lifetime and publish without replacing an output.

#[cfg(any(target_os = "macos", target_os = "linux"))]
#[path = "unix.rs"]
mod platform;
#[cfg(windows)]
#[path = "windows.rs"]
mod platform;

#[cfg(all(
    feature = "private-output",
    any(target_os = "macos", target_os = "linux")
))]
pub(crate) use platform::stage_in;

#[cfg(any(
    windows,
    all(feature = "protection", any(target_os = "macos", target_os = "linux"))
))]
pub(crate) use platform::stage;

#[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
pub(crate) fn stage(
    _: &crate::fsutil::Output,
    _: impl FnOnce(&mut std::fs::File) -> crate::Result<()>,
) -> crate::Result<()> {
    Err(crate::Error::Unsupported(
        "private plaintext staging unavailable",
    ))
}
