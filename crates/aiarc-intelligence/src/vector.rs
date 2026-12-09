//! Local, opt-in embeddings. The basic reader never links this module.
use crate::Evidence;
use aiarc_core::{Error, Result};
use serde::{Deserialize, Serialize};
use std::time::{Duration, Instant};

const MAX_BLOB: usize = 16 << 20;
const MAX_DIM: usize = 2048;
const MAGIC: &[u8; 8] = b"IAVEC001";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ModelInfo {
    pub id: String,
    pub revision: u32,
    pub dimension: usize,
    pub dtype: String,
    pub metric: String,
    pub normalization: String,
    pub preprocessing: String,
    pub license: String,
}

pub struct LocalModel {
    info: ModelInfo,
    #[cfg(target_os = "macos")]
    native: native::Model,
}

#[cfg(target_os = "macos")]
mod native {
    use aiarc_core::{Error, Result};
    use std::{ffi::c_void, ptr::NonNull, sync::Mutex};

    unsafe extern "C" {
        fn ia_embedding_open(kind: u32, revision: *mut u32, dimension: *mut u32) -> *mut c_void;
        fn ia_embedding_close(model: *mut c_void);
        fn ia_embedding_encode(
            model: *mut c_void,
            kind: u32,
            text: *const u8,
            len: usize,
            out: *mut f32,
            dimension: u32,
        ) -> bool;
    }

    struct Handle(NonNull<c_void>);
    // NLEmbedding does not allow concurrent calls on one instance. The enclosing
    // mutex ensures exclusive access even when MCP moves work to another thread.
    unsafe impl Send for Handle {}
    impl Drop for Handle {
        fn drop(&mut self) {
            // SAFETY: this is the only owner of the retained Objective-C instance.
            unsafe { ia_embedding_close(self.0.as_ptr()) }
        }
    }
    pub(super) struct Model {
        handle: Mutex<Handle>,
        kind: u32,
        dimension: u32,
    }
    impl Model {
        pub(super) fn open(kind: u32) -> Result<(Self, u32, usize)> {
            let mut revision = 0;
            let mut dimension = 0;
            // SAFETY: the two writable out-parameters outlive the call.
            let raw = unsafe { ia_embedding_open(kind, &mut revision, &mut dimension) };
            let handle =
                NonNull::new(raw).ok_or(Error::Unsupported("selected model is not installed"))?;
            Ok((
                Self {
                    handle: Mutex::new(Handle(handle)),
                    kind,
                    dimension,
                },
                revision,
                dimension as usize,
            ))
        }
        pub(super) fn encode(&self, text: &str) -> Result<Option<Vec<f32>>> {
            let handle = self
                .handle
                .lock()
                .map_err(|_| Error::Policy("model unavailable"))?;
            let mut out = vec![0.0; self.dimension as usize];
            // SAFETY: text is valid UTF-8 and the output has exactly the recorded dimension.
            let valid = unsafe {
                ia_embedding_encode(
                    handle.0.as_ptr(),
                    self.kind,
                    text.as_ptr(),
                    text.len(),
                    out.as_mut_ptr(),
                    self.dimension,
                )
            };
            Ok(valid.then_some(out))
        }
    }
}

impl LocalModel {
    pub const IDS: [&'static str; 3] = ["apple-word-en", "apple-sentence-en", "apple-sentence-ja"];

    pub fn open(id: &str) -> Result<Self> {
        let kind = Self::IDS
            .iter()
            .position(|name| *name == id)
            .ok_or(Error::Unsupported("unknown local embedding model"))?;
        #[cfg(target_os = "macos")]
        {
            let (native, revision, dimension) = native::Model::open(kind as u32)?;
            let info = ModelInfo {
                id: id.to_owned(),
                revision,
                dimension,
                dtype: "float32-le".into(),
                metric: "cosine".into(),
                normalization: "l2".into(),
                preprocessing: if kind == 0 {
                    "nl-word-en-posix-lower-mean-known-128-v1"
                } else {
                    "nl-sentence-utf8-v1"
                }
                .into(),
                license: "Apple macOS system model (OS-provided asset)".into(),
            };
            Ok(Self { info, native })
        }
        #[cfg(not(target_os = "macos"))]
        {
            let _ = kind;
            Err(Error::Unsupported(
                "selected embedding provider requires macOS",
            ))
        }
    }
    pub fn info(&self) -> &ModelInfo {
        &self.info
    }

    pub fn embed(&self, text: &str) -> Result<Option<Vec<f32>>> {
        if text.len() > 65536 {
            return Err(Error::Limit("embedding input bytes"));
        }
        #[cfg(target_os = "macos")]
        {
            let Some(mut vector) = self.native.encode(text)? else {
                return Ok(None);
            };
            let length = dot(&vector, &vector).sqrt();
            if !length.is_finite() || length <= f32::EPSILON {
                return Ok(None);
            }
            for x in &mut vector {
                *x /= length;
            }
            Ok(Some(vector))
        }
        #[cfg(not(target_os = "macos"))]
        Err(Error::Unsupported("no local embedding provider"))
    }
}

fn dot(a: &[f32], b: &[f32]) -> f32 {
    a.iter().zip(b).map(|(x, y)| x * y).sum()
}

fn validate_model(model: &ModelInfo) -> Result<()> {
    if !(1..=MAX_DIM).contains(&model.dimension)
        || model.dtype != "float32-le"
        || model.metric != "cosine"
        || model.normalization != "l2"
    {
        return Err(Error::Unsupported("vector representation"));
    }
    Ok(())
}

fn validate_vector(values: &[f32], dimension: usize) -> Result<()> {
    if values.len() != dimension {
        return Err(Error::Invalid("vector dimension"));
    }
    let norm = dot(values, values);
    if !norm.is_finite() || (norm - 1.0).abs() > 0.002 {
        return Err(Error::Invalid("vector normalization"));
    }
    Ok(())
}

// Bind vectors to exact extractor provenance, segment settings/locators, order,
// and content. The outer SQLite section and Core metadata have independent digests.
fn source_binding(segments: &[Evidence]) -> Result<[u8; 32]> {
    let mut hash = blake3::Hasher::new_derive_key("Intelligent Archive Phase 3 vector sources v1");
    for segment in segments {
        let record = serde_json::to_vec(&(
            segment.file_id,
            &segment.path,
            &segment.source_digest,
            &segment.segment_id,
            &segment.locator,
            &segment.extractor,
            segment.truncated,
            &segment.text,
        ))
        .map_err(std::io::Error::other)?;
        hash.update(&(record.len() as u64).to_le_bytes());
        hash.update(&record);
    }
    Ok(*hash.finalize().as_bytes())
}

pub struct VectorIndex {
    model: ModelInfo,
    binding: [u8; 32],
    rows: Vec<(usize, Vec<f32>)>,
}

impl VectorIndex {
    pub fn build(model: &LocalModel, segments: &[Evidence]) -> Result<Self> {
        let start = Instant::now();
        let binding = source_binding(segments)?;
        let mut rows = Vec::new();
        let row_bytes = 4 + model.info().dimension * 4;
        for (ordinal, segment) in segments.iter().enumerate() {
            if start.elapsed() > Duration::from_secs(30) {
                return Err(Error::Limit("embedding build time"));
            }
            if let Some(vector) = model.embed(&segment.text)? {
                if rows.len() >= (MAX_BLOB - 8192) / row_bytes {
                    return Err(Error::Limit("stored vectors"));
                }
                rows.push((ordinal, vector));
            }
        }
        Ok(Self {
            model: model.info().clone(),
            binding,
            rows,
        })
    }

    pub fn info(&self) -> &ModelInfo {
        &self.model
    }
    pub fn indexed_rows(&self) -> usize {
        self.rows.len()
    }

    pub(super) fn rows(&self) -> &[(usize, Vec<f32>)] {
        &self.rows
    }

    pub(super) fn from_rows(
        model: ModelInfo,
        segments: &[Evidence],
        mut rows: Vec<(usize, Vec<f32>)>,
    ) -> Result<Self> {
        validate_model(&model)?;
        let descriptor = serde_json::to_vec(&model).map_err(std::io::Error::other)?;
        if descriptor.len() > 4096
            || rows.len() > (MAX_BLOB - 48 - descriptor.len()) / (4 + model.dimension * 4)
        {
            return Err(Error::Limit("embedding bytes"));
        }
        rows.sort_unstable_by_key(|(ordinal, _)| *ordinal);
        if rows.windows(2).any(|r| r[0].0 == r[1].0)
            || rows
                .last()
                .is_some_and(|(ordinal, _)| *ordinal >= segments.len())
        {
            return Err(Error::Invalid("embedding segment ordinal"));
        }
        for (_, values) in &rows {
            validate_vector(values, model.dimension)?;
        }
        Ok(Self {
            model,
            binding: source_binding(segments)?,
            rows,
        })
    }

    pub fn encode(&self) -> Result<Vec<u8>> {
        let header = serde_json::to_vec(&self.model).map_err(std::io::Error::other)?;
        let mut out = Vec::with_capacity(
            48 + header.len() + self.rows.len() * (4 + self.model.dimension * 4),
        );
        out.extend_from_slice(MAGIC);
        out.extend_from_slice(&(header.len() as u32).to_le_bytes());
        out.extend_from_slice(&header);
        out.extend_from_slice(&self.binding);
        out.extend_from_slice(&(self.rows.len() as u32).to_le_bytes());
        for (i, vector) in &self.rows {
            out.extend_from_slice(&(*i as u32).to_le_bytes());
            for value in vector {
                out.extend_from_slice(&value.to_le_bytes());
            }
        }
        if out.len() > MAX_BLOB {
            return Err(Error::Limit("vector blob"));
        }
        Ok(out)
    }

    pub fn decode(mut bytes: &[u8], segments: &[Evidence]) -> Result<Self> {
        if bytes.len() > MAX_BLOB {
            return Err(Error::Limit("vector blob"));
        }
        let invalid = || Error::Invalid("vector encoding");
        if bytes.split_off(..8) != Some(MAGIC.as_slice()) {
            return Err(invalid());
        }
        let number = |input: &mut &[u8]| -> Result<u32> {
            Ok(u32::from_le_bytes(
                input
                    .split_off(..4)
                    .ok_or_else(invalid)?
                    .try_into()
                    .map_err(|_| invalid())?,
            ))
        };
        let n = number(&mut bytes)? as usize;
        if n > 4096 {
            return Err(Error::Limit("model descriptor"));
        }
        let model: ModelInfo = serde_json::from_slice(bytes.split_off(..n).ok_or_else(invalid)?)
            .map_err(|_| invalid())?;
        validate_model(&model)?;
        let binding = source_binding(segments)?;
        if bytes.split_off(..32) != Some(binding.as_slice()) {
            return Err(Error::Invalid("stale vector sources"));
        }
        let count = number(&mut bytes)? as usize;
        let row_bytes = 4 + model.dimension * 4;
        if count > segments.len() || count.checked_mul(row_bytes) != Some(bytes.len()) {
            return Err(invalid());
        }
        let mut rows = Vec::with_capacity(count);
        let mut previous = None;
        for _ in 0..count {
            let ordinal = number(&mut bytes)? as usize;
            if ordinal >= segments.len() || previous.is_some_and(|p| p >= ordinal) {
                return Err(invalid());
            }
            previous = Some(ordinal);
            let mut vector = Vec::with_capacity(model.dimension);
            for _ in 0..model.dimension {
                vector.push(f32::from_bits(number(&mut bytes)?));
            }
            validate_vector(&vector, model.dimension)?;
            rows.push((ordinal, vector));
        }
        Ok(Self {
            model,
            binding,
            rows,
        })
    }

    pub fn rank(&self, model: &LocalModel, query: &str) -> Result<Vec<(usize, f32)>> {
        if model.info() != &self.model {
            return Err(Error::Unsupported("embedding model mismatch"));
        }
        let query = model
            .embed(query)?
            .ok_or(Error::Unsupported("query has no model vocabulary"))?;
        if self.rows.is_empty() {
            return Err(Error::Unsupported("no indexed vectors"));
        }
        let mut ranked: Vec<_> = self
            .rows
            .iter()
            .map(|(ordinal, v)| (*ordinal, dot(&query, v)))
            .collect();
        ranked.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
        Ok(ranked)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stored_vectors_are_bound_to_text_and_grouped_by_model() {
        let mut segments = vec![Evidence {
            file_id: 1,
            path: "vehicles.txt".into(),
            source_digest: blake3::hash(b"car").to_hex().to_string(),
            segment_id: Some("seg-1-0".into()),
            locator: None,
            extractor: None,
            model: None,
            is_derived: true,
            truncated: false,
            text: "car".into(),
        }];
        let index = VectorIndex {
            model: ModelInfo {
                id: "test-fixture".into(),
                revision: 1,
                dimension: 2,
                dtype: "float32-le".into(),
                metric: "cosine".into(),
                normalization: "l2".into(),
                preprocessing: "fixture-v1".into(),
                license: "test".into(),
            },
            rows: vec![(0, vec![0.0, 1.0])],
            binding: source_binding(&segments).unwrap(),
        };
        let mut wire = index.encode().unwrap();
        let decoded = VectorIndex::decode(&wire, &segments).unwrap();
        assert_eq!(decoded.info(), index.info());
        assert_eq!(decoded.rows, index.rows);
        segments[0].text = "changed".into();
        assert!(VectorIndex::decode(&wire, &segments).is_err());
        segments[0].text = "car".into();
        let end = wire.len();
        wire[end - 4..].copy_from_slice(&f32::NAN.to_le_bytes());
        assert!(VectorIndex::decode(&wire, &segments).is_err());
        assert!(VectorIndex::decode(&wire[..4], &segments).is_err());
        assert!(LocalModel::open("unknown-provider").is_err());
    }
}
