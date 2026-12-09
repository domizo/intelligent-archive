//! Own Vision observations returned by the still-image and video bridges.
use crate::image_probe_support::IMAGE_LIMITS;
use aiarc_core::{Error, LocalFile, ReadAt, Result};
use std::ffi::c_void;
use std::path::Path;
use std::ptr::{self, NonNull};

unsafe extern "C" {
    fn ia_probe_image_feature(
        bytes: *const u8,
        length: usize,
        out: *mut *mut c_void,
        elements: *mut u32,
    ) -> i32;
    fn ia_probe_image_distance(left: *mut c_void, right: *mut c_void, out: *mut f32) -> bool;
    fn ia_probe_image_release(handle: *mut c_void);
}

pub(crate) struct Feature {
    handle: NonNull<c_void>,
    pub(crate) elements: u32,
}

impl Feature {
    pub(crate) fn load_query(path: &Path) -> Result<Self> {
        let file = LocalFile::open(path)?;
        let size = file.len()?;
        if size > IMAGE_LIMITS.file_bytes {
            return Err(Error::Limit("query image bytes"));
        }
        let mut bytes = vec![0; size as usize];
        file.read_exact_at(0, &mut bytes)?;
        Self::generate(&bytes)
    }

    pub(crate) fn generate(bytes: &[u8]) -> Result<Self> {
        let mut handle = ptr::null_mut();
        let mut elements = 0;
        // Native code borrows the bytes during this call and retains the returned observation.
        let status = unsafe {
            ia_probe_image_feature(bytes.as_ptr(), bytes.len(), &mut handle, &mut elements)
        };
        match status {
            // A successful call transfers one retained observation.
            0 => unsafe { Self::from_retained(handle, elements) },
            1 => Err(Error::Invalid(
                "expected a decodable single-frame PNG or JPEG",
            )),
            2 => Err(Error::Limit("image byte or pixel budget")),
            _ => Err(Error::Unsupported(
                "Apple Vision FeaturePrint revision 2 unavailable",
            )),
        }
    }

    /// The caller transfers ownership of the retained native observation.
    pub(crate) unsafe fn from_retained(handle: *mut c_void, elements: u32) -> Result<Self> {
        let handle = NonNull::new(handle).ok_or(Error::Invalid("empty Image FeaturePrint"))?;
        let feature = Self { handle, elements };
        if !(1..=2048).contains(&elements) {
            return Err(Error::Unsupported("Image FeaturePrint dimension"));
        }
        Ok(feature)
    }

    pub(crate) fn distance(&self, other: &Self) -> Result<f32> {
        let mut distance = 0.0;
        // Both observations are retained for the duration of this comparison.
        if self.elements == other.elements
            && unsafe {
                ia_probe_image_distance(self.handle.as_ptr(), other.handle.as_ptr(), &mut distance)
            }
            && distance.is_finite()
            && distance >= 0.0
        {
            Ok(distance)
        } else {
            Err(Error::Invalid("incompatible Image FeaturePrint distance"))
        }
    }
}

impl Drop for Feature {
    fn drop(&mut self) {
        unsafe { ia_probe_image_release(self.handle.as_ptr()) }
    }
}
