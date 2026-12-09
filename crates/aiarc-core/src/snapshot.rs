//! Read the bounded, append-only commit chain through a virtual Basic 0.1 source.
use crate::{ArchiveReader, ChunkRecord, Error, ReadAt, Result};
use aiarc_format::snapshot::{
    FRAME_RECORD_LEN, FrameDirectory, FrameHeader, FrameLayout, MAX_CHAIN_INDEX_BYTES,
    MAX_GENERATIONS, looks_like_commit_at_end, parse_commit_footer, parse_snapshot_header,
    parse_virtual_metadata, partial_frame_header_matches,
};
use aiarc_format::{
    HEADER_LEN, MAX_ARCHIVE, Metadata, Section, encode_directory, encode_footer, encode_header,
    encode_metadata,
};
use serde::Serialize;

pub use aiarc_format::snapshot::is_snapshot_header;

#[derive(Debug, Clone, Serialize)]
pub struct GenerationInfo {
    pub generation: u64,
    pub start: u64,
    pub committed_end: u64,
    pub appended_data_bytes: u64,
    pub logical_files: usize,
    pub logical_bytes: u64,
}

struct Generation {
    info: GenerationInfo,
    layout: FrameLayout,
    directory: FrameDirectory,
}

pub(crate) struct CommittedGeneration {
    pub(crate) info: GenerationInfo,
    pub(crate) footer_offset: u64,
    pub(crate) footer_digest: [u8; 32],
    pub(crate) metadata: Metadata,
    pub(crate) physical_offsets: Vec<u64>,
}

pub struct SnapshotArchive<R: ReadAt> {
    source: R,
    generations: Vec<Generation>,
    latest: CommittedGeneration,
    recovery_bytes: u64,
    index_bytes_total: u64,
}

fn read_record<R: ReadAt>(source: &R, offset: u64) -> Result<[u8; FRAME_RECORD_LEN]> {
    let mut bytes = [0; FRAME_RECORD_LEN];
    source.read_exact_at(offset, &mut bytes)?;
    Ok(bytes)
}

fn read_index<R: ReadAt>(
    source: &R,
    layout: &FrameLayout,
    directory: &FrameDirectory,
) -> Result<(Metadata, Vec<u64>)> {
    let metadata = {
        let mut bytes = vec![0; (layout.map_start - layout.metadata_start) as usize];
        source.read_exact_at(layout.metadata_start, &mut bytes)?;
        parse_virtual_metadata(&bytes, &directory.metadata_digest)?
    };
    let mut mapping = vec![0; (layout.directory_start - layout.map_start) as usize];
    if !mapping.is_empty() {
        source.read_exact_at(layout.map_start, &mut mapping)?;
    }
    if blake3::hash(&mapping).as_bytes() != &directory.map_digest
        || mapping.len() / 8 != metadata.chunks.len()
    {
        return Err(Error::Invalid("snapshot chunk map digest or count"));
    }
    let offsets = mapping
        .as_chunks::<8>()
        .0
        .iter()
        .copied()
        .map(u64::from_le_bytes)
        .collect();
    Ok((metadata, offsets))
}

fn same_chunk(a: &ChunkRecord, b: &ChunkRecord) -> bool {
    a.digest == b.digest
        && a.raw_len == b.raw_len
        && a.stored_len == b.stored_len
        && a.codec_id == b.codec_id
}

fn validate_mapping(
    layout: &FrameLayout,
    chunks: &[ChunkRecord],
    offsets: &[u64],
    parent: Option<&CommittedGeneration>,
) -> Result<()> {
    let mut parent_chunks: Vec<_> = parent
        .map(|parent| {
            parent
                .physical_offsets
                .iter()
                .copied()
                .zip(&parent.metadata.chunks)
                .collect()
        })
        .unwrap_or_default();
    parent_chunks.sort_unstable_by_key(|(offset, _)| *offset);
    let mut next_data = layout.data_start;
    for (chunk, offset) in chunks.iter().zip(offsets.iter().copied()) {
        if offset < layout.data_start {
            let old = parent_chunks
                .binary_search_by_key(&offset, |(offset, _)| *offset)
                .map_err(|_| Error::Invalid("snapshot chunk does not reference parent DATA"))?;
            if !same_chunk(chunk, parent_chunks[old].1) {
                return Err(Error::Invalid("snapshot reused chunk descriptor"));
            }
        } else {
            if offset != next_data {
                return Err(Error::Invalid("snapshot appended DATA coverage"));
            }
            next_data = offset
                .checked_add(u64::from(chunk.stored_len))
                .filter(|end| *end <= layout.metadata_start)
                .ok_or(Error::Invalid("snapshot appended chunk outside DATA"))?;
        }
    }
    if next_data != layout.metadata_start {
        return Err(Error::Invalid("snapshot appended DATA coverage"));
    }
    Ok(())
}

impl<R: ReadAt> SnapshotArchive<R> {
    pub fn open(source: R) -> Result<Self> {
        let length = source.len()?;
        if length > MAX_ARCHIVE {
            return Err(Error::Limit("snapshot archive bytes"));
        }
        let mut archive_header = [0; HEADER_LEN];
        source.read_exact_at(0, &mut archive_header)?;
        parse_snapshot_header(&archive_header)?;
        let mut generations = Vec::new();
        let mut latest: Option<CommittedGeneration> = None;
        let mut pos = HEADER_LEN as u64;
        let mut index_bytes_total = 0;
        while pos < length {
            let (generation, parent_offset, parent_digest) =
                latest.as_ref().map_or((1, 0, [0; 32]), |p| {
                    (p.info.generation + 1, p.footer_offset, p.footer_digest)
                });
            if generation > MAX_GENERATIONS {
                return Err(Error::Limit("snapshot generation count"));
            }
            let available = length - pos;
            if available < FRAME_RECORD_LEN as u64 {
                let mut tail = [0; FRAME_RECORD_LEN];
                let tail = &mut tail[..available as usize];
                source.read_exact_at(pos, tail)?;
                if !partial_frame_header_matches(tail, generation, parent_offset, parent_digest) {
                    return Err(Error::Invalid("unexpected snapshot tail"));
                }
                break;
            }
            let header_bytes = read_record(&source, pos)?;
            let header = FrameHeader::parse(&header_bytes)?;
            if (
                header.generation,
                header.parent_footer_offset,
                header.parent_footer_digest,
            ) != (generation, parent_offset, parent_digest)
            {
                return Err(Error::Invalid("snapshot commit parent or generation"));
            }
            let layout = header.layout(pos)?;
            let index_bytes = layout.directory_start - layout.metadata_start;
            if index_bytes_total + index_bytes > MAX_CHAIN_INDEX_BYTES {
                return Err(Error::Limit("snapshot cumulative index bytes"));
            }
            if layout.end > length {
                // A changed frame length must not bury an end record identifying
                // this very frame. This probe may only reject; it never commits.
                let ending = length - FRAME_RECORD_LEN as u64;
                if ending >= layout.data_start
                    && looks_like_commit_at_end(
                        &read_record(&source, ending)?,
                        pos,
                        length,
                        generation,
                    )
                {
                    return Err(Error::Invalid(
                        "snapshot frame conflicts with footer at EOF",
                    ));
                }
                break;
            }
            let directory_bytes = read_record(&source, layout.directory_start)?;
            let footer = read_record(&source, layout.footer_start)?;
            parse_commit_footer(
                &footer,
                &header_bytes,
                &directory_bytes,
                &layout,
                generation,
            )?;
            let directory = FrameDirectory::parse(&directory_bytes, &layout)?;
            let (metadata, physical_offsets) = read_index(&source, &layout, &directory)?;
            validate_mapping(
                &layout,
                &metadata.chunks,
                &physical_offsets,
                latest.as_ref(),
            )?;
            let info = GenerationInfo {
                generation,
                start: pos,
                committed_end: layout.end,
                appended_data_bytes: header.data_len,
                logical_files: metadata
                    .files
                    .iter()
                    .filter(|entry| entry.kind == 0)
                    .count(),
                logical_bytes: metadata.files.iter().map(|entry| entry.size).sum(),
            };
            generations.push(Generation {
                info: info.clone(),
                layout,
                directory,
            });
            latest = Some(CommittedGeneration {
                info,
                footer_offset: layout.footer_start,
                footer_digest: *blake3::hash(&footer).as_bytes(),
                metadata,
                physical_offsets,
            });
            pos = layout.end;
            index_bytes_total += index_bytes;
        }
        source.check_identity()?;
        Ok(Self {
            source,
            generations,
            latest: latest.ok_or(Error::Invalid("snapshot has no committed generation"))?,
            recovery_bytes: length - pos,
            index_bytes_total,
        })
    }

    pub fn history(&self) -> impl ExactSizeIterator<Item = &GenerationInfo> {
        self.generations.iter().map(|entry| &entry.info)
    }

    pub fn committed_end(&self) -> u64 {
        self.latest.info.committed_end
    }

    pub fn recovery_bytes(&self) -> u64 {
        self.recovery_bytes
    }

    pub fn index_bytes_total(&self) -> u64 {
        self.index_bytes_total
    }

    pub fn check_identity(&self) -> Result<()> {
        self.source.check_identity()
    }

    #[cfg(any(unix, windows))]
    pub(crate) fn latest_for_write(&self) -> &CommittedGeneration {
        &self.latest
    }

    pub fn source_for_generation(&self, generation: Option<u64>) -> Result<SnapshotView<'_, R>> {
        self.check_identity()?;
        let Some(generation) = generation.filter(|id| *id != self.latest.info.generation) else {
            return SnapshotView::new(
                &self.source,
                &self.latest.metadata,
                &self.latest.physical_offsets,
            );
        };
        let info = generation
            .checked_sub(1)
            .and_then(|i| usize::try_from(i).ok())
            .and_then(|i| self.generations.get(i))
            .ok_or(Error::Policy("snapshot generation does not exist"))?;
        let (metadata, mapping) = read_index(&self.source, &info.layout, &info.directory)?;
        SnapshotView::new(&self.source, &metadata, &mapping)
    }

    pub fn view(&self, generation: Option<u64>) -> Result<ArchiveReader<SnapshotView<'_, R>>> {
        ArchiveReader::open(self.source_for_generation(generation)?)
    }

    pub fn verify_full(&self) -> Result<()> {
        for generation in self.history() {
            self.view(Some(generation.generation))?.verify_full()?;
        }
        self.check_identity()
    }
}

struct MappedChunk {
    virtual_start: u64,
    virtual_end: u64,
    physical_start: u64,
}

/// Immutable logical view whose bytes form a complete Basic 0.1 archive.
pub struct SnapshotView<'a, R: ReadAt> {
    source: &'a R,
    header: [u8; HEADER_LEN],
    chunks: Vec<MappedChunk>,
    tail_start: u64,
    tail: Vec<u8>,
}

impl<'a, R: ReadAt> SnapshotView<'a, R> {
    #[cfg(any(unix, windows))]
    pub(crate) fn physical_offsets(&self) -> impl ExactSizeIterator<Item = u64> + '_ {
        self.chunks.iter().map(|chunk| chunk.physical_start)
    }

    fn new(source: &'a R, metadata: &Metadata, mapping: &[u64]) -> Result<Self> {
        let chunks: Vec<_> = metadata
            .chunks
            .iter()
            .zip(mapping.iter().copied())
            .map(|(chunk, physical_start)| MappedChunk {
                virtual_start: chunk.stored_offset,
                virtual_end: chunk.stored_offset + u64::from(chunk.stored_len),
                physical_start,
            })
            .collect();
        let header = encode_header();
        let tail_start = chunks
            .last()
            .map_or(HEADER_LEN as u64, |chunk| chunk.virtual_end);
        let mut tail = encode_metadata(metadata)?;
        let meta_length = tail.len() as u64;
        let directory = encode_directory(&[
            Section {
                type_id: 1,
                flags: 3,
                offset: HEADER_LEN as u64,
                length: tail_start - HEADER_LEN as u64,
                stored_digest: [0; 32],
            },
            Section {
                type_id: 2,
                flags: 1,
                offset: tail_start,
                length: meta_length,
                stored_digest: *blake3::hash(&tail).as_bytes(),
            },
        ])?;
        let footer = encode_footer(tail_start + meta_length, &directory)?;
        tail.extend_from_slice(&directory);
        tail.extend_from_slice(&footer);
        source.check_identity()?;
        Ok(Self {
            source,
            header,
            chunks,
            tail_start,
            tail,
        })
    }
}

impl<R: ReadAt> ReadAt for SnapshotView<'_, R> {
    fn before_chunk(&self, chunk: &crate::ChunkRecord, cache_hit: bool) -> Result<()> {
        self.source.before_chunk(chunk, cache_hit)
    }

    fn len(&self) -> Result<u64> {
        self.check_identity()?;
        Ok(self.tail_start + self.tail.len() as u64)
    }

    fn read_exact_at(&self, mut offset: u64, mut out: &mut [u8]) -> Result<()> {
        if offset
            .checked_add(out.len() as u64)
            .is_none_or(|end| end > self.tail_start + self.tail.len() as u64)
        {
            return Err(Error::Invalid("snapshot projection read outside bounds"));
        }
        self.check_identity()?;
        while !out.is_empty() {
            let copied = if offset < HEADER_LEN as u64 {
                let start = offset as usize;
                let count = out.len().min(HEADER_LEN - start);
                out[..count].copy_from_slice(&self.header[start..start + count]);
                count
            } else if offset >= self.tail_start {
                let start = (offset - self.tail_start) as usize;
                let count = out.len();
                out.copy_from_slice(&self.tail[start..start + count]);
                count
            } else {
                let i = self
                    .chunks
                    .partition_point(|chunk| chunk.virtual_end <= offset);
                let chunk = self
                    .chunks
                    .get(i)
                    .ok_or(Error::Invalid("unmapped snapshot DATA"))?;
                let count = out.len().min((chunk.virtual_end - offset) as usize);
                let physical = chunk.physical_start + (offset - chunk.virtual_start);
                self.source.read_exact_at(physical, &mut out[..count])?;
                count
            };
            offset += copied as u64;
            out = &mut out[copied..];
        }
        self.check_identity()
    }

    fn check_identity(&self) -> Result<()> {
        self.source.check_identity()
    }
}
