//! Exchange validated Phase 3 context without exposing the SQLite format to adapters.
use crate::vector::{ModelInfo, VectorIndex};
use crate::{ExtractorInfo, IndexOptions, Locator, MAX_SEGMENTS, SearchIndex, database, extract};
use aiarc_core::{ArchiveReader, Error, ReadAt, Result};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Context {
    schema_version: u8,
    segments: Vec<Segment>,
    model: Option<ModelInfo>,
    vectors: Vec<Embedding>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Segment {
    file_id: u64,
    path: String,
    source_digest: String,
    segment_id: String,
    locator: Locator,
    extractor: ExtractorInfo,
    text: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Embedding {
    segment_id: String,
    values: Vec<f32>,
}

pub fn export<R: ReadAt>(reader: &ArchiveReader<R>) -> Result<Context> {
    let index = SearchIndex::load(reader)?;
    if !matches!(index.status.as_str(), "ready" | "missing")
        || !matches!(index.vector_status.as_str(), "ready" | "missing")
    {
        return Err(Error::Invalid("unverified Intelligence or embedding index"));
    }
    let segments: Vec<_> = index
        .segments()
        .iter()
        .map(|entry| {
            Ok(Segment {
                file_id: entry.file_id,
                path: entry.path.clone(),
                source_digest: entry.source_digest.clone(),
                segment_id: entry
                    .segment_id
                    .clone()
                    .ok_or(Error::Invalid("missing segment ID"))?,
                locator: entry
                    .locator
                    .clone()
                    .ok_or(Error::Invalid("missing source locator"))?,
                extractor: entry
                    .extractor
                    .clone()
                    .ok_or(Error::Invalid("missing segment extractor"))?,
                text: entry.text.clone(),
            })
        })
        .collect::<Result<_>>()?;

    let mut vectors = Vec::new();
    let model = index.vectors.as_ref().map(|index| {
        vectors.extend(index.rows().iter().map(|(ordinal, values)| Embedding {
            segment_id: segments[*ordinal].segment_id.clone(),
            values: values.clone(),
        }));
        index.info().clone()
    });
    reader.check_identity()?;
    Ok(Context {
        schema_version: 1,
        segments,
        model,
        vectors,
    })
}

/// Regenerate canonical text from the imported originals, then rebind stored
/// embeddings to the new file IDs and segment ordinals.
pub fn import<R: ReadAt>(reader: &ArchiveReader<R>, context: Context) -> Result<Vec<u8>> {
    if context.schema_version != 1 {
        return Err(Error::Unsupported("context exchange schema version"));
    }
    if context.segments.len() > MAX_SEGMENTS || context.vectors.len() > context.segments.len() {
        return Err(Error::Limit("context row count"));
    }
    let mut path_ids = BTreeMap::new();
    let mut id_paths = BTreeMap::new();
    for entry in &context.segments {
        let path = entry.path.as_str();
        if entry.file_id == 0
            || entry.segment_id != format!("seg-{}-{}", entry.file_id, entry.locator.start)
            || path_ids
                .insert(path, entry.file_id)
                .is_some_and(|id| id != entry.file_id)
            || id_paths
                .insert(entry.file_id, path)
                .is_some_and(|old| old != path)
        {
            return Err(Error::Invalid("source file or segment identity"));
        }
    }

    let docs = if path_ids.is_empty() {
        BTreeMap::new()
    } else {
        extract::extract(
            reader,
            &IndexOptions {
                paths: path_ids.into_keys().map(str::to_owned).collect(),
                ..IndexOptions::default()
            },
        )?
    };
    let segments = extract::segments(reader, &docs)?;
    if context.segments.len() != segments.len() {
        return Err(Error::Invalid(
            "imported context does not cover its selected originals",
        ));
    }

    let mut expected = BTreeMap::new();
    for (ordinal, entry) in segments.iter().enumerate() {
        let locator = entry
            .locator
            .as_ref()
            .ok_or(Error::Invalid("missing source locator"))?;
        expected.insert((entry.path.as_str(), locator.start), (ordinal, entry));
    }
    let mut ordinals = BTreeMap::new();
    for imported in &context.segments {
        let (ordinal, original) = expected
            .remove(&(imported.path.as_str(), imported.locator.start))
            .ok_or(Error::Invalid("unknown or duplicate source locator"))?;
        if Some(&imported.locator) != original.locator.as_ref()
            || Some(&imported.extractor) != original.extractor.as_ref()
            || imported.source_digest != original.source_digest
            || imported.text != original.text
        {
            return Err(Error::Invalid("context differs from its original bytes"));
        }
        ordinals.insert(imported.segment_id.as_str(), ordinal);
    }

    let rows = context
        .vectors
        .into_iter()
        .map(|entry| {
            let ordinal = ordinals
                .remove(entry.segment_id.as_str())
                .ok_or(Error::Invalid("unknown or duplicate embedding segment ID"))?;
            Ok((ordinal, entry.values))
        })
        .collect::<Result<Vec<_>>>()?;
    let vectors = match context.model {
        Some(model) => Some(VectorIndex::from_rows(model, &segments, rows)?),
        None if rows.is_empty() => None,
        None => return Err(Error::Invalid("embedding rows require a model descriptor")),
    };
    let bytes = database::encode(reader.metadata_digest(), &docs, &segments, vectors.as_ref())?;
    reader.check_identity()?;
    Ok(bytes)
}
