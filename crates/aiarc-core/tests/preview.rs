use aiarc_core::{
    ArchiveReader, Error, LocalFile, MemorySource, PackOptions, ReadAt, Result, pack_directory,
    pack_with_progress,
};
use aiarc_format::{MAX_EXCERPT, MAX_PREVIEWS, parse_preview_index};
use std::{
    fs,
    sync::{Arc, Mutex},
};
const BASIC: &[u8] = include_bytes!("../../../fixtures/basic-0.1.aiarc");
const GOLD: &[u8] = include_bytes!("../../../fixtures/preview-1.aiarc");

struct Measured {
    bytes: MemorySource,
    reads: Arc<Mutex<Vec<(u64, usize)>>>,
}
impl ReadAt for Measured {
    fn len(&self) -> Result<u64> {
        self.bytes.len()
    }
    fn read_exact_at(&self, offset: u64, buf: &mut [u8]) -> Result<()> {
        self.reads.lock().unwrap().push((offset, buf.len()));
        self.bytes.read_exact_at(offset, buf)
    }
}

#[test]
fn preview_golden_reads_only_selected_payload_without_data() {
    let reads = Arc::new(Mutex::new(Vec::new()));
    let reader = ArchiveReader::open(Measured {
        bytes: MemorySource(GOLD.to_vec()),
        reads: reads.clone(),
    })
    .unwrap();
    assert_eq!(reader.inspect().unwrap().profile, "Preview");
    assert_eq!(reader.list(None, None, 10).unwrap().entries.len(), 2);
    let opened = reads.lock().unwrap().clone();
    assert!(
        opened
            .iter()
            .all(|&(p, n)| (p >= 70 || p + n as u64 <= 64) && (p >= 319 || p + n as u64 <= 313))
    );
    reads.lock().unwrap().clear();
    let preview = reader.representative_preview().unwrap().unwrap();
    assert_eq!(preview.file_id, 2);
    assert_eq!(preview.status, "ready");
    assert_eq!(preview.payload, b"hello\n");
    assert_eq!(*reads.lock().unwrap(), [(313, 6)]);
    reader.verify_full().unwrap();
    let basic = ArchiveReader::open(MemorySource(BASIC.to_vec())).unwrap();
    assert_eq!(basic.inspect().unwrap().profile, "Basic");
    assert!(basic.preview(2).unwrap().is_none());
    assert!(basic.representative_preview().unwrap().is_none());
}

fn seal_updated_index(bytes: &mut [u8]) {
    let hash = blake3::hash(&bytes[185..313]);
    bytes[319 + 8 + 2 * 64 + 24..319 + 8 + 2 * 64 + 56].copy_from_slice(hash.as_bytes());
    let directory_hash = blake3::hash(&bytes[319..583]);
    bytes[583 + 48..583 + 80].copy_from_slice(directory_hash.as_bytes());
}

#[test]
fn preview_checks_identity_integrity_and_extents_before_display() {
    let mut bytes = GOLD.to_vec();
    bytes[201 + 8] ^= 1;
    seal_updated_index(&mut bytes);
    let stale = ArchiveReader::open(MemorySource(bytes)).unwrap();
    let p = stale.preview(2).unwrap().unwrap();
    assert_eq!(p.status, "stale");
    assert!(p.payload.is_empty() && p.payload_digest.is_none());
    assert!(stale.representative_preview().unwrap().is_none());

    let mut bytes = GOLD.to_vec();
    bytes[313] ^= 1;
    let reader = ArchiveReader::open(MemorySource(bytes)).unwrap();
    assert!(reader.preview(2).is_err());
    assert!(reader.verify_full().is_err());

    let files = ArchiveReader::open(MemorySource(BASIC.to_vec())).unwrap();
    for (at, value) in [
        (8, 129),
        (16, 1),
        (16 + 41, 99),
        (16 + 44, 2),
        (16 + 60, 1),
        (16 + 64, 255),
        (16 + 100, 1),
    ] {
        let mut index = GOLD[185..313].to_vec();
        index[at] = value;
        assert!(
            parse_preview_index(&index, files.files(), 6).is_err(),
            "byte {at}"
        );
    }
    let mut bytes = GOLD.to_vec();
    bytes[185] ^= 1;
    assert!(ArchiveReader::open(MemorySource(bytes)).is_err());
}

#[test]
fn writer_resizes_png_and_jpeg_sanitizes_text_and_preserves_originals() {
    let temp = tempfile::tempdir().unwrap();
    let base = temp.path().canonicalize().unwrap();
    let src = base.join("input");
    fs::create_dir(&src).unwrap();
    let image = image::RgbImage::from_pixel(320, 160, image::Rgb([80, 120, 30]));
    image.save(src.join("a.jpg")).unwrap();
    image.save(src.join("b.png")).unwrap();
    fs::write(
        src.join("c.txt"),
        format!("{}é", "x".repeat(MAX_EXCERPT - 1)),
    )
    .unwrap();
    fs::write(src.join("d.txt"), "").unwrap();
    fs::write(src.join("e.bin"), [0, 1, 2]).unwrap();
    fs::write(src.join("f.png"), "damaged").unwrap();
    fs::write(src.join("g.txt"), "hello\u{202e}text").unwrap();
    image::RgbImage::new(2049, 1)
        .save(src.join("h-oversized.png"))
        .unwrap();
    let path = base.join("preview.aiarc");
    pack_with_progress(&src, &path, &PackOptions::default(), true, &|_, _| Ok(())).unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&path).unwrap()).unwrap();
    reader.verify_full().unwrap();
    for name in ["a.jpg", "b.png"] {
        let f = reader.stat(name).unwrap();
        let p = reader.preview(f.id).unwrap().unwrap();
        if cfg!(feature = "image-previews") {
            assert_eq!(p.mime_type, "image/png");
            assert_eq!((p.width, p.height), (Some(128), Some(64)));
            assert_eq!(
                p.source_digest,
                *blake3::hash(&fs::read(src.join(name)).unwrap()).as_bytes()
            );
            let img = image::load_from_memory(&p.payload).unwrap();
            assert_eq!((img.width(), img.height()), (128, 64));
        } else {
            assert_eq!(p.status, "unsupported");
            assert!(p.payload.is_empty());
        }
    }
    assert_eq!(
        reader.preview(3).unwrap().unwrap().payload.len(),
        MAX_EXCERPT - 1
    );
    let empty = reader.preview(4).unwrap().unwrap();
    assert_eq!(empty.status, "ready");
    assert!(empty.payload.is_empty());
    assert_eq!(reader.preview(5).unwrap().unwrap().status, "unsupported");
    assert_eq!(
        reader.preview(6).unwrap().unwrap().status,
        if cfg!(feature = "image-previews") {
            "error"
        } else {
            "unsupported"
        }
    );
    assert_eq!(reader.preview(7).unwrap().unwrap().status, "error");
    assert_eq!(reader.preview(8).unwrap().unwrap().status, "unsupported");
    assert_eq!(
        reader
            .representative_preview()
            .unwrap()
            .unwrap()
            .preview_kind,
        if cfg!(feature = "image-previews") {
            "thumbnail"
        } else {
            "text_excerpt"
        }
    );
    let restored = base.join("out");
    reader.extract(&[], &restored).unwrap();
    for f in fs::read_dir(&src).unwrap() {
        let entry = f.unwrap();
        assert_eq!(
            fs::read(entry.path()).unwrap(),
            fs::read(restored.join(entry.file_name())).unwrap()
        );
    }
}

#[test]
fn basic_writer_and_single_file_and_entry_budget_and_cancellation() {
    let temp = tempfile::tempdir().unwrap();
    let base = temp.path().canonicalize().unwrap();
    let src = base.join("src");
    fs::create_dir(&src).unwrap();
    let text = src.join("one.txt");
    fs::write(&text, "one").unwrap();
    let basic = base.join("basic");
    let single = base.join("single");
    pack_directory(&src, &basic, &PackOptions::default()).unwrap();
    pack_with_progress(&text, &single, &PackOptions::default(), false, &|_, _| {
        Ok(())
    })
    .unwrap();
    assert_eq!(fs::read(&basic).unwrap(), fs::read(&single).unwrap());
    let cancelled = base.join("cancelled");
    // After all data is read, the final callback runs after staging and before publication.
    let completed = std::sync::atomic::AtomicUsize::new(0);
    assert!(
        pack_with_progress(
            &text,
            &cancelled,
            &PackOptions::default(),
            true,
            &|done, total| {
                if done == 3
                    && total == 3
                    && completed.fetch_add(1, std::sync::atomic::Ordering::Relaxed) == 1
                {
                    Err(Error::Policy("cancel"))
                } else {
                    Ok(())
                }
            }
        )
        .is_err()
    );
    assert!(!cancelled.exists());
    for i in 0..MAX_PREVIEWS {
        fs::write(src.join(format!("{i:03}.txt")), "").unwrap();
    }
    let bounded = base.join("bounded");
    pack_with_progress(
        &src,
        &bounded,
        &PackOptions::default(),
        true,
        &|_, _| Ok(()),
    )
    .unwrap();
    let reader = ArchiveReader::open(LocalFile::open(&bounded).unwrap()).unwrap();
    assert_eq!(reader.files().len(), MAX_PREVIEWS + 1);
    assert!(reader.preview(MAX_PREVIEWS as u64).unwrap().is_some());
    assert!(reader.preview(MAX_PREVIEWS as u64 + 1).unwrap().is_none());
}

#[test]
fn thumbnail_read_and_integrity_checks_are_independent_of_generator_features() {
    use aiarc_format::{
        PreviewEntry, PreviewKind, PreviewStatus, Section, encode_directory, encode_footer,
        encode_preview_index, parse_directory, parse_footer,
    };
    // A synthetic thumbnail for the text in the Basic golden. A thumbnail can be
    // read even by clients that did not compile the JPEG/PNG generation library.
    let mut png = Vec::new();
    {
        let mut enc = png::Encoder::new(&mut png, 1, 1);
        enc.set_color(png::ColorType::Rgba);
        enc.set_depth(png::BitDepth::Eight);
        let mut writer = enc.write_header().unwrap();
        writer.write_image_data(&[20, 40, 80, 255]).unwrap();
    }
    let old_footer = parse_footer(&BASIC[BASIC.len() - 96..], BASIC.len() as u64).unwrap();
    let sections = parse_directory(&BASIC[185..321], &old_footer).unwrap();
    for damaged in [false, true] {
        let mut payload = png.clone();
        if damaged {
            payload[16] = 1;
        } // IHDR dimensions no longer agree with the index.
        let entry = PreviewEntry {
            file_id: 2,
            source_digest: *blake3::hash(b"hello\n").as_bytes(),
            kind: PreviewKind::Thumbnail,
            status: PreviewStatus::Ready,
            width: 1,
            height: 1,
            prefix_bytes: 0,
            offset: 0,
            length: payload.len() as u32,
            digest: *blake3::hash(&payload).as_bytes(),
        };
        let mut bytes = BASIC[..185].to_vec();
        let mut rows = sections.clone();
        for (id, data) in [
            (aiarc_format::PREVIEW_INDEX, encode_preview_index(&[entry])),
            (aiarc_format::PREVIEW_PAYLOAD, payload),
        ] {
            rows.push(Section {
                type_id: id,
                flags: 0,
                offset: bytes.len() as u64,
                length: data.len() as u64,
                stored_digest: *blake3::hash(&data).as_bytes(),
            });
            bytes.extend_from_slice(&data);
        }
        let directory = encode_directory(&rows).unwrap();
        let footer = encode_footer(bytes.len() as u64, &directory).unwrap();
        bytes.extend(directory);
        bytes.extend(footer);
        let reader = ArchiveReader::open(MemorySource(bytes)).unwrap();
        if damaged {
            assert!(reader.preview(2).is_err());
            assert!(reader.verify_full().is_err());
        } else {
            assert_eq!(reader.preview(2).unwrap().unwrap().payload, png);
            reader.verify_full().unwrap();
        }
    }
}
