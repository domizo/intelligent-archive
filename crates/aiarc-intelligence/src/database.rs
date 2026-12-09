use super::*;
use rusqlite::config::DbConfig;
use rusqlite::limits::Limit;
use rusqlite::{Connection, params};
use std::time::{Duration, Instant};

const SCHEMA: &str = include_str!("schema.sql");
const MAX_VECTOR_BYTES: usize = 16 << 20;

pub(super) fn sql_error(err: rusqlite::Error) -> Error {
    use rusqlite::ErrorCode;
    match err.sqlite_error_code() {
        Some(
            ErrorCode::DiskFull
            | ErrorCode::OperationInterrupted
            | ErrorCode::TooBig
            | ErrorCode::OutOfMemory,
        ) => Error::Limit("SQLite work or size budget"),
        _ => Error::Invalid("invalid SQLite index"),
    }
}

fn connection() -> Result<Connection> {
    let db = Connection::open_in_memory().map_err(sql_error)?;
    for (setting, value) in [
        (DbConfig::SQLITE_DBCONFIG_DEFENSIVE, true),
        (DbConfig::SQLITE_DBCONFIG_TRUSTED_SCHEMA, false),
        (DbConfig::SQLITE_DBCONFIG_ENABLE_TRIGGER, false),
        (DbConfig::SQLITE_DBCONFIG_ENABLE_VIEW, false),
        (DbConfig::SQLITE_DBCONFIG_ENABLE_ATTACH_CREATE, false),
        (DbConfig::SQLITE_DBCONFIG_ENABLE_ATTACH_WRITE, false),
    ] {
        db.set_db_config(setting, value).map_err(sql_error)?;
    }
    for (setting, value) in [
        (
            Limit::SQLITE_LIMIT_LENGTH,
            (MAX_VECTOR_BYTES + (64 << 10)) as i32,
        ),
        (Limit::SQLITE_LIMIT_SQL_LENGTH, 16384),
        (Limit::SQLITE_LIMIT_SCHEMA, 48),
        (Limit::SQLITE_LIMIT_ATTACHED, 0),
        (Limit::SQLITE_LIMIT_COLUMN, 64),
        (Limit::SQLITE_LIMIT_EXPR_DEPTH, 32),
        (Limit::SQLITE_LIMIT_COMPOUND_SELECT, 4),
        (Limit::SQLITE_LIMIT_VDBE_OP, 25000),
        (Limit::SQLITE_LIMIT_TRIGGER_DEPTH, 0),
        (Limit::SQLITE_LIMIT_WORKER_THREADS, 0),
    ] {
        db.set_limit(setting, value).map_err(sql_error)?;
    }
    db.execute_batch("PRAGMA temp_store=MEMORY; PRAGMA page_size=4096; PRAGMA max_page_count=16384; PRAGMA mmap_size=0;").map_err(sql_error)?;
    Ok(db)
}

fn deadline(db: &mut Connection, seconds: u64) -> Result<()> {
    let end = Instant::now() + Duration::from_secs(seconds);
    db.progress_handler(1000, Some(move || Instant::now() >= end))
        .map_err(sql_error)
}

fn add_postings(db: &Connection, segments: &[Evidence]) -> Result<()> {
    let mut words = db
        .prepare("INSERT INTO word_search(rowid,body) VALUES(?1,?2)")
        .map_err(sql_error)?;
    let mut grams = db
        .prepare("INSERT INTO gram_search(rowid,body) VALUES(?1,?2)")
        .map_err(sql_error)?;
    for (i, e) in segments.iter().enumerate() {
        words.execute(params![i + 1, &e.text]).map_err(sql_error)?;
        grams.execute(params![i + 1, &e.text]).map_err(sql_error)?;
    }
    Ok(())
}

pub(super) fn encode(
    digest: [u8; 32],
    docs: &BTreeMap<u64, Document>,
    segments: &[Evidence],
    vectors: Option<&VectorIndex>,
) -> Result<Vec<u8>> {
    let mut db = connection()?;
    deadline(&mut db, 15)?;
    db.execute_batch(SCHEMA).map_err(sql_error)?;
    let tx = db.transaction().map_err(sql_error)?;
    tx.execute(
        "INSERT INTO index_info VALUES(1,?1,?2)",
        params![GENERATION, digest.as_slice()],
    )
    .map_err(sql_error)?;
    {
        let mut insert = tx
            .prepare("INSERT INTO documents VALUES(?1,?2,?3,?4,?5)")
            .map_err(sql_error)?;
        for d in docs.values() {
            insert
                .execute(params![
                    d.file_id,
                    d.digest.as_slice(),
                    d.status,
                    d.body,
                    d.summary
                ])
                .map_err(sql_error)?;
        }
    }
    add_postings(&tx, segments)?;
    if let Some(v) = vectors {
        let bytes = v.encode()?;
        if bytes.len() > MAX_VECTOR_BYTES {
            return Err(Error::Limit("embedding bytes"));
        }
        tx.execute("INSERT INTO vector_cache VALUES(1,?1)", [bytes])
            .map_err(sql_error)?;
    }
    tx.commit().map_err(sql_error)?;
    let bytes = db.serialize("main").map_err(sql_error)?;
    if bytes.len() > aiarc_core::MAX_INTELLIGENCE_INDEX {
        return Err(Error::Limit("SQLite section size"));
    }
    Ok(bytes.to_vec())
}

fn schema(db: &Connection) -> Result<BTreeMap<String, (String, String)>> {
    let mut stmt = db
        .prepare("SELECT name,type,sql FROM sqlite_schema LIMIT 49")
        .map_err(sql_error)?;
    let mut rows = stmt.query([]).map_err(sql_error)?;
    let mut entries = BTreeMap::new();
    while let Some(row) = rows.next().map_err(sql_error)? {
        let name = row
            .get_ref(0)
            .map_err(sql_error)?
            .as_str()
            .map_err(|_| Error::Invalid("SQLite schema name"))?;
        let kind = row
            .get_ref(1)
            .map_err(sql_error)?
            .as_str()
            .map_err(|_| Error::Invalid("SQLite schema type"))?;
        let ddl = row
            .get_ref(2)
            .map_err(sql_error)?
            .as_str()
            .map_err(|_| Error::Invalid("SQLite schema SQL"))?;
        if name.len() > 128
            || kind.len() > 16
            || ddl.len() > 4096
            || entries.len() >= 48
            || entries
                .insert(name.to_owned(), (kind.to_owned(), ddl.to_owned()))
                .is_some()
        {
            return Err(Error::Invalid("SQLite schema shape"));
        }
    }
    Ok(entries)
}

pub(super) fn decode<R: ReadAt>(reader: &ArchiveReader<R>, bytes: &[u8]) -> Result<SearchIndex> {
    // Serialized images in this format use standard 4096-byte pages and rollback journal mode.
    if bytes.len() < 4096
        || !bytes.len().is_multiple_of(4096)
        || &bytes[..16] != b"SQLite format 3\0"
        || bytes[16..20] != [0x10, 0, 1, 1]
        || u32::from_be_bytes(bytes[28..32].try_into().expect("SQLite header length")) as usize
            != bytes.len() / 4096
    {
        return Err(Error::Invalid("SQLite header"));
    }
    let mut untrusted = connection()?;
    untrusted
        .deserialize_read_exact("main", bytes, bytes.len(), true)
        .map_err(sql_error)?;
    untrusted
        .execute_batch("PRAGMA query_only=ON; PRAGMA trusted_schema=OFF;")
        .map_err(sql_error)?;
    deadline(&mut untrusted, 5)?;
    let mut db = connection()?;
    db.execute_batch(SCHEMA).map_err(sql_error)?;
    if schema(&untrusted)? != schema(&db)? {
        return Err(Error::Invalid("unexpected SQLite schema"));
    }
    let (key, generation, meta): (u64, String, Vec<u8>) = untrusted
        .query_one(
            "SELECT singleton,generation,metadata_digest FROM index_info",
            [],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .map_err(sql_error)?;
    if key != 1 || generation != GENERATION || meta != reader.metadata_digest() {
        return Err(Error::Unsupported(
            "stale index generation or archive digest",
        ));
    }
    let docs = load_docs(reader, &untrusted)?;
    let segments = extract::segments(reader, &docs)?;
    // An unreadable optional vector cache must not hide verified lexical evidence.
    let (vectors, vector_status) = match load_vectors(&untrusted, &segments) {
        Ok(Some(v)) => (Some(v), "ready"),
        Ok(None) => (None, "missing"),
        Err(Error::Limit(_)) => (None, "limited"),
        Err(Error::Unsupported(_)) => (None, "incompatible"),
        Err(_) => (None, "corrupt"),
    };
    // Never run MATCH on a foreign virtual table. Reindex source-digest-checked
    // canonical records into a fresh in-memory database once per open handle.
    deadline(&mut db, 15)?;
    let tx = db.transaction().map_err(sql_error)?;
    add_postings(&tx, &segments)?;
    tx.commit().map_err(sql_error)?;
    db.progress_handler(0, None::<fn() -> bool>)
        .map_err(sql_error)?;
    db.execute_batch("PRAGMA query_only=ON;")
        .map_err(sql_error)?;
    Ok(SearchIndex {
        status: "ready".into(),
        vector_status: vector_status.into(),
        coverage: coverage(reader, &docs, segments.len(), vectors.as_ref()),
        generation: reader.metadata_digest(),
        directory_digest: reader.directory_digest(),
        docs,
        segments,
        vectors,
        db: Some(db.into()),
    })
}

fn load_vectors(db: &Connection, segments: &[Evidence]) -> Result<Option<VectorIndex>> {
    let mut vector_stmt = db
        .prepare("SELECT singleton,payload FROM vector_cache LIMIT 2")
        .map_err(sql_error)?;
    let mut rows = vector_stmt.query([]).map_err(sql_error)?;
    let vectors = if let Some(row) = rows.next().map_err(sql_error)? {
        let payload = row
            .get_ref(1)
            .map_err(sql_error)?
            .as_blob()
            .map_err(|_| Error::Invalid("embedding data type"))?;
        if row.get::<_, u64>(0).map_err(sql_error)? != 1 || payload.len() > MAX_VECTOR_BYTES {
            return Err(Error::Invalid("embedding cache"));
        }
        Some(VectorIndex::decode(payload, segments)?)
    } else {
        None
    };
    if rows.next().map_err(sql_error)?.is_some() {
        return Err(Error::Invalid("multiple embedding caches"));
    }
    Ok(vectors)
}

fn load_docs<R: ReadAt>(
    reader: &ArchiveReader<R>,
    db: &Connection,
) -> Result<BTreeMap<u64, Document>> {
    let mut docs = BTreeMap::new();
    let mut sum = 0;
    let mut stmt=db.prepare("SELECT file_id,source_digest,status,body,summary FROM documents ORDER BY file_id LIMIT 8193").map_err(sql_error)?;
    let mut rows = stmt.query([]).map_err(sql_error)?;
    while let Some(row) = rows.next().map_err(sql_error)? {
        if docs.len() >= MAX_DOCUMENTS {
            return Err(Error::Limit("document count"));
        }
        let id: usize = row.get(0).map_err(sql_error)?;
        let file = id
            .checked_sub(1)
            .and_then(|i| reader.files().get(i))
            .filter(|f| f.kind == 0)
            .ok_or(Error::Invalid("search reference to missing file"))?;
        let digest = row
            .get_ref(1)
            .map_err(sql_error)?
            .as_blob()
            .map_err(|_| Error::Invalid("document digest type"))?;
        if Some(digest) != file.content_digest.as_ref().map(<[u8; 32]>::as_slice) {
            return Err(Error::Unsupported("stale indexed source"));
        }
        let field = |n| -> Result<Option<&str>> {
            row.get_ref(n)
                .map_err(sql_error)?
                .as_str_or_null()
                .map_err(|_| Error::Invalid("document string type"))
        };
        let status = field(2)?.ok_or(Error::Invalid("document status"))?;
        let body = field(3)?;
        let summary = field(4)?;
        if !matches!(status, "indexed" | "unsupported" | "failed" | "limited")
            || (status == "indexed") != body.is_some()
        {
            return Err(Error::Invalid("index document state"));
        }
        if let Some(text) = body {
            sum += text.len();
            if text.len() > MAX_FILE_BYTES || sum > MAX_TEXT_BYTES {
                return Err(Error::Limit("indexed text bytes"));
            }
            if text.len() as u64 != file.size
                || blake3::hash(text.as_bytes()).as_bytes().as_slice() != digest
                || text.contains('\0')
            {
                return Err(Error::Invalid(
                    "indexed text does not match original digest",
                ));
            }
        }
        if summary.is_some_and(|s| body.is_none_or(|text| s != extract::summary(text))) {
            return Err(Error::Invalid("summary provenance"));
        }
        docs.insert(
            file.id,
            Document {
                file_id: file.id,
                digest: file.content_digest.expect("regular file digest"),
                status: status.into(),
                body: body.map(String::from),
                summary: summary.map(String::from),
            },
        );
    }
    Ok(docs)
}

pub(super) fn ranked(db: &mut Connection, query: &str, grams: bool) -> Result<Vec<usize>> {
    let sql = if grams {
        "SELECT rowid FROM gram_search WHERE gram_search MATCH ?1 ORDER BY rank,rowid LIMIT 8192"
    } else {
        "SELECT rowid FROM word_search WHERE word_search MATCH ?1 ORDER BY rank,rowid LIMIT 8192"
    };
    deadline(db, 2)?;
    let phrase = format!("\"{}\"", query.replace('"', "\"\""));
    let mut stmt = db.prepare(sql).map_err(sql_error)?;
    stmt.query_map([phrase], |r| r.get::<_, usize>(0))
        .map_err(sql_error)?
        .map(|i| {
            i.map_err(sql_error)?
                .checked_sub(1)
                .ok_or(Error::Invalid("FTS row ID"))
        })
        .collect()
}
