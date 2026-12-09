use super::*;
use std::collections::{BTreeMap, HashSet};

#[derive(Debug, Default, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum SearchMode {
    #[default]
    Auto,
    Metadata,
    Literal,
    Fulltext,
    Semantic,
    Hybrid,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Filters {
    pub prefix: Option<String>,
    pub extension: Option<String>,
    pub min_size: Option<u64>,
    pub max_size: Option<u64>,
}
impl Filters {
    fn validate(&self) -> Result<()> {
        if let Some(prefix) = &self.prefix {
            aiarc_format::validate_path(prefix.trim_end_matches('/'))?;
        }
        if self
            .min_size
            .zip(self.max_size)
            .is_some_and(|(min, max)| min > max)
            || self.extension.as_ref().is_some_and(|ext| {
                ext.is_empty() || ext.len() > 64 || ext.contains(['/', '\\', '\0'])
            })
        {
            return Err(Error::Policy("invalid search filter"));
        }
        Ok(())
    }
    pub(super) fn matches(&self, file: &FileRecord) -> bool {
        file.kind == 0
            && self.min_size.is_none_or(|n| file.size >= n)
            && self.max_size.is_none_or(|n| file.size <= n)
            && self.prefix.as_ref().is_none_or(|s| {
                let p = s.trim_end_matches('/');
                file.path == p
                    || file
                        .path
                        .strip_prefix(p)
                        .is_some_and(|tail| tail.starts_with('/'))
            })
            && self.extension.as_ref().is_none_or(|ext| {
                file.path
                    .rsplit('/')
                    .next()
                    .and_then(|name| name.rsplit_once('.'))
                    .is_some_and(|(_, found)| {
                        found.eq_ignore_ascii_case(ext.trim_start_matches('.'))
                    })
            })
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct SearchRequest {
    pub query: String,
    pub mode: SearchMode,
    pub filters: Filters,
    pub top_k: usize,
    pub allow_fallback: bool,
}
impl SearchRequest {
    /// Validate request parameters without loading a search index or model.
    pub fn validate(&self) -> Result<()> {
        self.filters.validate()?;
        if !(1..=50).contains(&self.top_k) || self.query.len() > 256 {
            return Err(Error::Limit("query bytes or top_k"));
        }
        if self.query.contains('\0')
            || (self.query.trim().is_empty()
                && !matches!(self.mode, SearchMode::Auto | SearchMode::Metadata))
        {
            return Err(Error::Policy("invalid search query"));
        }
        Ok(())
    }

    /// Open the requested local model only when this search can use it.
    pub fn open_model(&self, id: Option<&str>) -> Result<Option<LocalModel>> {
        let needs_vectors = !self.uses_only_metadata()
            && matches!(
                self.mode,
                SearchMode::Semantic | SearchMode::Hybrid | SearchMode::Auto
            );
        let Some(id) = id.filter(|_| needs_vectors) else {
            return Ok(None);
        };
        match LocalModel::open(id) {
            Ok(model) => Ok(Some(model)),
            Err(Error::Unsupported(_))
                if LocalModel::IDS.contains(&id)
                    && (self.allow_fallback || self.mode == SearchMode::Auto) =>
            {
                Ok(None)
            }
            Err(error) => Err(error),
        }
    }

    /// A caller can answer these requests before loading any optional section.
    pub fn uses_only_metadata(&self) -> bool {
        self.mode == SearchMode::Metadata
            || (self.mode == SearchMode::Auto
                && (self.query.trim().is_empty()
                    || self.query.contains('/')
                    || self.query.starts_with('.')
                    || self.query.rsplit_once('.').is_some_and(|(stem, ext)| {
                        !stem.is_empty()
                            && !self.query.chars().any(char::is_whitespace)
                            && (1..=8).contains(&ext.len())
                            && ext.bytes().all(|b| b.is_ascii_alphanumeric())
                    })))
    }
}

impl Default for SearchRequest {
    fn default() -> Self {
        Self {
            query: String::new(),
            mode: SearchMode::Auto,
            filters: Filters::default(),
            top_k: 10,
            allow_fallback: false,
        }
    }
}

#[derive(Debug, Serialize)]
pub struct SearchIntegrity {
    pub status: &'static str,
    pub file_verified: bool,
}

#[derive(Debug, Serialize)]
pub struct SearchResponse {
    pub mode: SearchMode,
    pub mode_requested: SearchMode,
    pub mode_used: SearchMode,
    pub integrity: SearchIntegrity,
    /// Coverage of this request's filters; index-wide coverage is retained separately.
    pub scope_coverage: Option<crate::direct_search::ScopeCoverage>,
    pub next_cursor: Option<String>,
    #[serde(skip)]
    pub(super) metadata_searched: usize,
    pub route: Vec<String>,
    pub index_status: String,
    pub vector_status: String,
    pub coverage: Coverage,
    pub results: Vec<Evidence>,
    pub scope: Filters,
    pub missing: Vec<String>,
    pub warnings: Vec<&'static str>,
    pub truncated: bool,
    pub top_k: usize,
    pub evidence_bytes: usize,
    pub estimated_tokens: usize,
    pub token_estimate_method: &'static str,
}

pub(super) const MAX_METADATA_SCAN: usize = 50_000;
const MAX_REPLY: usize = 60 << 10;
const EXCERPT: usize = 512;

fn uses_trigrams(query: &str) -> bool {
    query.chars().any(|c|matches!(c as u32,0x3040..=0x30ff|0x31f0..=0x31ff|0x3400..=0x9fff|0xf900..=0xfaff|0xff66..=0xff9f|0x20000..=0x323af))
}

/// Text evidence remains an exact byte range even when shortening a long hit for transport.
fn excerpt(mut e: Evidence, query: &str) -> Evidence {
    // A case-folded/diacritic-insensitive FTS match or semantic hit may have no exact
    // byte anchor. Preserve the entire bounded segment rather than guessing its location.
    if e.text.len() > EXCERPT
        && let Some(pos) = e.text.find(query)
    {
        let start = e
            .text
            .floor_char_boundary(pos.saturating_sub(64).min(e.text.len() - EXCERPT));
        let end = e
            .text
            .floor_char_boundary((start + EXCERPT).min(e.text.len()));
        if let Some(l) = e.locator.as_mut() {
            let base = l.start;
            l.start = base + start as u64;
            l.end = base + end as u64;
        }
        e.text = e.text[start..end].to_owned();
        e.truncated = true;
    }
    e
}

/// Different FTS rows can cover the same occurrence. Exact query positions
/// allow distinct hits in intersecting excerpts to survive. For normalized
/// matches the original occurrence is ambiguous: retain the highest-ranked
/// intersecting excerpt and report this grouping to the caller.
fn duplicates_hit(previous: &[Evidence], result: &Evidence, query: &str) -> (bool, bool) {
    let Some(location) = &result.locator else {
        return (false, false);
    };
    let same_file = || {
        previous
            .iter()
            .filter(|entry| entry.file_id == result.file_id)
            .filter_map(|entry| entry.locator.as_ref())
    };
    let contains = |start: u64, end: u64| same_file().any(|l| l.start <= start && end <= l.end);
    if contains(location.start, location.end) {
        return (true, false);
    }
    if !same_file().any(|l| l.start < location.end && location.start < l.end) {
        return (false, false);
    }
    let mut matches = result.text.match_indices(query).peekable();
    if matches.peek().is_none() {
        return (true, true);
    }
    let duplicate = matches.all(|(offset, found)| {
        let start = location.start + offset as u64;
        contains(start, start + found.len() as u64)
    });
    (duplicate, false)
}

fn fuse(lexical: &[usize], semantic: &[(usize, f32)]) -> Vec<usize> {
    let mut scores = BTreeMap::<usize, f64>::new();
    for (i, &id) in lexical.iter().enumerate() {
        *scores.entry(id).or_default() += 1.0 / (61 + i) as f64;
    }
    for (i, &(id, _)) in semantic.iter().enumerate() {
        *scores.entry(id).or_default() += 1.0 / (61 + i) as f64;
    }
    let mut sorted: Vec<_> = scores.into_iter().collect();
    sorted.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    sorted.into_iter().map(|(id, _)| id).collect()
}

impl SearchResponse {
    pub(super) fn empty(index: &SearchIndex, req: &SearchRequest) -> Self {
        Self {
            mode: req.mode,
            mode_requested: req.mode,
            mode_used: req.mode,
            integrity: SearchIntegrity {
                status: "metadata_verified",
                file_verified: false,
            },
            scope_coverage: None,
            next_cursor: None,
            metadata_searched: 0,
            route: vec![],
            index_status: index.status.clone(),
            vector_status: index.vector_status.clone(),
            coverage: index.coverage.clone(),
            results: vec![],
            scope: req.filters.clone(),
            missing: vec![],
            warnings: vec![],
            truncated: false,
            top_k: req.top_k,
            evidence_bytes: 0,
            estimated_tokens: 0,
            token_estimate_method: "heuristic: ceil(serialized evidence UTF-8 bytes / 3), no model tokenizer",
        }
    }

    pub(super) fn push(&mut self, result: Evidence) -> Result<bool> {
        let size = serde_json::to_vec(&result)
            .map_err(|_| Error::Invalid("evidence encoding"))?
            .len();
        if self.results.len() >= self.top_k || self.evidence_bytes + size > MAX_REPLY {
            self.truncated = true;
            return Ok(false);
        }
        self.evidence_bytes += size;
        self.results.push(result);
        Ok(true)
    }
}

impl SearchIndex {
    fn lexical(&self, query: &str, literal: bool, route: &mut Vec<String>) -> Result<Vec<usize>> {
        let grams = uses_trigrams(query);
        if literal || (grams && query.chars().count() < 3) {
            route.push(if literal { "literal" } else { "short_literal" }.into());
            return Ok(self
                .segments
                .iter()
                .enumerate()
                .filter_map(|(i, e)| e.text.contains(query).then_some(i))
                .collect());
        }
        route.push(
            if grams {
                "fts5_trigram"
            } else {
                "fts5_unicode61"
            }
            .into(),
        );
        database::ranked(
            &mut self
                .db
                .as_ref()
                .ok_or(Error::Unsupported("index unavailable"))?
                .borrow_mut(),
            query,
            grams,
        )
    }

    pub fn search<R: ReadAt>(
        &self,
        reader: &ArchiveReader<R>,
        req: &SearchRequest,
    ) -> Result<SearchResponse> {
        self.search_with_model(reader, req, None)
    }

    pub fn search_with_model<R: ReadAt>(
        &self,
        reader: &ArchiveReader<R>,
        req: &SearchRequest,
        model: Option<&LocalModel>,
    ) -> Result<SearchResponse> {
        self.check_reader(reader)?;
        req.validate()?;
        let query = &req.query;
        let mut answer = SearchResponse::empty(self, req);
        let mut mode = match req.mode {
            _ if req.uses_only_metadata() => SearchMode::Metadata,
            SearchMode::Auto if model.is_some() && self.vectors.is_some() => SearchMode::Hybrid,
            SearchMode::Auto => SearchMode::Fulltext,
            other => other,
        };
        let fallback = req.mode == SearchMode::Auto || req.allow_fallback;
        if mode != SearchMode::Metadata && self.db.is_none() {
            if !fallback {
                return Err(Error::Unsupported("content index unavailable"));
            }
            answer.missing.push(format!("index_{}", self.status));
            mode = SearchMode::Metadata;
        }
        let semantic = if matches!(mode, SearchMode::Semantic | SearchMode::Hybrid) {
            let rank = self
                .vectors
                .as_ref()
                .zip(model)
                .ok_or(Error::Unsupported(
                    "matching local embedding model unavailable",
                ))
                .and_then(|(vectors, model)| vectors.rank(model, query));
            match rank {
                Ok(items) if !items.is_empty() => Some(items),
                Ok(_) | Err(Error::Unsupported(_)) if fallback => {
                    answer.missing.push("semantic_unavailable".into());
                    mode = SearchMode::Fulltext;
                    None
                }
                Ok(_) => return Err(Error::Unsupported("no usable query vector")),
                Err(e) => return Err(e),
            }
        } else {
            None
        };
        if mode == SearchMode::Metadata {
            answer.route.push("metadata".into());
            let needle = query.to_lowercase();
            let files = reader.files();
            for f in files.iter().take(MAX_METADATA_SCAN) {
                if !req.filters.matches(f) {
                    continue;
                }
                answer.metadata_searched += 1;
                if f.path.to_lowercase().contains(&needle) && !answer.push(file_evidence(f))? {
                    break;
                }
            }
            if files.len() > MAX_METADATA_SCAN {
                answer.missing.push("metadata_scan_budget".into());
                answer.truncated = true;
            }
        } else {
            if self.coverage.indexed < self.coverage.total_files {
                answer.missing.push("partial_content_coverage".into())
            }
            let mut lexical = if mode == SearchMode::Semantic {
                vec![]
            } else {
                self.lexical(query, mode == SearchMode::Literal, &mut answer.route)?
            };
            let mut semantic_ids = HashSet::new();
            if let Some(ranked) = semantic {
                semantic_ids.extend(ranked.iter().map(|(id, _)| *id));
                answer.route.push("semantic_exact".into());
                if mode == SearchMode::Hybrid {
                    lexical = fuse(&lexical, &ranked);
                    answer.route.push("rrf".into());
                } else {
                    lexical = ranked.into_iter().map(|(id, _)| id).collect();
                }
            }
            for id in lexical {
                let segment = self
                    .segments
                    .get(id)
                    .ok_or(Error::Invalid("search segment reference"))?;
                if req
                    .filters
                    .matches(&reader.files()[segment.file_id as usize - 1])
                {
                    let mut result = excerpt(segment.clone(), query);
                    if semantic_ids.contains(&id) {
                        result.model = model.map(|m| serde_json::json!(m.info()));
                    }
                    if mode == SearchMode::Fulltext {
                        let (duplicate, ambiguous) =
                            duplicates_hit(&answer.results, &result, query);
                        if ambiguous
                            && !answer
                                .warnings
                                .contains(&"overlapping_normalized_evidence_grouped")
                        {
                            answer
                                .warnings
                                .push("overlapping_normalized_evidence_grouped");
                            answer.truncated = true;
                        }
                        if duplicate {
                            continue;
                        }
                    }
                    if !answer.push(result)? {
                        break;
                    }
                }
            }
        }
        answer.mode_used = if mode == SearchMode::Fulltext
            && answer.route.iter().any(|route| route == "short_literal")
        {
            answer
                .warnings
                .push("short_query_uses_bounded_indexed_literal");
            SearchMode::Literal
        } else {
            mode
        };
        if mode != SearchMode::Metadata {
            answer.integrity.status = "derived_source_digest_checked";
        }
        answer.estimated_tokens = answer.evidence_bytes.div_ceil(3);
        reader.check_identity()?;
        Ok(answer)
    }
}
