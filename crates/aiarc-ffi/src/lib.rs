//! C ABI for the native client. The pointer, lifetime and ownership contract
//! for every exported function is in include/aiarc.h. No foreign callbacks.
#![allow(
    clippy::missing_safety_doc,
    reason = "The C header defines the common safety contract for all pointer entry points"
)]
use aiarc_core::{
    ArchiveReader, ChunkRecord, Error, ExtractPolicy, FileRecord, Inspection, LocalFile,
    MAX_PACK_SELECTION, PackOptions, ReadAt, ReadLimits, Result,
};
use serde::Serialize;
use std::ops::Range;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use unicode_normalization::UnicodeNormalization;

const CANCELLED: &str = "operation cancelled";
const ARGUMENT: &str = "invalid ABI argument";
const QL_IO: u64 = 4 << 20;
const QL_ROWS: usize = 48;
const QL_TIME: Duration = Duration::from_millis(750);
const QL_MEDIA_RANGE: usize = 1 << 20;
const QL_MEDIA_CACHE: usize = 4 << 20;
const QL_MEDIA_DECODE: usize = 3 << 20;
const QL_MEDIA_CHUNKS: usize = 4096;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct IaText {
    pub ptr: *const u8,
    pub len: usize,
}
#[repr(C)]
pub struct IaResult {
    pub ptr: *mut u8,
    pub len: usize,
    pub code: i32,
}
#[repr(C)]
pub struct IaProgress {
    pub completed: u64,
    pub total: u64,
}

#[derive(Default)]
struct JobState {
    cancelled: AtomicBool,
    completed: AtomicU64,
    total: AtomicU64,
}
impl JobState {
    fn check(&self) -> Result<()> {
        if self.cancelled.load(Ordering::Acquire) {
            Err(Error::Policy(CANCELLED))
        } else {
            Ok(())
        }
    }
    fn report(&self, done: u64, total: u64) -> Result<()> {
        self.check()?;
        self.total.fetch_max(total, Ordering::Relaxed);
        self.completed.fetch_max(done, Ordering::Relaxed);
        Ok(())
    }
}
pub struct IaJob(Arc<JobState>);

// ReadAt guards the real local file handle, including all later optional reads.
// Before accepting a reader we check startup ranges against the validated DATA
// extent. Afterward any overlapping request fails before reaching the file.
struct Trace {
    start: Instant,
    reads: Vec<Range<u64>>,
    bytes: u64,
    forbidden: Option<Range<u64>>,
}

enum QuickPhase {
    Opening(Trace),
    MediaIdle,
    MediaRead {
        start: Instant,
        chunks: usize,
        decoded_bytes: usize,
    },
}

struct QuickBudget {
    state: Arc<JobState>,
    phase: Mutex<QuickPhase>,
}
impl QuickBudget {
    fn new(state: &Arc<JobState>) -> Self {
        Self {
            state: Arc::clone(state),
            phase: Mutex::new(QuickPhase::Opening(Trace {
                start: Instant::now(),
                reads: Vec::new(),
                bytes: 0,
                forbidden: None,
            })),
        }
    }

    fn check(&self, phase: &QuickPhase) -> Result<()> {
        self.state.check()?;
        let start = match phase {
            QuickPhase::Opening(trace) => trace.start,
            QuickPhase::MediaRead { start, .. } => *start,
            QuickPhase::MediaIdle => return Err(Error::Policy("no active Quick Look media read")),
        };
        if start.elapsed() >= QL_TIME {
            return Err(Error::Limit("Quick Look time budget"));
        }
        Ok(())
    }

    fn phase(&self) -> Result<std::sync::MutexGuard<'_, QuickPhase>> {
        self.phase
            .lock()
            .map_err(|_| Error::Policy("I/O meter unavailable"))
    }

    fn start_media_read(&self) -> Result<MediaRead<'_>> {
        self.state.check()?;
        let mut phase = self.phase()?;
        if !matches!(*phase, QuickPhase::MediaIdle) {
            return Err(Error::Policy("another Quick Look media read is active"));
        }
        *phase = QuickPhase::MediaRead {
            start: Instant::now(),
            chunks: 0,
            decoded_bytes: 0,
        };
        Ok(MediaRead(self))
    }
}

struct MediaRead<'a>(&'a QuickBudget);
impl Drop for MediaRead<'_> {
    fn drop(&mut self) {
        if let Ok(mut phase) = self.0.phase() {
            *phase = QuickPhase::MediaIdle;
        }
    }
}

fn overlaps(a: &Range<u64>, b: &Range<u64>) -> bool {
    !a.is_empty() && !b.is_empty() && a.start < b.end && b.start < a.end
}
struct Source {
    file: LocalFile,
    quick: Option<Arc<QuickBudget>>,
}
impl ReadAt for Source {
    fn len(&self) -> Result<u64> {
        self.check_identity()?;
        self.file.len()
    }
    fn check_identity(&self) -> Result<()> {
        if let Some(q) = &self.quick {
            let phase = q.phase()?;
            q.check(&phase)?;
        }
        self.file.check_identity()
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        if let Some(q) = &self.quick {
            let mut phase = q.phase()?;
            q.check(&phase)?;
            if let QuickPhase::Opening(t) = &mut *phase {
                let n = buf.len() as u64;
                let span = offset..offset.checked_add(n).ok_or(Error::Limit("read extent"))?;
                if t.forbidden
                    .as_ref()
                    .is_some_and(|data| overlaps(data, &span))
                {
                    return Err(Error::Policy("Quick Look original DATA access"));
                }
                if t.reads.len() >= 64 || n > QL_IO - t.bytes {
                    return Err(Error::Limit("Quick Look I/O budget"));
                }
                t.reads.push(span);
                t.bytes += n;
            }
        }
        self.file.read_exact_at(offset, buf)?;
        self.check_identity()
    }

    fn before_chunk(&self, chunk: &ChunkRecord, _cache_hit: bool) -> Result<()> {
        if let Some(q) = &self.quick {
            let mut phase = q.phase()?;
            q.check(&phase)?;
            let QuickPhase::MediaRead {
                chunks,
                decoded_bytes,
                ..
            } = &mut *phase
            else {
                return Err(Error::Policy("Quick Look original DATA access"));
            };
            let bytes = chunk.raw_len as usize;
            if *chunks == QL_MEDIA_CHUNKS || bytes > QL_MEDIA_DECODE - *decoded_bytes {
                return Err(Error::Limit("Quick Look media decode budget"));
            }
            *chunks += 1;
            *decoded_bytes += bytes;
        }
        Ok(())
    }
}
pub struct IaArchive(ArchiveReader<Source>);
pub struct IaQuickLookMedia {
    reader: ArchiveReader<Source>,
    budget: Arc<QuickBudget>,
    file_index: usize,
}

unsafe fn input<'a>(arg: IaText, max: usize) -> Result<&'a str> {
    if arg.len > max {
        return Err(Error::Limit("argument bytes"));
    }
    if arg.len == 0 {
        return Ok("");
    }
    if arg.ptr.is_null() {
        return Err(Error::Policy(ARGUMENT));
    }
    // SAFETY: the caller borrows an initialized buffer for this invocation.
    let bytes = unsafe { std::slice::from_raw_parts(arg.ptr, arg.len) };
    if bytes.contains(&0) {
        return Err(Error::Policy(ARGUMENT));
    }
    std::str::from_utf8(bytes).map_err(|_| Error::Policy(ARGUMENT))
}
unsafe fn borrow<'a, T>(p: *const T) -> Result<&'a T> {
    // SAFETY: the header requires a live handle retained for the call.
    unsafe { p.as_ref() }.ok_or(Error::Policy(ARGUMENT))
}
fn encode(value: &impl Serialize) -> Result<Vec<u8>> {
    serde_json::to_vec(value)
        .map_err(std::io::Error::other)
        .map_err(Into::into)
}
fn digest_hex(digest: &[u8; 32]) -> String {
    digest.iter().map(|v| format!("{v:02x}")).collect()
}
fn result(code: i32, bytes: Vec<u8>) -> IaResult {
    let bytes = bytes.into_boxed_slice();
    let len = bytes.len();
    IaResult {
        ptr: Box::into_raw(bytes).cast::<u8>(),
        len,
        code,
    }
}
fn boundary(f: impl FnOnce() -> Result<Vec<u8>>) -> IaResult {
    match catch_unwind(AssertUnwindSafe(f)) {
        Ok(Ok(bytes)) => result(0, bytes),
        Ok(Err(e)) => {
            let code = match &e {
                Error::Policy(CANCELLED) => 8,
                Error::Policy(ARGUMENT) => 2,
                _ => e.exit_code(),
            };
            result(code, e.to_string().into_bytes())
        }
        Err(_) => result(9, b"archive operation failed internally".to_vec()),
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn ia_job_new() -> *mut IaJob {
    catch_unwind(|| Box::into_raw(Box::new(IaJob(Arc::default())))).unwrap_or(ptr::null_mut())
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_job_cancel(job: *const IaJob) {
    // SAFETY: the caller retains the job across concurrent operations.
    if let Some(job) = unsafe { job.as_ref() } {
        job.0.cancelled.store(true, Ordering::Release);
    }
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_job_progress(job: *const IaJob) -> IaProgress {
    // SAFETY: immutable borrow under the same handle lifetime contract.
    unsafe { job.as_ref() }.map_or(
        IaProgress {
            completed: 0,
            total: 0,
        },
        |j| IaProgress {
            completed: j.0.completed.load(Ordering::Relaxed),
            total: j.0.total.load(Ordering::Relaxed),
        },
    )
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_job_free(job: *mut IaJob) {
    if !job.is_null() {
        unsafe {
            drop(Box::from_raw(job));
        }
    } // unique handle from ia_job_new
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_archive_free(archive: *mut IaArchive) {
    if !archive.is_null() {
        unsafe {
            drop(Box::from_raw(archive));
        }
    } // unique handle from ia_open
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_result_free(r: IaResult) {
    if !r.ptr.is_null() {
        // SAFETY: pointer and length must be exactly the pair returned by result().
        unsafe {
            drop(Box::from_raw(ptr::slice_from_raw_parts_mut(r.ptr, r.len)));
        }
    }
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_open(
    path: IaText,
    job: *const IaJob,
    out: *mut *mut IaArchive,
) -> IaResult {
    boundary(|| {
        let dst = unsafe { out.as_mut() }.ok_or(Error::Policy(ARGUMENT))?;
        *dst = ptr::null_mut();
        let job = &unsafe { borrow(job)? }.0;
        job.check()?;
        let file = LocalFile::open(Path::new(unsafe { input(path, 16384)? }))?;
        let r = ArchiveReader::open(Source { file, quick: None })?;
        let information = encode(&OpenInformation {
            overview: r.inspect()?,
            archive_digest: digest_hex(&r.directory_digest()),
        })?;
        job.check()?;
        *dst = Box::into_raw(Box::new(IaArchive(r)));
        Ok(information)
    })
}

#[derive(Serialize)]
struct OpenInformation {
    #[serde(flatten)]
    overview: Inspection,
    archive_digest: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Entry<'a> {
    id: u64,
    path: &'a str,
    size: u64,
    is_directory: bool,
}
impl<'a> From<&'a FileRecord> for Entry<'a> {
    fn from(f: &'a FileRecord) -> Self {
        Self {
            id: f.id,
            path: &f.path,
            size: f.size,
            is_directory: f.kind == 1,
        }
    }
}
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Page<'a> {
    entries: Vec<Entry<'a>>,
    next_cursor: Option<u64>,
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_page(
    archive: *const IaArchive,
    job: *const IaJob,
    query: IaText,
    after: u64,
    limit: usize,
) -> IaResult {
    boundary(|| {
        let reader = &unsafe { borrow(archive)? }.0;
        let state = &unsafe { borrow(job)? }.0;
        let query = fold_search_text(unsafe { input(query, 512)? });
        let files = reader.files();
        if !(1..=200).contains(&limit) || after > files.len() as u64 {
            return Err(Error::Policy(ARGUMENT));
        }
        state.check()?;
        reader.check_identity()?;
        let mut i = after as usize;
        let stop = (i + 4096).min(files.len());
        let mut entries = Vec::new();
        while i < stop && entries.len() < limit {
            let f = &files[i];
            if i.is_multiple_of(64) {
                state.check()?;
            }
            if query.is_empty() || fold_search_text(&f.path).contains(&query) {
                entries.push(f.into());
            }
            i += 1;
        }
        encode(&Page {
            entries,
            next_cursor: (i < files.len()).then_some(i as u64),
        })
    })
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct PreviewData<'a> {
    kind: &'static str,
    mime_type: &'static str,
    status: &'static str,
    path: &'a str,
    data: Vec<u8>,
    width: Option<u32>,
    height: Option<u32>,
    source_digest: String,
    generator_id: &'static str,
    generator_version: &'static str,
    locator: Option<String>,
}
fn preview(reader: &ArchiveReader<Source>, file_id: u64) -> Result<Option<PreviewData<'_>>> {
    let item = if file_id == 0 {
        reader.representative_preview()?
    } else {
        reader.preview(file_id)?
    };
    let Some(p) = item else {
        return Ok(None);
    };
    let index = p
        .file_id
        .checked_sub(1)
        .and_then(|v| usize::try_from(v).ok())
        .ok_or(Error::Invalid("preview ID"))?;
    let file = reader
        .files()
        .get(index)
        .ok_or(Error::Invalid("preview entry"))?;
    Ok(Some(PreviewData {
        kind: p.preview_kind,
        mime_type: p.mime_type,
        status: p.status,
        path: &file.path,
        data: p.payload,
        width: p.width,
        height: p.height,
        source_digest: digest_hex(&p.source_digest),
        generator_id: p.generator_id,
        generator_version: p.generator_version,
        locator: p.locator,
    }))
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_preview(
    archive: *const IaArchive,
    job: *const IaJob,
    file_id: u64,
) -> IaResult {
    boundary(|| {
        let state = &unsafe { borrow(job)? }.0;
        state.check()?;
        let data = preview(&unsafe { borrow(archive)? }.0, file_id)?;
        state.check()?;
        encode(&data)
    })
}
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Snapshot<'a> {
    overview: Inspection,
    archive_digest: String,
    entries: Vec<Entry<'a>>,
    preview: Option<PreviewData<'a>>,
    preview_issue: Option<String>,
    bytes_read: u64,
    data_bytes_read: u64,
    truncated: bool,
}

fn open_quicklook(
    path: &Path,
    quick: &Arc<QuickBudget>,
    range_bytes: usize,
    cache_bytes: usize,
) -> Result<ArchiveReader<Source>> {
    quick.state.check()?;
    let file = LocalFile::open(path)?;
    let limits = ReadLimits {
        metadata_bytes: 1 << 20,
        range_bytes,
        cache_bytes,
        ..ReadLimits::default()
    };
    let reader = ArchiveReader::open_with_memory_limit(
        Source {
            file,
            quick: Some(Arc::clone(quick)),
        },
        limits,
        16 << 20,
    )?;
    let data = reader.data_range();
    let mut phase = quick.phase()?;
    quick.check(&phase)?;
    let QuickPhase::Opening(trace) = &mut *phase else {
        return Err(Error::Policy("Quick Look open state"));
    };
    if trace.reads.iter().any(|span| overlaps(span, &data)) {
        return Err(Error::Policy("Quick Look read original DATA"));
    }
    trace.forbidden = Some(data);
    Ok(reader)
}

fn open_quicklook_selection(
    path: &Path,
    quick: &Arc<QuickBudget>,
    digest: &str,
    range_bytes: usize,
    cache_bytes: usize,
) -> Result<ArchiveReader<Source>> {
    if digest.len() != 64 || !digest.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(Error::Policy(ARGUMENT));
    }
    let reader = open_quicklook(path, quick, range_bytes, cache_bytes)?;
    if !digest_hex(&reader.directory_digest()).eq_ignore_ascii_case(digest) {
        return Err(Error::Policy("archive changed since preparing Quick Look"));
    }
    Ok(reader)
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_quicklook(path: IaText, job: *const IaJob) -> IaResult {
    boundary(|| {
        let state = &unsafe { borrow(job)? }.0;
        let quick = Arc::new(QuickBudget::new(state));
        let r = open_quicklook(Path::new(unsafe { input(path, 16384)? }), &quick, 0, 0)?;
        let overview = r.inspect()?;
        let (preview, preview_issue) = match preview(&r, 0) {
            Ok(p) => (p, None),
            Err(error) => (None, Some(error.to_string())),
        };
        r.check_identity()?;
        let phase = quick.phase()?;
        let QuickPhase::Opening(trace) = &*phase else {
            return Err(Error::Policy("Quick Look open state"));
        };
        let data = r.data_range();
        let data_bytes_read = trace
            .reads
            .iter()
            .map(|span| {
                span.end
                    .min(data.end)
                    .saturating_sub(span.start.max(data.start))
            })
            .sum();
        let bytes_read = trace.bytes;
        drop(phase);
        let answer = encode(&Snapshot {
            overview,
            archive_digest: digest_hex(&r.directory_digest()),
            entries: r.files().iter().take(QL_ROWS).map(Entry::from).collect(),
            preview,
            preview_issue,
            bytes_read,
            data_bytes_read,
            truncated: r.files().len() > QL_ROWS,
        })?;
        r.check_identity()?;
        Ok(answer)
    })
}

fn quicklook_page(
    path: &Path,
    quick: &Arc<QuickBudget>,
    digest: &str,
    after: u64,
    query: Option<&str>,
) -> Result<Vec<u8>> {
    let reader = open_quicklook_selection(path, quick, digest, 0, 0)?;
    let files = reader.files();
    let start = usize::try_from(after)
        .ok()
        .filter(|&index| index <= files.len())
        .ok_or(Error::Policy(ARGUMENT))?;
    let page = if let Some(query) = query {
        quicklook_search_page(files, start, query, quick)?
    } else {
        let end = start.saturating_add(QL_ROWS).min(files.len());
        Page {
            entries: files[start..end].iter().map(Entry::from).collect(),
            next_cursor: (end < files.len()).then_some(end as u64),
        }
    };
    let answer = encode(&page)?;
    reader.check_identity()?;
    Ok(answer)
}

fn fold_search_text(text: &str) -> String {
    if text.is_ascii() {
        text.to_ascii_lowercase()
    } else {
        text.to_lowercase().nfc().collect()
    }
}

fn quicklook_search_page<'a>(
    files: &'a [FileRecord],
    start: usize,
    query: &str,
    quick: &QuickBudget,
) -> Result<Page<'a>> {
    let query = fold_search_text(query);
    let mut page = Page {
        entries: Vec::with_capacity(QL_ROWS),
        next_cursor: None,
    };
    for (index, file) in files.iter().enumerate().skip(start) {
        if index.is_multiple_of(64) {
            let phase = quick.phase()?;
            quick.check(&phase)?;
        }
        let name = file
            .path
            .rsplit_once('/')
            .map_or(file.path.as_str(), |(_, name)| name);
        if fold_search_text(name).contains(&query) {
            if page.entries.len() == QL_ROWS {
                // The next request starts at this matching record, skipping any gap.
                page.next_cursor = Some(index as u64);
                break;
            }
            page.entries.push(Entry::from(file));
        }
    }
    Ok(page)
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_quicklook_page(
    path: IaText,
    job: *const IaJob,
    archive_digest: IaText,
    after: u64,
) -> IaResult {
    boundary(|| {
        let state = &unsafe { borrow(job)? }.0;
        state.check()?;
        let quick = Arc::new(QuickBudget::new(state));
        let path = Path::new(unsafe { input(path, 16384)? });
        let digest = unsafe { input(archive_digest, 64)? };
        quicklook_page(path, &quick, digest, after, None)
    })
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_quicklook_search(
    path: IaText,
    job: *const IaJob,
    archive_digest: IaText,
    query: IaText,
    after: u64,
) -> IaResult {
    boundary(|| {
        let state = &unsafe { borrow(job)? }.0;
        state.check()?;
        let query = unsafe { input(query, 512)? }.trim();
        if query.is_empty() {
            return Err(Error::Policy(ARGUMENT));
        }
        let quick = Arc::new(QuickBudget::new(state));
        let path = Path::new(unsafe { input(path, 16384)? });
        let digest = unsafe { input(archive_digest, 64)? };
        quicklook_page(path, &quick, digest, after, Some(query))
    })
}

#[derive(Serialize)]
struct MediaInfo {
    size: u64,
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_quicklook_media_open(
    path: IaText,
    job: *const IaJob,
    archive_digest: IaText,
    file_id: u64,
    out: *mut *mut IaQuickLookMedia,
) -> IaResult {
    boundary(|| {
        let dst = unsafe { out.as_mut() }.ok_or(Error::Policy(ARGUMENT))?;
        *dst = ptr::null_mut();
        let state = &unsafe { borrow(job)? }.0;
        state.check()?;
        let digest = unsafe { input(archive_digest, 64)? };
        let file_index = file_id
            .checked_sub(1)
            .and_then(|v| usize::try_from(v).ok())
            .ok_or(Error::Policy(ARGUMENT))?;
        let budget = Arc::new(QuickBudget::new(state));
        let reader = open_quicklook_selection(
            Path::new(unsafe { input(path, 16384)? }),
            &budget,
            digest,
            QL_MEDIA_RANGE,
            QL_MEDIA_CACHE,
        )?;
        let file = reader
            .files()
            .get(file_index)
            .ok_or(Error::Policy(ARGUMENT))?;
        if file.kind != 0 {
            return Err(Error::Policy("cannot preview a directory"));
        }
        let info = encode(&MediaInfo { size: file.size })?;
        reader.check_identity()?;
        *budget.phase()? = QuickPhase::MediaIdle;
        *dst = Box::into_raw(Box::new(IaQuickLookMedia {
            reader,
            budget,
            file_index,
        }));
        Ok(info)
    })
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_quicklook_media_read(
    media: *const IaQuickLookMedia,
    offset: u64,
    length: usize,
) -> IaResult {
    boundary(|| {
        let media = unsafe { borrow(media)? };
        if length > QL_MEDIA_RANGE {
            return Err(Error::Limit("Quick Look media range size"));
        }
        let _read = media.budget.start_media_read()?;
        let path = &media.reader.files()[media.file_index].path;
        media.reader.read_range(path, offset, length as u64)
    })
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_quicklook_media_free(media: *mut IaQuickLookMedia) {
    if !media.is_null() {
        unsafe { drop(Box::from_raw(media)) };
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_pack(
    input_path: IaText,
    output: IaText,
    profile: u32,
    level: i32,
    job: *const IaJob,
) -> IaResult {
    // SAFETY: the local argument and all caller-borrowed buffers live through the call.
    unsafe { ia_pack_selection(&input_path, 1, output, profile, level, job) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_pack_selection(
    inputs: *const IaText,
    input_count: usize,
    output: IaText,
    profile: u32,
    level: i32,
    job: *const IaJob,
) -> IaResult {
    boundary(|| {
        let state = &unsafe { borrow(job)? }.0;
        state.check()?;
        if inputs.is_null() || input_count == 0 || profile > 1 {
            return Err(Error::Policy(ARGUMENT));
        }
        if input_count > MAX_PACK_SELECTION {
            return Err(Error::Limit("pack selection count"));
        }
        // SAFETY: the caller supplies this many initialized, borrowed IaText values.
        let inputs = unsafe { std::slice::from_raw_parts(inputs, input_count) };
        let paths = inputs
            .iter()
            .map(|path| unsafe { input(*path, 16384) }.map(Path::new))
            .collect::<Result<Vec<_>>>()?;
        aiarc_core::pack_selection_with_progress(
            &paths,
            Path::new(unsafe { input(output, 16384)? }),
            &PackOptions {
                compression_level: level,
            },
            profile == 1,
            &|n, t| state.report(n, t),
        )?;
        encode(&())
    })
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn ia_extract(
    archive: *const IaArchive,
    selection: IaText,
    output: IaText,
    job: *const IaJob,
) -> IaResult {
    boundary(|| {
        let state = &unsafe { borrow(job)? }.0;
        state.check()?;
        let paths: Vec<String> = serde_json::from_str(unsafe { input(selection, 1 << 20)? })
            .map_err(|_| Error::Policy(ARGUMENT))?;
        if paths.is_empty() || paths.len() > 4096 {
            return Err(Error::Policy(ARGUMENT));
        }
        let warnings = unsafe { borrow(archive)? }.0.extract_with_progress(
            &paths,
            Path::new(unsafe { input(output, 16384)? }),
            &ExtractPolicy::default(),
            &|n, t| state.report(n, t),
        )?;
        encode(&warnings)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;
    use std::fs;
    use tempfile::tempdir;

    fn arg(s: &str) -> IaText {
        IaText {
            ptr: s.as_ptr(),
            len: s.len(),
        }
    }
    fn bytes(r: IaResult, expected: i32) -> Vec<u8> {
        // SAFETY: the test reads and releases only the exact Rust-owned result.
        let bytes = unsafe { std::slice::from_raw_parts(r.ptr, r.len) }.to_vec();
        let code = r.code;
        unsafe {
            ia_result_free(r);
        }
        assert_eq!(code, expected, "{}", String::from_utf8_lossy(&bytes));
        bytes
    }
    fn json(r: IaResult) -> Value {
        serde_json::from_slice(&bytes(r, 0)).unwrap()
    }

    #[test]
    fn ffi_args_panic_and_cancel_are_contained() {
        assert_eq!(
            bytes(boundary(|| panic!("internal test panic")), 9),
            b"archive operation failed internally"
        );
        unsafe {
            let job = ia_job_new();
            let mut archive = ptr::null_mut();
            bytes(
                ia_open(
                    IaText {
                        ptr: ptr::null(),
                        len: 1,
                    },
                    job,
                    &mut archive,
                ),
                2,
            );
            assert!(archive.is_null());
            bytes(
                ia_open(
                    IaText {
                        ptr: ptr::null(),
                        len: usize::MAX,
                    },
                    job,
                    &mut archive,
                ),
                6,
            );
            let item = arg("");
            bytes(ia_pack_selection(ptr::null(), 0, arg(""), 0, 3, job), 2);
            bytes(
                ia_pack_selection(&item, MAX_PACK_SELECTION + 1, arg(""), 0, 3, job),
                6,
            );
            ia_job_cancel(job);
            bytes(ia_open(arg(""), job, &mut archive), 8);
            bytes(ia_quicklook(arg(""), job), 8);
            bytes(ia_pack_selection(&item, 1, arg(""), 0, 3, job), 8);
            ia_job_free(job);
        }
    }

    #[test]
    fn ffi_packs_multiple_selected_paths() {
        let tmp = tempdir().unwrap();
        let root = tmp.path().canonicalize().unwrap();
        let one = root.join("one.txt");
        let two = root.join("two.txt");
        fs::write(&one, b"one").unwrap();
        fs::write(&two, b"two").unwrap();
        let paths = [arg(one.to_str().unwrap()), arg(two.to_str().unwrap())];
        let target = root.join("selection.aiarc");
        let job = ia_job_new();
        unsafe {
            json(ia_pack_selection(
                paths.as_ptr(),
                paths.len(),
                arg(target.to_str().unwrap()),
                0,
                3,
                job,
            ));
            let progress = ia_job_progress(job);
            assert_eq!((progress.completed, progress.total), (6, 6));
            ia_job_free(job);
        }
        let reader = ArchiveReader::open(LocalFile::open(&target).unwrap()).unwrap();
        reader.verify_full().unwrap();
        assert_eq!(reader.stat("one.txt").unwrap().size, 3);
        assert_eq!(reader.stat("two.txt").unwrap().size, 3);
    }

    #[test]
    fn quicklook_caps_listing_working_memory_io_and_time() {
        let tmp = tempdir().unwrap();
        let work = tmp.path().canonicalize().unwrap();
        let source = work.join("source");
        fs::create_dir(&source).unwrap();
        for i in 0..64 {
            let name = format!("item-{i:03}-{}", "é".repeat(96));
            fs::write(source.join(name), [0; 1024]).unwrap();
        }
        let output = work.join("basic.aiarc");
        aiarc_core::pack_directory(&source, &output, &PackOptions::default()).unwrap();
        let job = ia_job_new();
        let snapshot = unsafe { json(ia_quicklook(arg(output.to_str().unwrap()), job)) };
        assert_eq!(snapshot["overview"]["entry_count"], 64);
        assert_eq!(snapshot["entries"].as_array().unwrap().len(), QL_ROWS);
        assert_eq!(snapshot["truncated"], true);
        assert_eq!(snapshot["dataBytesRead"], 0);
        assert!(snapshot["bytesRead"].as_u64().unwrap() < output.metadata().unwrap().len());

        // Tight working-set and source checks apply even before optional data is considered.
        let limited = ArchiveReader::open_with_memory_limit(
            LocalFile::open(&output).unwrap(),
            ReadLimits::default(),
            64,
        );
        assert!(matches!(limited, Err(Error::Limit(_))));
        let budget = Arc::new(QuickBudget::new(&Arc::default()));
        {
            let mut phase = budget.phase().unwrap();
            let QuickPhase::Opening(trace) = &mut *phase else {
                panic!("expected Quick Look startup meter");
            };
            trace.start -= QL_TIME + Duration::from_secs(1);
            assert!(matches!(budget.check(&phase), Err(Error::Limit(_))));
            let QuickPhase::Opening(trace) = &mut *phase else {
                unreachable!();
            };
            trace.start = Instant::now();
            trace.bytes = QL_IO;
        }
        let source = Source {
            file: LocalFile::open(&output).unwrap(),
            quick: Some(budget),
        };
        assert!(matches!(
            source.read_exact_at(0, &mut [0u8; 1]),
            Err(Error::Limit(_))
        ));
        unsafe { ia_job_free(job) };
    }

    #[test]
    fn quicklook_pages_all_entries_in_order_without_reading_data() {
        let tmp = tempdir().unwrap();
        let work = tmp.path().canonicalize().unwrap();
        let source = work.join("source");
        fs::create_dir(&source).unwrap();
        for id in 1..=101 {
            fs::write(source.join(format!("item-{id:03}.txt")), b"data").unwrap();
        }
        let output = work.join("basic.aiarc");
        aiarc_core::pack_directory(&source, &output, &PackOptions::default()).unwrap();
        let path = arg(output.to_str().unwrap());
        unsafe {
            let job = ia_job_new();
            let snapshot = json(ia_quicklook(path, job));
            let digest = snapshot["archiveDigest"].as_str().unwrap();
            let first = snapshot["entries"].as_array().unwrap();
            assert_eq!(first.len(), QL_ROWS);
            assert_eq!(snapshot["dataBytesRead"], 0);
            assert_eq!(snapshot["truncated"], true);
            let second = json(ia_quicklook_page(
                path,
                job,
                arg(digest),
                first.last().unwrap()["id"].as_u64().unwrap(),
            ));
            let cursor = second["nextCursor"].as_u64().unwrap();
            assert_eq!(cursor, 96);
            let last = json(ia_quicklook_page(path, job, arg(digest), cursor));
            assert!(last["nextCursor"].is_null());
            let entries: Vec<_> = first
                .iter()
                .chain(second["entries"].as_array().unwrap())
                .chain(last["entries"].as_array().unwrap())
                .collect();
            assert_eq!(entries.len(), 101);
            for (entry, id) in entries.into_iter().zip(1..=101) {
                assert_eq!(entry["id"], id);
                assert_eq!(entry["path"], format!("item-{id:03}.txt"));
            }
            let empty = json(ia_quicklook_page(path, job, arg(digest), 101));
            assert!(empty["entries"].as_array().unwrap().is_empty());
            assert!(empty["nextCursor"].is_null());
            bytes(ia_quicklook_page(path, job, arg(digest), 102), 2);
            bytes(ia_quicklook_page(path, job, arg(digest), u64::MAX), 2);
            ia_job_free(job);

            let quick = Arc::new(QuickBudget::new(&Arc::default()));
            quicklook_page(&output, &quick, digest, cursor, None).unwrap();
            let phase = quick.phase().unwrap();
            let QuickPhase::Opening(trace) = &*phase else {
                panic!("expected Quick Look metadata meter");
            };
            let data = trace.forbidden.as_ref().unwrap();
            assert!(!data.is_empty());
            assert!(!trace.reads.iter().any(|span| overlaps(span, data)));
        }
    }

    #[test]
    fn quicklook_pages_reject_invalid_digest_archive_replacement_and_cancel() {
        let tmp = tempdir().unwrap();
        let output = tmp.path().canonicalize().unwrap().join("archive.aiarc");
        fs::write(&output, include_bytes!("../../../fixtures/basic-0.1.aiarc")).unwrap();
        let path = arg(output.to_str().unwrap());
        unsafe {
            let job = ia_job_new();
            let snapshot = json(ia_quicklook(path, job));
            let digest = arg(snapshot["archiveDigest"].as_str().unwrap());
            assert_eq!(
                json(ia_quicklook_page(path, job, digest, 1))["entries"][0]["path"],
                "docs/a.txt"
            );
            bytes(ia_quicklook_page(path, job, arg("invalid"), 1), 2);
            fs::write(&output, include_bytes!("../../../fixtures/preview-1.aiarc")).unwrap();
            bytes(ia_quicklook_page(path, job, digest, 1), 7);
            ia_job_cancel(job);
            bytes(ia_quicklook_page(path, job, digest, 1), 8);
            ia_job_free(job);
        }
    }

    #[test]
    fn quicklook_search_finds_late_basenames_and_returns_contiguous_match_pages() {
        let tmp = tempdir().unwrap();
        let work = tmp.path().canonicalize().unwrap();
        let source = work.join("source");
        fs::create_dir(&source).unwrap();
        for id in 1..=55 {
            fs::write(source.join(format!("item-{id:03}.txt")), b"filler").unwrap();
        }
        for id in 1..=49 {
            fs::write(source.join(format!("zz-Match-{id:03}.mp4")), b"original").unwrap();
        }
        let directory = source.join("zz-parent-only");
        fs::create_dir(&directory).unwrap();
        fs::write(directory.join("neutral.mp4"), b"original").unwrap();
        fs::write(source.join("zzz-サンフ\u{309a}ル.PNG"), b"original").unwrap();
        let output = work.join("basic.aiarc");
        aiarc_core::pack_directory(&source, &output, &PackOptions::default()).unwrap();
        let path = arg(output.to_str().unwrap());
        unsafe {
            let job = ia_job_new();
            let snapshot = json(ia_quicklook(path, job));
            let digest = snapshot["archiveDigest"].as_str().unwrap();
            assert_eq!(snapshot["entries"].as_array().unwrap().len(), QL_ROWS);
            let find = |query, after| {
                json(ia_quicklook_search(
                    path,
                    job,
                    arg(digest),
                    arg(query),
                    after,
                ))
            };
            let first = find("  MATCH ", 0);
            let cursor = first["nextCursor"].as_u64().unwrap();
            let first = first["entries"].as_array().unwrap();
            assert_eq!(first.len(), QL_ROWS);
            assert!(first[0]["id"].as_u64().unwrap() > QL_ROWS as u64);
            let last = find("match", cursor);
            assert!(last["nextCursor"].is_null());
            let last = last["entries"].as_array().unwrap();
            assert_eq!(last.len(), 1);
            for (entry, id) in first.iter().chain(last).zip(1..=49) {
                assert_eq!(entry["path"], format!("zz-Match-{id:03}.mp4"));
            }
            let results = find("PARENT-only", 0);
            let entries = results["entries"].as_array().unwrap();
            assert_eq!(entries.len(), 1);
            assert_eq!(entries[0]["isDirectory"], true);
            assert_eq!(entries[0]["path"], "zz-parent-only");
            let japanese = find("サンプル.png", 0);
            let entries = japanese["entries"].as_array().unwrap();
            assert_eq!(entries.len(), 1);
            assert_eq!(
                fold_search_text(entries[0]["path"].as_str().unwrap()),
                "zzz-サンプル.png"
            );
            assert!(find("サンフ", 0)["entries"].as_array().unwrap().is_empty());
            let mut archive = ptr::null_mut();
            let info = json(ia_open(path, job, &mut archive));
            assert_eq!(info["archive_digest"], digest);
            let path_matches = json(ia_page(archive, job, arg("PARENT-ONLY/neutral"), 0, 100));
            assert_eq!(
                path_matches["entries"][0]["path"],
                "zz-parent-only/neutral.mp4"
            );
            assert_eq!(
                json(ia_page(archive, job, arg("サンプル.png"), 0, 100))["entries"],
                japanese["entries"]
            );
            ia_archive_free(archive);
            ia_job_free(job);

            let quick = Arc::new(QuickBudget::new(&Arc::default()));
            quicklook_page(&output, &quick, digest, 0, Some("MATCH")).unwrap();
            let phase = quick.phase().unwrap();
            let QuickPhase::Opening(trace) = &*phase else {
                panic!("expected Quick Look metadata meter");
            };
            let data = trace.forbidden.as_ref().unwrap();
            assert!(!data.is_empty());
            assert!(!trace.reads.iter().any(|span| overlaps(span, data)));
        }
    }

    #[test]
    fn quicklook_search_rejects_invalid_input_archive_replacement_and_cancel() {
        let tmp = tempdir().unwrap();
        let output = tmp.path().canonicalize().unwrap().join("archive.aiarc");
        fs::write(&output, include_bytes!("../../../fixtures/basic-0.1.aiarc")).unwrap();
        let path = arg(output.to_str().unwrap());
        unsafe {
            let job = ia_job_new();
            let snapshot = json(ia_quicklook(path, job));
            let digest = arg(snapshot["archiveDigest"].as_str().unwrap());
            let query = arg("a.txt");
            assert_eq!(
                json(ia_quicklook_search(path, job, digest, query, 0))["entries"][0]["path"],
                "docs/a.txt"
            );
            bytes(ia_quicklook_search(path, job, digest, arg(" \n "), 0), 2);
            bytes(
                ia_quicklook_search(path, job, digest, arg(&"a".repeat(513)), 0),
                6,
            );
            bytes(ia_quicklook_search(path, job, digest, query, u64::MAX), 2);
            bytes(ia_quicklook_search(path, job, arg("invalid"), query, 0), 2);
            fs::write(&output, include_bytes!("../../../fixtures/preview-1.aiarc")).unwrap();
            bytes(ia_quicklook_search(path, job, digest, query, 0), 7);
            ia_job_cancel(job);
            bytes(ia_quicklook_search(path, job, digest, query, 0), 8);
            ia_job_free(job);
        }
    }

    #[test]
    fn quicklook_media_uses_the_legacy_basic_entry_and_bounds_reads() {
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../fixtures/basic-0.1.aiarc")
            .canonicalize()
            .unwrap();
        let path = arg(fixture.to_str().unwrap());
        unsafe {
            let job = ia_job_new();
            let snapshot = json(ia_quicklook(path, job));
            assert_eq!(snapshot["overview"]["profile"], "Basic");
            assert_eq!(snapshot["dataBytesRead"], 0);
            let file = &snapshot["entries"][1];
            assert_eq!(file["path"], "docs/a.txt");
            let digest = arg(snapshot["archiveDigest"].as_str().unwrap());
            let id = file["id"].as_u64().unwrap();
            let mut handle = ptr::null_mut();
            bytes(
                ia_quicklook_media_open(path, job, digest, 0, &mut handle),
                2,
            );
            assert!(handle.is_null());
            bytes(
                ia_quicklook_media_open(path, job, digest, 1, &mut handle),
                7,
            );
            assert!(handle.is_null());
            assert_eq!(
                json(ia_quicklook_media_open(path, job, digest, id, &mut handle))["size"],
                6
            );
            assert!(!handle.is_null());
            assert_eq!(bytes(ia_quicklook_media_read(handle, 4, 2), 0), b"o\n");
            assert_eq!(bytes(ia_quicklook_media_read(handle, 0, 4), 0), b"hell");
            assert!(bytes(ia_quicklook_media_read(handle, 6, 0), 0).is_empty());
            bytes(ia_quicklook_media_read(handle, 1, QL_MEDIA_RANGE + 1), 6);
            bytes(ia_quicklook_media_read(handle, 6, 1), 7);
            bytes(ia_quicklook_media_read(handle, u64::MAX, 1), 7);
            ia_job_cancel(job);
            bytes(ia_quicklook_media_read(handle, 0, 1), 8);
            ia_job_free(job);
            ia_quicklook_media_free(handle);
        }
    }

    #[test]
    fn quicklook_media_rejects_another_archive_and_verifies_data() {
        let temporary = tempdir().unwrap();
        let archive = temporary.path().join("sample.aiarc");
        let original = include_bytes!("../../../fixtures/basic-0.1.aiarc");
        fs::write(&archive, original).unwrap();
        let path = arg(archive.to_str().unwrap());
        let reader = ArchiveReader::open(LocalFile::open(&archive).unwrap()).unwrap();
        let data_offset = reader.data_range().start as usize;
        drop(reader);
        unsafe {
            let job = ia_job_new();
            let summary = json(ia_quicklook(path, job));
            let digest = arg(summary["archiveDigest"].as_str().unwrap());
            let id = summary["entries"][1]["id"].as_u64().unwrap();
            fs::write(
                &archive,
                include_bytes!("../../../fixtures/preview-1.aiarc"),
            )
            .unwrap();
            let mut media = ptr::null_mut();
            bytes(
                ia_quicklook_media_open(path, job, digest, id, &mut media),
                7,
            );
            assert!(media.is_null());

            let mut tampered = original.to_vec();
            tampered[data_offset] ^= 1;
            fs::write(&archive, tampered).unwrap();
            json(ia_quicklook_media_open(path, job, digest, id, &mut media));
            bytes(ia_quicklook_media_read(media, 0, 1), 3);
            fs::write(&archive, b"changed on disk").unwrap();
            bytes(ia_quicklook_media_read(media, 0, 1), 7);
            ia_quicklook_media_free(media);
            ia_job_free(job);
        }
    }

    #[test]
    fn native_pack_selection_pages_and_quicklook() {
        let tmp = tempdir().unwrap();
        let root = tmp.path().canonicalize().unwrap();
        let input = root.join("samples");
        let target = root.join("preview.aiarc");
        fs::create_dir(&input).unwrap();
        fs::write(input.join("hello.txt"), "日本語のテキスト").unwrap();
        fs::write(input.join("other.bin"), [3, 1, 4]).unwrap();
        unsafe {
            let job = ia_job_new();
            let arg_path = |p: &Path| arg(p.to_str().unwrap());
            json(ia_pack(arg_path(&input), arg_path(&target), 1, 3, job));
            let stats = ia_job_progress(job);
            assert!(stats.total > 0);
            let mut archive = ptr::null_mut();
            assert_eq!(
                json(ia_open(arg_path(&target), job, &mut archive))["profile"],
                "Preview"
            );
            let first = json(ia_page(archive, job, arg(""), 0, 1));
            let next = first["nextCursor"].as_u64().unwrap();
            assert_eq!(
                json(ia_page(archive, job, arg(""), next, 1))["entries"][0]["path"],
                "other.bin"
            );
            let search = json(ia_page(archive, job, arg("ELLO"), 0, 12));
            assert_eq!(search["entries"].as_array().unwrap().len(), 1);
            let id = search["entries"][0]["id"].as_u64().unwrap();
            let preview = json(ia_preview(archive, job, id));
            assert_eq!(preview["status"], "ready");
            assert_eq!(
                preview["data"].as_array().unwrap().len(),
                "日本語のテキスト".len()
            );
            let snap = json(ia_quicklook(arg_path(&target), job));
            assert_eq!(snap["dataBytesRead"], 0);
            assert!(snap["bytesRead"].as_u64().unwrap() > 0);
            assert_eq!(snap["preview"]["path"], "hello.txt");
            let output = root.join("new");
            json(ia_extract(
                archive,
                arg("[\"hello.txt\"]"),
                arg_path(&output),
                job,
            ));
            assert_eq!(
                fs::read_to_string(output.join("hello.txt")).unwrap(),
                "日本語のテキスト"
            );
            assert!(!output.join("other.bin").exists());
            bytes(
                ia_extract(archive, arg("[\"hello.txt\"]"), arg_path(&output), job),
                7,
            );
            ia_archive_free(archive);
            ia_job_free(job);
        }
    }
}
