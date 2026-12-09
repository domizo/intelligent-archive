//! Opt-in local Phase 5 trial. The archive and its original images are read-only.
use std::process::ExitCode;

#[cfg(target_os = "macos")]
#[path = "image_probe_support/feature.rs"]
mod image_feature;
#[cfg(target_os = "macos")]
mod image_probe_support;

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
    use crate::image_feature::Feature;
    use crate::image_probe_support::{
        IMAGE_LIMITS, IndexedFile, MAX_QUERIES, OriginalRef, TOP, build_index, check_deadline,
        open_archive,
    };
    use aiarc_core::{Error, Result};
    use serde::Serialize;
    use serde_json::json;
    use std::io::{self, Write};
    use std::path::{Path, PathBuf};
    use std::time::{Duration, Instant};

    #[derive(Serialize)]
    struct Hit<'a> {
        #[serde(flatten)]
        original: OriginalRef<'a>,
        distance: f32,
    }

    #[derive(Serialize)]
    struct QueryResult<'a> {
        query: String,
        query_ms: f64,
        results: Vec<Hit<'a>>,
    }

    fn image_query<'a>(
        images: &[IndexedFile<'a, Feature>],
        path: &Path,
        deadline: Instant,
    ) -> Result<QueryResult<'a>> {
        let start = Instant::now();
        check_deadline(deadline)?;
        let query = Feature::load_query(path)?;
        let mut ranked = images
            .iter()
            .map(|image| Ok((query.distance(&image.value)?, image.file)))
            .collect::<Result<Vec<_>>>()?;
        check_deadline(deadline)?;
        ranked.sort_by(|(left, a), (right, b)| left.total_cmp(right).then(a.id.cmp(&b.id)));
        let results = ranked
            .into_iter()
            .take(TOP)
            .map(|(distance, file)| {
                Ok(Hit {
                    original: OriginalRef::new(file)?,
                    distance,
                })
            })
            .collect::<Result<Vec<_>>>()?;
        let basename = path
            .file_name()
            .ok_or(Error::Policy("query image filename"))?;
        Ok(QueryResult {
            query: basename.to_string_lossy().into_owned(),
            results,
            query_ms: start.elapsed().as_secs_f64() * 1000.0,
        })
    }

    pub fn run() -> Result<()> {
        let mut arguments = std::env::args_os().skip(1).map(PathBuf::from);
        let archive = arguments.next().ok_or(Error::Policy(
            "usage: phase5_image_search ARCHIVE QUERY_IMAGE [QUERY_IMAGE ...]",
        ))?;
        let queries: Vec<_> = arguments.take(MAX_QUERIES + 1).collect();
        if !(1..=MAX_QUERIES).contains(&queries.len()) {
            return Err(Error::Policy("provide 1 to 32 query images"));
        }

        let start = Instant::now();
        let deadline = start + Duration::from_secs(60);
        let reader = open_archive(&archive)?;
        let (index, coverage) = build_index(&reader, IMAGE_LIMITS, deadline, |_, bytes| {
            Feature::generate(bytes).map(Some)
        })?;
        let first = index.first().ok_or(Error::Unsupported(
            "no suitable archived PNG or JPEG images",
        ))?;
        let index_ms = start.elapsed().as_secs_f64() * 1000.0;
        let queries = queries
            .iter()
            .map(|path| image_query(&index, path, deadline))
            .collect::<Result<Vec<_>>>()?;
        reader.check_identity()?;
        let response = json!({
            "schema_version": 1,
            "model": {
                "id": "apple-vision-feature-print",
                "revision": 2,
                "elements": first.value.elements,
                "preprocessing": "imageio-thumbnail-512-orientation;vision-scale-fit",
            },
            "coverage": coverage,
            "index_ms": index_ms,
            "queries": queries,
        });
        let mut out = io::stdout().lock();
        serde_json::to_writer_pretty(&mut out, &response).map_err(io::Error::other)?;
        Ok(writeln!(out)?)
    }
}
