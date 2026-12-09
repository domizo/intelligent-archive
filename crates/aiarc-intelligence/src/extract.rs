use super::*;
use std::collections::HashSet;
use std::time::{Duration, Instant};

trait Extractor {
    fn id(&self) -> &'static str;
    fn supports(&self, extension: &str) -> bool;
    fn extract(&self, bytes: Vec<u8>) -> Option<String> {
        String::from_utf8(bytes).ok().filter(|s| !s.contains('\0'))
    }
}

struct TextExtractor(&'static str, &'static [&'static str]);
impl Extractor for TextExtractor {
    fn id(&self) -> &'static str {
        self.0
    }
    fn supports(&self, extension: &str) -> bool {
        self.1.contains(&extension)
    }
}

const EXTRACTORS: &[TextExtractor] = &[
    TextExtractor("markdown", &["md", "markdown", "mdown"]),
    TextExtractor("json-text", &["json", "jsonl", "ndjson"]),
    TextExtractor(
        "source-text",
        &[
            "rs", "c", "cc", "cpp", "h", "hpp", "m", "mm", "swift", "py", "go", "js", "jsx", "ts",
            "tsx", "java", "kt", "rb", "sh", "cs", "lua", "toml", "yaml", "yml", "sql", "css",
            "html", "xml",
        ],
    ),
    TextExtractor("plain-text", &["txt", "text", "log", "csv", "tsv", "rst"]),
];
fn extractor(path: &str) -> Option<&'static dyn Extractor> {
    let name = path.rsplit('/').next().unwrap_or(path);
    let ext = name
        .rsplit_once('.')
        .map(|(_, ext)| ext.to_ascii_lowercase());
    if let Some(ext) = ext {
        return EXTRACTORS
            .iter()
            .find(|e| e.supports(&ext))
            .map(|e| e as &dyn Extractor);
    }
    matches!(
        name.to_ascii_lowercase().as_str(),
        "readme" | "license" | "makefile" | "dockerfile"
    )
    .then_some(&EXTRACTORS[3] as &dyn Extractor)
}

/// Metadata-only classification of the file's name; extraction and decoding are not performed.
pub fn file_category(file: &FileRecord) -> &'static str {
    if file.kind == 1 {
        return "directory";
    }
    extractor(&file.path).map_or("other", Extractor::id)
}

pub(super) fn summary(body: &str) -> String {
    body[..body.floor_char_boundary(body.len().min(384))].to_owned()
}

pub(super) fn extract<R: ReadAt>(
    reader: &ArchiveReader<R>,
    options: &IndexOptions,
) -> Result<BTreeMap<u64, Document>> {
    if options.all != options.paths.is_empty() || options.paths.len() > 1024 {
        return Err(Error::Policy(
            "select internal paths or explicitly select all",
        ));
    }
    let selection: HashSet<&str> = options.paths.iter().map(String::as_str).collect();
    for name in &selection {
        reader.stat(name)?;
    }
    let deadline = Instant::now() + Duration::from_secs(15);
    let mut docs = BTreeMap::new();
    let mut total = 0;
    for file in reader.files().iter().filter(|f| f.kind == 0) {
        if !options.all
            && !selection.contains(file.path.as_str())
            && !file
                .path
                .match_indices('/')
                .any(|(i, _)| selection.contains(&file.path[..i]))
        {
            continue;
        }
        if docs.len() >= MAX_DOCUMENTS {
            return Err(Error::Limit("selected document count"));
        }
        let mut doc = Document {
            file_id: file.id,
            digest: file.content_digest.expect("regular file digest"),
            status: "unsupported".into(),
            body: None,
            summary: None,
        };
        if let Some(extractor) = extractor(&file.path) {
            if file.size > MAX_FILE_BYTES as u64
                || total + file.size > MAX_TEXT_BYTES as u64
                || Instant::now() >= deadline
            {
                doc.status = "limited".into()
            } else {
                // Charge invalid and unsupported text inputs as well. Reading entire inputs verifies original digests.
                total += file.size;
                let mut bytes = Vec::with_capacity(file.size as usize);
                reader.copy_file_to(&file.path, &mut bytes)?;
                doc.body = extractor.extract(bytes);
                if let Some(body) = &doc.body {
                    doc.status = "indexed".into();
                    if options.summaries {
                        doc.summary = Some(summary(body));
                    }
                } else {
                    doc.status = "failed".into()
                }
            }
        }
        docs.insert(file.id, doc);
    }
    Ok(docs)
}

pub(super) fn segments<R: ReadAt>(
    reader: &ArchiveReader<R>,
    docs: &BTreeMap<u64, Document>,
) -> Result<Vec<Evidence>> {
    let mut segments = Vec::new();
    for doc in docs.values() {
        let Some(body) = &doc.body else { continue };
        let f = &reader.files()[doc.file_id as usize - 1];
        let extractor = extractor(&f.path).ok_or(Error::Invalid("unsupported extractor"))?;
        let mut start = 0;
        loop {
            if segments.len() >= MAX_SEGMENTS {
                return Err(Error::Limit("segment count"));
            }
            let mut end = body.floor_char_boundary((start + SEGMENT_BYTES).min(body.len()));
            if end < body.len() {
                let halfway = body.ceil_char_boundary(start + SEGMENT_BYTES / 2);
                if let Some(i) = body[halfway..end].rfind('\n') {
                    end = halfway + i + 1;
                }
            }
            let mut e = file_evidence(f);
            e.is_derived = true;
            e.locator = Some(Locator {
                kind: "byte_range".into(),
                start: start as u64,
                end: end as u64,
            });
            e.segment_id = Some(format!("seg-{}-{start}", f.id));
            e.extractor = Some(ExtractorInfo {
                id: extractor.id().into(),
                version: "1".into(),
            });
            e.text = body[start..end].into();
            segments.push(e);
            if end == body.len() {
                break;
            }
            start = body.floor_char_boundary(end - OVERLAP_BYTES);
        }
    }
    Ok(segments)
}
