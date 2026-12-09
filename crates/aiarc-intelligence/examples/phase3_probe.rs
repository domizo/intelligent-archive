//! Local benchmark driver. The output directory must be empty and the inputs synthetic.
use aiarc_core::{ArchiveReader, LocalFile, PackOptions, pack_with_progress};
use aiarc_intelligence::{
    IndexOptions, SearchIndex, SearchMode, SearchRequest, build_index_with_model,
    vector::LocalModel,
};
use serde_json::{Value, json};
use std::fs;
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};
use std::time::Instant;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const K: usize = 10;
const TRIALS: usize = 9;

fn ms(start: Instant) -> f64 {
    start.elapsed().as_secs_f64() * 1000.0
}

fn open(path: &Path) -> Result<ArchiveReader<LocalFile>> {
    Ok(ArchiveReader::open(LocalFile::open(path)?)?)
}

fn verify(path: &Path, source: &Path) -> Result<f64> {
    let reader = open(path)?;
    let start = Instant::now();
    reader.verify_full()?;
    let elapsed = ms(start);
    for file in reader.files().iter().filter(|f| f.kind == 0) {
        let bytes = fs::read(source.join(&file.path))?;
        if reader.read_range(&file.path, 0, file.size)? != bytes {
            return Err("round-trip byte mismatch".into());
        }
    }
    Ok(elapsed)
}

fn profiles(source: &Path, output: &Path, model: &LocalModel) -> Result<Vec<Value>> {
    let options = IndexOptions {
        all: true,
        ..Default::default()
    };
    let mut records = Vec::new();
    for trial in 0..3 {
        let basic = output.join(format!("Basic-{trial}.aiarc"));
        for (profile, preview) in [("Basic", false), ("Preview", true)] {
            let path = output.join(format!("{profile}-{trial}.aiarc"));
            let start = Instant::now();
            pack_with_progress(source, &path, &PackOptions::default(), preview, &|_, _| {
                Ok(())
            })?;
            let elapsed = ms(start);
            records.push(
                json!({"profile":profile, "trial":trial, "create_ms":elapsed,
                "verify_full_ms":verify(&path,source)?, "stored_bytes":path.metadata()?.len()}),
            );
        }
        for (profile, optional_model) in [
            ("Intelligence", None),
            ("Intelligence+vectors", Some(model)),
        ] {
            let path = output.join(format!("{profile}-{trial}.aiarc"));
            let start = Instant::now();
            let reader = open(&basic)?;
            let (bytes, coverage) = build_index_with_model(&reader, &options, optional_model)?;
            let build_ms = ms(start);
            reader.write_intelligence_archive(&path, &bytes)?;
            let derive_ms = ms(start);
            records.push(
                json!({"profile":profile, "trial":trial, "derive_ms":derive_ms,
                "index_build_ms":build_ms, "section_bytes":bytes.len(), "coverage":coverage,
                "verify_full_ms":verify(&path,source)?, "stored_bytes":path.metadata()?.len()}),
            );
        }
    }
    Ok(records)
}

fn query(
    index: &SearchIndex,
    reader: &ArchiveReader<LocalFile>,
    model: &LocalModel,
    mode: SearchMode,
    query: &str,
) -> Result<Value> {
    let request = SearchRequest {
        query: query.into(),
        mode,
        top_k: K,
        ..Default::default()
    };
    let first = index.search_with_model(reader, &request, Some(model))?;
    if first.results.len() != K {
        return Err(format!("expected {K} hits for {query:?}").into());
    }
    let mut samples = Vec::new();
    for _ in 0..TRIALS {
        let start = Instant::now();
        let response = index.search_with_model(reader, &request, Some(model))?;
        samples.push(ms(start));
        if response.results.len() != K || response.route != first.route {
            return Err("unstable query result".into());
        }
    }
    samples.sort_by(f64::total_cmp);
    Ok(
        json!({"mode":mode,"query":query,"route":first.route,"top_k":K,"hits":first.results.len(),
              "median_ms":samples[samples.len()/2],"samples_ms":samples}),
    )
}

fn vectors(model: &LocalModel, texts: &[&str], path: &Path) -> Result<usize> {
    let mut out = BufWriter::new(fs::File::create_new(path)?);
    let mut count = 0;
    for text in texts {
        if let Some(vector) = model.embed(text)? {
            count += 1;
            for component in vector {
                out.write_all(&component.to_le_bytes())?;
            }
        }
    }
    out.flush()?;
    Ok(count)
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = std::env::args_os().skip(1).map(PathBuf::from).collect();
    let [source, output, held_out] = args.as_slice() else {
        return Err(
            "expected source directory, empty output directory and UTF-8 query lines".into(),
        );
    };
    if fs::read_dir(output)?.next().is_some() {
        return Err("benchmark output must be empty".into());
    }
    let start = Instant::now();
    let model = LocalModel::open("apple-word-en")?;
    let open_model_ms = ms(start);
    let first_embed = Instant::now();
    model
        .embed("migration")?
        .ok_or("missing model vocabulary")?;
    let first_embed_ms = ms(first_embed);
    let records = profiles(source, output, &model)?;
    let reader = open(&output.join("Intelligence+vectors-2.aiarc"))?;
    let load = Instant::now();
    let index = SearchIndex::load(&reader)?;
    let load_ms = ms(load);
    let queries = [
        (SearchMode::Metadata, "report-"),
        (SearchMode::Fulltext, "migration"),
        (SearchMode::Fulltext, "天体観測"),
        (SearchMode::Fulltext, "観測"),
        (SearchMode::Semantic, "coastal wildlife migration"),
        (SearchMode::Hybrid, "migration"),
    ]
    .into_iter()
    .map(|(mode, text)| query(&index, &reader, &model, mode, text))
    .collect::<Result<Vec<_>>>()?;
    let held_out = fs::read_to_string(held_out)?;
    let query_texts: Vec<_> = held_out.lines().collect();
    let mut embed_ms = Vec::new();
    for q in &query_texts {
        let start = Instant::now();
        model.embed(q)?.ok_or("unavailable query embedding")?;
        embed_ms.push(ms(start));
    }
    embed_ms.sort_by(f64::total_cmp);
    let corpus: Vec<_> = index.segments().iter().map(|s| s.text.as_str()).collect();
    let n = vectors(&model, &corpus, &output.join("vectors.f32le"))?;
    let nq = vectors(&model, &query_texts, &output.join("queries.f32le"))?;
    let data = json!({"profiles":records,"integrity":"all 12 outputs full-verified and every file byte compared",
        "queries":queries,"model":model.info(),"model_open_ms":open_model_ms,"first_embedding_ms":first_embed_ms,
        "query_embedding_median_ms":embed_ms[embed_ms.len()/2],"query_embedding_samples_ms":embed_ms,
        "index_load_ms":load_ms,"coverage":index.coverage,"corpus_vectors":n,"held_out_vectors":nq});
    fs::write(
        output.join("product.json"),
        serde_json::to_vec_pretty(&data)?,
    )?;
    Ok(())
}
