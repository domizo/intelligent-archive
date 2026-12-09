use crate::preview::{Preview, validate_payload};
use crate::{Error, INTELLIGENCE_INDEX, MAX_INTELLIGENCE_INDEX, ReadAt, Result, codec};
use aiarc_format::{
    CODEC_ZSTD_DICTIONARY, ChunkRecord, FileRecord, MAX_PREVIEW_INDEX, Metadata, PREVIEW_INDEX,
    PREVIEW_PAYLOAD, PreviewEntry, PreviewKind, PreviewStatus, REQUIRED_ZSTD_DICTIONARY, Section,
    ZSTD_DICTIONARY, parse_preview_index,
};
use lru::LruCache;
use serde::Serialize;
use std::io::{self, Write};
use std::ops::Range;
use std::sync::{Arc, Mutex};

#[derive(Clone, Copy)]
pub struct ReadLimits {
    pub archive_bytes: u64,
    pub metadata_bytes: u64,
    pub range_bytes: usize,
    pub cache_bytes: usize,
}
impl Default for ReadLimits {
    fn default() -> Self {
        Self {
            archive_bytes: aiarc_format::MAX_ARCHIVE,
            metadata_bytes: aiarc_format::MAX_METADATA,
            range_bytes: 16 << 20,
            cache_bytes: 64 << 20,
        }
    }
}

struct Cache {
    values: LruCache<u64, Arc<Vec<u8>>>,
    bytes: usize,
    dictionary: Option<codec::ZstdDictionary>,
}

pub struct ArchiveReader<R: ReadAt> {
    source: R,
    metadata: Metadata,
    sections: Vec<Section>,
    directory_digest: [u8; 32],
    // Only the required (flags=1) form is interpreted; 0x400 was formerly optional.
    dictionary_section: Option<usize>,
    previews: Vec<PreviewEntry>,
    archive_bytes: u64,
    flags: u64,
    limits: ReadLimits,
    // Each file's slice of cumulative (uncompressed) chunk ends. This gives
    // binary search within multi-GiB files without scanning previous chunks.
    ref_starts: Vec<usize>,
    ends: Vec<u64>,
    cache: Mutex<Cache>,
}

#[derive(Debug, Serialize)]
pub struct Inspection {
    pub schema_version: u8,
    pub format_version: &'static str,
    pub profile: &'static str,
    pub has_preview: bool,
    pub has_intelligence_index: bool,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub has_zstd_dictionary: bool,
    pub archive_size: u64,
    pub logical_size: u64,
    pub data_size: u64,
    pub metadata_size: u64,
    pub unique_raw_bytes: u64,
    pub entry_count: usize,
    pub unique_chunks: usize,
    pub raw_chunks: usize,
    pub zstd_chunks: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub zstd_dictionary_chunks: Option<usize>,
    pub optional_flags: u64,
    pub skipped_sections: Vec<u32>,
    pub warnings: Vec<&'static str>,
    pub size_fraction: Option<f64>,
    pub compression_ratio: Option<f64>,
    pub saving: Option<f64>,
}

pub struct Page<'a> {
    pub entries: Vec<&'a FileRecord>,
    pub next_cursor: Option<&'a str>,
}

struct FileRange<'a> {
    file: &'a FileRecord,
    ends: &'a [u64],
    chunks: Range<usize>,
    stop: u64,
}

impl FileRange<'_> {
    fn chunk_start(&self, index: usize) -> u64 {
        if index == 0 { 0 } else { self.ends[index - 1] }
    }
}

// Public listing schema shared by language bindings and the CLI. Chunk references
// are an implementation detail of FileRecord, and do not belong in this response.
impl Serialize for Page<'_> {
    fn serialize<S: serde::Serializer>(
        &self,
        serializer: S,
    ) -> std::result::Result<S::Ok, S::Error> {
        use serde::ser::SerializeStruct;
        #[derive(Serialize)]
        struct Entry<'a> {
            content_digest: Option<String>,
            id: u64,
            kind: &'static str,
            mode: Option<u16>,
            mtime_nsec: Option<u32>,
            mtime_sec: Option<i64>,
            path: &'a str,
            size: u64,
        }
        let entries: Vec<_> = self
            .entries
            .iter()
            .map(|f| Entry {
                content_digest: f
                    .content_digest
                    .map(|digest| blake3::Hash::from(digest).to_hex().to_string()),
                id: f.id,
                kind: if f.kind == 1 { "directory" } else { "file" },
                mode: f.mode,
                mtime_nsec: f.mtime_nsec,
                mtime_sec: f.mtime_sec,
                path: &f.path,
                size: f.size,
            })
            .collect();
        let mut page = serializer.serialize_struct("Page", 3)?;
        page.serialize_field("entries", &entries)?;
        page.serialize_field("next_cursor", &self.next_cursor)?;
        page.serialize_field("schema_version", &1u8)?;
        page.end()
    }
}

impl<R: ReadAt> ArchiveReader<R> {
    pub fn open(source: R) -> Result<Self> {
        Self::open_with_limits(source, ReadLimits::default())
    }
    pub fn open_with_limits(source: R, limits: ReadLimits) -> Result<Self> {
        Self::open_with_memory_limit(source, limits, usize::MAX)
    }
    pub fn open_with_memory_limit(
        source: R,
        limits: ReadLimits,
        metadata_working_bytes: usize,
    ) -> Result<Self> {
        let archive_bytes = source.len()?;
        if archive_bytes < 160 {
            return Err(Error::Invalid("truncated archive"));
        }
        if archive_bytes > limits.archive_bytes.min(aiarc_format::MAX_ARCHIVE) {
            return Err(Error::Limit("archive size"));
        }
        let mut header = [0; 64];
        source.read_exact_at(0, &mut header)?;
        let features = aiarc_format::parse_header_features(&header)?;
        let mut tail = [0; 96];
        source.read_exact_at(archive_bytes - 96, &mut tail)?;
        let footer = aiarc_format::parse_footer(&tail, archive_bytes)?;
        if footer.dir_len > 8 + 1024 * 64 {
            return Err(Error::Limit("section count"));
        }
        let mut directory = vec![0; footer.dir_len as usize];
        source.read_exact_at(footer.dir_offset, &mut directory)?;
        let sections = aiarc_format::parse_directory(&directory, &footer)?;
        let dictionary_section = sections
            .iter()
            .position(|s| s.type_id == ZSTD_DICTIONARY && s.flags == 1);
        let has_dictionary = features.required_flags & REQUIRED_ZSTD_DICTIONARY != 0;
        if has_dictionary != dictionary_section.is_some() {
            return Err(Error::Invalid("Zstandard dictionary flag/section mismatch"));
        }
        let section = |id| {
            sections
                .iter()
                .find(|s| s.type_id == id)
                .ok_or(Error::Invalid("missing section"))
        };
        let meta = section(2)?;
        if meta.length > limits.metadata_bytes.min(aiarc_format::MAX_METADATA) {
            return Err(Error::Limit("metadata size"));
        }
        let mut bytes = vec![0; meta.length as usize];
        source.read_exact_at(meta.offset, &mut bytes)?;
        let metadata = aiarc_format::parse_metadata_with_dictionary(
            &bytes,
            section(1)?,
            meta,
            metadata_working_bytes,
            has_dictionary,
        )?;
        drop(bytes);
        let index = sections.iter().find(|s| s.type_id == PREVIEW_INDEX);
        let payload = sections.iter().find(|s| s.type_id == PREVIEW_PAYLOAD);
        let previews = match (index, payload) {
            (Some(index), data) => {
                if index.length > MAX_PREVIEW_INDEX as u64 {
                    return Err(Error::Limit("preview index length"));
                }
                let mut bytes = vec![0; index.length as usize];
                source.read_exact_at(index.offset, &mut bytes)?;
                if blake3::hash(&bytes).as_bytes() != &index.stored_digest {
                    return Err(Error::Invalid("preview index digest"));
                }
                parse_preview_index(&bytes, &metadata.files, data.map_or(0, |s| s.length))?
            }
            (None, Some(_)) => return Err(Error::Invalid("preview payload without index")),
            (None, None) => Vec::new(),
        };
        let references: usize = metadata.files.iter().map(|f| f.chunk_ids.len()).sum();
        if metadata_working_bytes != usize::MAX {
            // The parser releases its scratch tables. Charge the manifest still
            // resident with the two range-lookup tables before allocating them.
            let resident = metadata.files.capacity() * size_of::<FileRecord>()
                + metadata.chunks.capacity() * size_of::<ChunkRecord>()
                + metadata
                    .files
                    .iter()
                    .map(|f| f.path.capacity() + f.chunk_ids.capacity() * size_of::<u64>())
                    .sum::<usize>();
            let indices = references * size_of::<u64>() + metadata.files.len() * size_of::<usize>();
            if resident + indices > metadata_working_bytes {
                return Err(Error::Limit("range index memory budget"));
            }
        }
        let mut ref_starts = Vec::with_capacity(metadata.files.len());
        let mut ends = Vec::with_capacity(references);
        for file in &metadata.files {
            ref_starts.push(ends.len());
            let mut end = 0u64;
            for &id in &file.chunk_ids {
                end += u64::from(metadata.chunks[id as usize - 1].raw_len);
                ends.push(end);
            }
        }
        source.check_identity()?;
        Ok(Self {
            source,
            metadata,
            sections,
            directory_digest: footer.dir_digest,
            dictionary_section,
            previews,
            flags: features.optional_flags,
            limits,
            archive_bytes,
            ref_starts,
            ends,
            cache: Mutex::new(Cache {
                values: LruCache::unbounded(),
                bytes: 0,
                dictionary: None,
            }),
        })
    }

    pub fn check_identity(&self) -> Result<()> {
        self.source.check_identity()
    }

    #[cfg(any(unix, windows))]
    pub(crate) fn source(&self) -> &R {
        &self.source
    }

    pub fn files(&self) -> &[FileRecord] {
        &self.metadata.files
    }
    pub fn chunks(&self) -> &[ChunkRecord] {
        &self.metadata.chunks
    }

    /// BLAKE3 of the validated canonical METADATA bytes, including chunk references.
    pub fn metadata_digest(&self) -> [u8; 32] {
        self.sections
            .iter()
            .find(|s| s.type_id == 2)
            .expect("validated METADATA section")
            .stored_digest
    }

    /// Footer digest of the section directory verified at open.
    pub fn directory_digest(&self) -> [u8; 32] {
        self.directory_digest
    }

    /// Read a bounded optional section through the existing verified archive handle.
    /// Absent and invalid are distinct so a client can report the reason for fallback.
    pub fn read_optional_section(&self, id: u32, max_bytes: usize) -> Result<Option<Vec<u8>>> {
        self.check_identity()?;
        if matches!(id, 1 | 2) || (id == ZSTD_DICTIONARY && self.has_zstd_dictionary()) {
            return Err(Error::Policy("required section requested as optional"));
        }
        let Some(section) = self.sections.iter().find(|s| s.type_id == id) else {
            return Ok(None);
        };
        let limit = if id == INTELLIGENCE_INDEX {
            max_bytes.min(MAX_INTELLIGENCE_INDEX)
        } else {
            max_bytes
        };
        if section.length > limit as u64 {
            return Err(Error::Limit("optional section bytes"));
        }
        let mut bytes = vec![0; section.length as usize];
        self.source.read_exact_at(section.offset, &mut bytes)?;
        if blake3::hash(&bytes).as_bytes() != &section.stored_digest {
            return Err(Error::Invalid("optional section digest"));
        }
        self.check_identity()?;
        Ok(Some(bytes))
    }

    /// Publish an indexed copy in a new file. The opaque SQLite bytes come from the
    /// Intelligence writer; Basic never opens a database. Preserve all other offsets.
    #[cfg(any(unix, windows))]
    pub fn write_intelligence_archive(&self, output: &std::path::Path, index: &[u8]) -> Result<()> {
        self.check_identity()?;
        if index.is_empty() || index.len() > MAX_INTELLIGENCE_INDEX {
            return Err(Error::Limit("Intelligence section bytes"));
        }
        let mut sections = self.sections.clone();
        if let Some(pos) = sections
            .iter()
            .position(|s| s.type_id == INTELLIGENCE_INDEX)
        {
            if pos + 1 != sections.len() {
                // Later, potentially unknown, extensions may contain absolute offsets.
                return Err(Error::Unsupported(
                    "rewriting a non-terminal Intelligence section",
                ));
            }
            sections.pop();
        }
        let last = sections.last().expect("validated required sections");
        let offset = last.offset + last.length;
        sections.push(Section {
            type_id: INTELLIGENCE_INDEX,
            flags: 0,
            offset,
            length: index.len() as u64,
            stored_digest: *blake3::hash(index).as_bytes(),
        });
        let directory = aiarc_format::encode_directory(&sections)?;
        let footer = aiarc_format::encode_footer(offset + index.len() as u64, &directory)?;
        let target = crate::fsutil::Output::new(output)?;
        crate::writer::stage_archive(
            &target,
            |file| {
                let mut copied = 0;
                let mut buffer = vec![0; 1 << 20];
                while copied < offset {
                    let count = (offset - copied).min(buffer.len() as u64) as usize;
                    self.source.read_exact_at(copied, &mut buffer[..count])?;
                    file.write_all(&buffer[..count])?;
                    copied += count as u64;
                }
                file.write_all(index)?;
                file.write_all(&directory)?;
                file.write_all(&footer)?;
                Ok(copied)
            },
            |staged, _| {
                staged.verify_full()?;
                self.check_identity()
            },
        )
    }
    fn section_range(&self, id: u32) -> Option<std::ops::Range<u64>> {
        self.sections
            .iter()
            .find(|s| s.type_id == id)
            .map(|s| s.offset..s.offset + s.length)
    }

    /// Physical DATA range validated at open, for read-only consumers enforcing I/O policies.
    pub fn data_range(&self) -> std::ops::Range<u64> {
        self.section_range(1).expect("validated DATA section")
    }

    /// True if this archive requires the format 0.1 dictionary extension.
    pub fn has_zstd_dictionary(&self) -> bool {
        self.dictionary_section.is_some()
    }

    /// Physical dictionary range for I/O accounting, without fetching dictionary bytes.
    pub fn zstd_dictionary_range(&self) -> Option<std::ops::Range<u64>> {
        self.dictionary_section.map(|i| {
            let section = &self.sections[i];
            section.offset..section.offset + section.length
        })
    }

    /// Stored index extent for I/O accounting. Does not read the SQLite image.
    pub fn intelligence_range(&self) -> Option<std::ops::Range<u64>> {
        self.section_range(INTELLIGENCE_INDEX)
    }
    pub fn inspect(&self) -> Result<Inspection> {
        self.source.check_identity()?;
        let logical: u64 = self.files().iter().map(|f| f.size).sum();
        let raw = self.chunks().iter().filter(|c| c.codec_id == 0).count();
        let dictionary_chunks = self.has_zstd_dictionary().then(|| {
            self.chunks()
                .iter()
                .filter(|c| c.codec_id == CODEC_ZSTD_DICTIONARY)
                .count()
        });
        let size_fraction = (logical != 0).then(|| self.archive_bytes as f64 / logical as f64);
        let skipped: Vec<_> = self
            .sections
            .iter()
            .filter(|s| {
                s.flags == 0
                    && !matches!(
                        s.type_id,
                        PREVIEW_INDEX | PREVIEW_PAYLOAD | INTELLIGENCE_INDEX
                    )
            })
            .map(|s| s.type_id)
            .collect();
        let mut warnings = Vec::new();
        if !skipped.is_empty() {
            warnings.push("uninterpreted optional sections");
        }
        if self.flags != 0 {
            warnings.push("uninterpreted optional header flags");
        }
        let has_preview = self.sections.iter().any(|s| s.type_id == PREVIEW_INDEX);
        let has_intelligence_index = self
            .sections
            .iter()
            .any(|s| s.type_id == INTELLIGENCE_INDEX);
        Ok(Inspection {
            schema_version: 1,
            format_version: "0.1",
            profile: if has_intelligence_index {
                "Intelligence"
            } else if has_preview {
                "Preview"
            } else {
                "Basic"
            },
            has_preview,
            has_intelligence_index,
            has_zstd_dictionary: self.has_zstd_dictionary(),
            archive_size: self.archive_bytes,
            logical_size: logical,
            data_size: self
                .sections
                .iter()
                .find(|s| s.type_id == 1)
                .map_or(0, |s| s.length),
            metadata_size: self
                .sections
                .iter()
                .find(|s| s.type_id == 2)
                .map_or(0, |s| s.length),
            unique_raw_bytes: self.chunks().iter().map(|c| u64::from(c.raw_len)).sum(),
            entry_count: self.files().len(),
            unique_chunks: self.chunks().len(),
            raw_chunks: raw,
            zstd_chunks: self.chunks().len() - raw - dictionary_chunks.unwrap_or(0),
            zstd_dictionary_chunks: dictionary_chunks,
            optional_flags: self.flags,
            skipped_sections: skipped,
            warnings,
            size_fraction,
            compression_ratio: size_fraction.map(|v| 1.0 / v),
            saving: size_fraction.map(|v| 1.0 - v),
        })
    }

    fn preview_bytes(&self, entry: &PreviewEntry) -> Result<Vec<u8>> {
        let mut bytes = vec![0; entry.length as usize];
        if !bytes.is_empty() {
            let data = self
                .sections
                .iter()
                .find(|s| s.type_id == PREVIEW_PAYLOAD)
                .ok_or(Error::Invalid("missing preview payload"))?;
            self.source
                .read_exact_at(data.offset + u64::from(entry.offset), &mut bytes)?;
        }
        validate_payload(entry, &bytes)?;
        Ok(bytes)
    }

    pub fn preview(&self, file_id: u64) -> Result<Option<Preview>> {
        self.check_identity()?;
        let Ok(i) = self.previews.binary_search_by_key(&file_id, |p| p.file_id) else {
            return Ok(None);
        };
        let e = &self.previews[i];
        let stale = self.files()[file_id as usize - 1].content_digest != Some(e.source_digest);
        let payload = if !stale && e.status == PreviewStatus::Ready {
            self.preview_bytes(e)?
        } else {
            Vec::new()
        };
        self.check_identity()?;
        Ok(Some(Preview::from_entry(e, stale, payload)))
    }

    pub fn representative_preview(&self) -> Result<Option<Preview>> {
        self.check_identity()?;
        let candidate = self
            .previews
            .iter()
            .filter(|e| {
                e.status == PreviewStatus::Ready
                    && self.files()[e.file_id as usize - 1].content_digest == Some(e.source_digest)
            })
            .min_by_key(|e| e.kind != PreviewKind::Thumbnail);
        match candidate {
            Some(e) => self.preview(e.file_id),
            None => Ok(None),
        }
    }

    pub fn stat(&self, path: &str) -> Result<&FileRecord> {
        self.source.check_identity()?;
        aiarc_format::validate_path(path)?;
        let index = self
            .files()
            .binary_search_by(|f| f.path.as_str().cmp(path))
            .map_err(|_| {
                Error::Io(io::Error::new(
                    io::ErrorKind::NotFound,
                    "archive entry not found",
                ))
            })?;
        Ok(&self.files()[index])
    }
    pub fn list(
        &self,
        prefix: Option<&str>,
        after: Option<&str>,
        limit: usize,
    ) -> Result<Page<'_>> {
        self.source.check_identity()?;
        if !(1..=1000).contains(&limit) {
            return Err(Error::Limit("list limit must be 1..1000"));
        }
        let prefix = prefix.map(|p| p.strip_suffix('/').unwrap_or(p));
        if let Some(p) = prefix {
            aiarc_format::validate_path(p)?;
        }
        if let Some(p) = after {
            aiarc_format::validate_path(p)?;
        }
        let start = self.files().partition_point(|f| {
            after.is_some_and(|a| f.path.as_str() <= a)
                || prefix.is_some_and(|p| f.path.as_str() < p)
        });
        let mut rows = self.files()[start..]
            .iter()
            .take_while(|f| prefix.is_none_or(|p| f.path.starts_with(p)))
            .filter(|f| {
                prefix.is_none_or(|p| {
                    f.path == p || f.path.strip_prefix(p).is_some_and(|s| s.starts_with('/'))
                })
            });
        let entries: Vec<_> = rows.by_ref().take(limit).collect();
        let next_cursor = rows
            .next()
            .and_then(|_| entries.last().map(|f| f.path.as_str()));
        Ok(Page {
            entries,
            next_cursor,
        })
    }

    fn load_dictionary(&self) -> Result<codec::ZstdDictionary> {
        let index = self
            .dictionary_section
            .ok_or(Error::Invalid("missing dictionary section"))?;
        let section = &self.sections[index];
        // parse_directory enforces the 4 KiB maximum for this required section.
        let mut bytes = vec![0; section.length as usize];
        self.source.read_exact_at(section.offset, &mut bytes)?;
        if blake3::hash(&bytes).as_bytes() != &section.stored_digest {
            return Err(Error::Invalid("Zstandard dictionary digest mismatch"));
        }
        codec::ZstdDictionary::new(&bytes)
    }

    fn chunk(&self, id: u64) -> Result<Arc<Vec<u8>>> {
        let mut cache = self
            .cache
            .lock()
            .map_err(|_| Error::Policy("chunk cache unavailable"))?;
        let chunk = &self.chunks()[id as usize - 1];
        if let Some(v) = cache.values.get(&id) {
            self.source.before_chunk(chunk, true)?;
            return Ok(Arc::clone(v));
        }
        self.source.before_chunk(chunk, false)?;
        let mut stored = vec![0; chunk.stored_len as usize];
        self.source
            .read_exact_at(chunk.stored_offset, &mut stored)?;
        let bytes = Arc::new(if chunk.codec_id == CODEC_ZSTD_DICTIONARY {
            // The chunk lock also serializes the first dictionary fetch. Preserve the
            // prepared dictionary independently of the caller's decoded-chunk LRU size.
            let dictionary = match cache.dictionary {
                Some(ref dictionary) => dictionary,
                None => cache.dictionary.insert(self.load_dictionary()?),
            };
            codec::decode_chunk_with_dictionary(&stored, chunk, dictionary)?
        } else {
            codec::decode_chunk(&stored, chunk)?
        });
        let capacity = self.limits.cache_bytes.min(64 << 20);
        if bytes.len() <= capacity {
            while cache.bytes + bytes.len() > capacity || cache.values.len() >= 8192 {
                if let Some((_, value)) = cache.values.pop_lru() {
                    cache.bytes -= value.len();
                }
            }
            cache.bytes += bytes.len();
            cache.values.put(id, Arc::clone(&bytes));
        }
        Ok(bytes)
    }

    fn visit_chunks(
        &self,
        ids: &[u64],
        mut visit: impl FnMut(usize, &[u8]) -> Result<()>,
    ) -> Result<()> {
        let mut index = 0;
        for window in ids.chunks(16) {
            if window.len() > 1 && self.source.supports_prefetch() {
                let cache = self
                    .cache
                    .lock()
                    .map_err(|_| Error::Policy("chunk cache unavailable"))?;
                let ranges: Vec<_> = window
                    .iter()
                    .filter(|id| !cache.values.contains(*id))
                    .map(|id| {
                        let c = &self.chunks()[*id as usize - 1];
                        (c.stored_offset, c.stored_len as usize)
                    })
                    .collect();
                drop(cache);
                self.source.prefetch_ranges(&ranges)?;
            }
            for &id in window {
                visit(index, &self.chunk(id)?)?;
                index += 1;
            }
        }
        Ok(())
    }

    fn file_range(&self, path: &str, offset: u64, length: u64) -> Result<FileRange<'_>> {
        let f = self.stat(path)?;
        if f.kind != 0 {
            return Err(Error::Policy("cannot read a directory"));
        }
        let stop = offset
            .checked_add(length)
            .filter(|&n| n <= f.size)
            .ok_or(Error::Policy("range outside file"))?;
        if length > self.limits.range_bytes.min(16 << 20) as u64 {
            return Err(Error::Limit("range size"));
        }
        let base = self.ref_starts[f.id as usize - 1];
        let ends = &self.ends[base..base + f.chunk_ids.len()];
        let chunks = if length == 0 {
            0..0
        } else {
            ends.partition_point(|&n| n <= offset)..ends.partition_point(|&n| n < stop) + 1
        };
        Ok(FileRange {
            file: f,
            ends,
            chunks,
            stop,
        })
    }

    /// Conservative maximum RAW decode work, before I/O, counting repeated
    /// references even if the cache could satisfy them.
    pub fn range_decode_bound(&self, path: &str, offset: u64, length: u64) -> Result<u64> {
        let range = self.file_range(path, offset, length)?;
        Ok(range.chunk_start(range.chunks.end) - range.chunk_start(range.chunks.start))
    }

    pub fn read_range(&self, path: &str, offset: u64, length: u64) -> Result<Vec<u8>> {
        let range = self.file_range(path, offset, length)?;
        let mut result = Vec::with_capacity(length as usize);
        self.visit_chunks(
            &range.file.chunk_ids[range.chunks.clone()],
            |index, bytes| {
                let i = range.chunks.start + index;
                let start = range.chunk_start(i);
                result.extend_from_slice(
                    &bytes[offset.saturating_sub(start) as usize
                        ..(range.stop.min(range.ends[i]) - start) as usize],
                );
                Ok(())
            },
        )?;
        self.source.check_identity()?;
        Ok(result)
    }

    pub fn copy_file_to(&self, path: &str, sink: &mut impl Write) -> Result<()> {
        self.copy_file_to_progress(path, sink, |_| Ok(()))
    }
    pub(crate) fn copy_file_to_progress(
        &self,
        path: &str,
        sink: &mut impl Write,
        mut advance: impl FnMut(u64) -> Result<()>,
    ) -> Result<()> {
        let f = self.stat(path)?;
        if f.kind != 0 {
            return Err(Error::Policy("cannot stream a directory"));
        }
        let mut hash = blake3::Hasher::new();
        self.visit_chunks(&f.chunk_ids, |_, bytes| {
            hash.update(bytes);
            sink.write_all(bytes)?;
            advance(bytes.len() as u64)
        })?;
        if f.content_digest.as_ref() != Some(hash.finalize().as_bytes()) {
            return Err(Error::Invalid("file digest mismatch"));
        }
        self.source.check_identity()
    }

    /// Open already validates structure. Full verification visits every referenced
    /// chunk (the format forbids orphans), hashes each file in order and checks
    /// the exact stored bytes of otherwise-uninterpreted optional sections.
    pub fn verify_full(&self) -> Result<()> {
        self.source.check_identity()?;
        for f in self.files().iter().filter(|f| f.kind == 0) {
            self.copy_file_to(&f.path, &mut io::sink())?;
        }
        for entry in self
            .previews
            .iter()
            .filter(|p| p.status == PreviewStatus::Ready)
        {
            self.preview_bytes(entry)?;
        }
        let mut buffer = vec![0; 64 << 10];
        for s in self
            .sections
            .iter()
            // Required dictionary bytes were hashed and parsed by chunk() above.
            // The manifest requires at least one referenced dictionary-coded chunk.
            .filter(|s| s.flags == 0)
        {
            let mut hash = blake3::Hasher::new();
            let mut pos = 0;
            while pos < s.length {
                let n = (s.length - pos).min(buffer.len() as u64) as usize;
                self.source
                    .read_exact_at(s.offset + pos, &mut buffer[..n])?;
                hash.update(&buffer[..n]);
                pos += n as u64;
            }
            if hash.finalize().as_bytes() != &s.stored_digest {
                return Err(Error::Invalid("optional section digest"));
            }
        }
        self.source.check_identity()
    }
}
