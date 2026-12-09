use crate::{Error, Result};
use caseless::Caseless;
use unicode_normalization::UnicodeNormalization;

pub fn collision_key(path: &str) -> String {
    path.nfd().default_case_fold().nfd().collect()
}

pub fn validate_path(path: &str) -> Result<()> {
    if path.len() > 4096 {
        return Err(Error::Limit("path bytes"));
    }
    for (index, name) in path.split('/').enumerate() {
        if index >= 128 || name.len() > 255 {
            return Err(Error::Limit("path component length or depth"));
        }
        if name.is_empty()
            || name.ends_with(['.', ' '])
            || name
                .chars()
                .any(|c| c.is_control() || "\\:<>\"|?*".contains(c))
        {
            return Err(Error::Policy("non-portable path"));
        }
        let stem = name
            .split('.')
            .next()
            .unwrap_or_default()
            .trim_end_matches(' ')
            .to_ascii_uppercase();
        if matches!(
            stem.as_str(),
            "AUX" | "CON" | "NUL" | "PRN" | "CONIN$" | "CONOUT$"
        ) || stem
            .strip_prefix("COM")
            .or_else(|| stem.strip_prefix("LPT"))
            .is_some_and(|n| {
                matches!(
                    n,
                    "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "¹" | "²" | "³"
                )
            })
        {
            return Err(Error::Policy("reserved device name"));
        }
    }
    Ok(())
}
