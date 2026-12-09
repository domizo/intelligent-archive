//! Opt-in local trial of text retrieval over generated image classification labels.
use std::process::ExitCode;

#[cfg(target_os = "macos")]
mod image_probe_support;
#[cfg(target_os = "macos")]
#[path = "image_probe_support/text_rank.rs"]
mod text_rank;

fn main() -> ExitCode {
    #[cfg(target_os = "macos")]
    let result = macos::run();
    #[cfg(not(target_os = "macos"))]
    let result: aiarc_core::Result<()> = Err(aiarc_core::Error::Unsupported(
        "Apple Vision requires macOS",
    ));
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::from(error.exit_code() as u8)
        }
    }
}

#[cfg(target_os = "macos")]
mod macos {
    use crate::image_probe_support::{
        IMAGE_LIMITS, IndexedFile, MAX_QUERIES, OriginalRef, TOP, build_index, check_deadline,
        open_archive,
    };
    use crate::text_rank::{Label, Mode, PreparedLabel, Ranker, validate_query};
    use aiarc_core::{Error, Result};
    use serde::Serialize;
    use serde_json::json;
    use std::io::{self, Write};
    use std::path::PathBuf;
    use std::time::{Duration, Instant};

    const LABEL_COUNT: usize = 8;
    const LABEL_BYTES: usize = 256;

    unsafe extern "C" {
        fn ia_probe_image_classify(
            bytes: *const u8,
            length: usize,
            labels: *mut u8,
            confidences: *mut f32,
            count: *mut u32,
        ) -> i32;
    }

    fn classify(image: &[u8]) -> Result<Vec<Label>> {
        let mut labels = [[0u8; LABEL_BYTES]; LABEL_COUNT];
        let mut confidences = [0.0_f32; LABEL_COUNT];
        let mut count = 0;
        // Both fixed-size output buffers are writable for the duration of this call.
        let status = unsafe {
            ia_probe_image_classify(
                image.as_ptr(),
                image.len(),
                labels.as_mut_ptr().cast(),
                confidences.as_mut_ptr(),
                &mut count,
            )
        };
        match status {
            0 if count as usize <= LABEL_COUNT => {}
            1 => {
                return Err(Error::Invalid(
                    "expected a decodable single-frame PNG or JPEG",
                ));
            }
            2 => return Err(Error::Limit("image byte or pixel budget")),
            _ => {
                return Err(Error::Unsupported(
                    "Apple Vision classification revision 2 unavailable",
                ));
            }
        }
        labels
            .into_iter()
            .zip(confidences)
            .take(count as usize)
            .map(|(slot, confidence)| {
                let end = slot
                    .iter()
                    .position(|byte| *byte == 0)
                    .ok_or(Error::Invalid("image label length"))?;
                let text = std::str::from_utf8(&slot[..end])
                    .map_err(|_| Error::Invalid("image label encoding"))?;
                if text.is_empty()
                    || text.chars().any(char::is_control)
                    || !(0.0..=1.0).contains(&confidence)
                {
                    return Err(Error::Invalid("image label or confidence"));
                }
                Ok(Label {
                    text: text.to_owned(),
                    confidence,
                })
            })
            .collect()
    }

    #[derive(Serialize)]
    struct Hit<'a> {
        #[serde(flatten)]
        original: OriginalRef<'a>,
        label: &'a str,
        confidence: f32,
        lexical: f32,
        cosine: Option<f32>,
        score: f32,
    }

    #[derive(Serialize)]
    struct Query<'a> {
        query: &'a str,
        route: &'static str,
        query_ms: f64,
        results: Vec<Hit<'a>>,
    }

    fn rank<'a>(
        ranker: &Ranker,
        index: &'a [IndexedFile<'a, Vec<PreparedLabel>>],
        text: &'a str,
        deadline: Instant,
    ) -> Result<Query<'a>> {
        let start = Instant::now();
        check_deadline(deadline)?;
        let prepared = ranker.query(text)?;
        let mut ranked: Vec<_> = index
            .iter()
            .filter_map(|image| {
                prepared
                    .score(&image.value)
                    .map(|score| (image.file, score))
            })
            .collect();
        ranked.sort_by(|(a, left), (b, right)| {
            right.score.total_cmp(&left.score).then(a.id.cmp(&b.id))
        });
        let results = ranked
            .into_iter()
            .take(TOP)
            .map(|(file, result)| {
                Ok(Hit {
                    original: OriginalRef::new(file)?,
                    label: result.label,
                    confidence: result.confidence,
                    lexical: result.lexical,
                    cosine: result.cosine,
                    score: result.score,
                })
            })
            .collect::<Result<Vec<_>>>()?;
        check_deadline(deadline)?;
        Ok(Query {
            query: text,
            route: prepared.route(),
            query_ms: start.elapsed().as_secs_f64() * 1000.0,
            results,
        })
    }

    pub(crate) fn run() -> Result<()> {
        let usage = Error::Policy(
            "usage: phase5_text_image_search ARCHIVE --mode lexical|hybrid QUERY [...]",
        );
        let mut args = std::env::args_os().skip(1);
        let archive = PathBuf::from(args.next().ok_or(usage)?);
        if !args.next().is_some_and(|arg| arg == "--mode") {
            return Err(Error::Policy("select --mode lexical or --mode hybrid"));
        }
        let mode = args.next().ok_or(Error::Policy("missing search mode"))?;
        let mode_name = mode.to_str().ok_or(Error::Policy("invalid search mode"))?;
        let mode = match mode_name {
            "lexical" => Mode::Lexical,
            "hybrid" => Mode::Hybrid,
            _ => return Err(Error::Policy("search mode must be lexical or hybrid")),
        };
        let queries = args
            .take(MAX_QUERIES + 1)
            .map(|arg| {
                arg.into_string()
                    .map_err(|_| Error::Policy("query must be UTF-8"))
            })
            .collect::<Result<Vec<_>>>()?;
        if !(1..=MAX_QUERIES).contains(&queries.len()) {
            return Err(Error::Policy("provide 1 to 32 text queries"));
        }
        for query in &queries {
            validate_query(query)?;
        }

        let start = Instant::now();
        let deadline = start + Duration::from_secs(60);
        let reader = open_archive(&archive)?;
        let mut ranker = Ranker::new(mode)?;
        let (index, coverage) = build_index(&reader, IMAGE_LIMITS, deadline, |_, bytes| {
            let labels = classify(bytes)?;
            if labels.is_empty() {
                return Ok(None);
            }
            ranker.prepare(labels).map(Some)
        })?;
        if index.is_empty() {
            return Err(Error::Unsupported("no classified PNG or JPEG images"));
        }
        let index_ms = start.elapsed().as_secs_f64() * 1000.0;
        let queries = queries
            .iter()
            .map(|query| rank(&ranker, &index, query, deadline))
            .collect::<Result<Vec<_>>>()?;
        reader.check_identity()?;
        let response = json!({
            "schema_version": 1,
            "classifier": {
                "id": "apple-vision-classification",
                "revision": 2,
                "preprocessing": "imageio-thumbnail-512-orientation",
                "max_labels": LABEL_COUNT,
            },
            "mode": mode_name,
            "text_model": ranker.model_info(),
            "coverage": coverage,
            "index_ms": index_ms,
            "queries": queries,
        });
        let mut out = io::stdout().lock();
        serde_json::to_writer_pretty(&mut out, &response).map_err(io::Error::other)?;
        Ok(writeln!(out)?)
    }
}
