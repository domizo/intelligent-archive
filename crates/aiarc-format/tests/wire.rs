use aiarc_format::*;
use proptest::prelude::*;

const GOLDEN: &[u8] = include_bytes!("../../../fixtures/basic-0.1.aiarc");

fn section(type_id: u32, offset: u64, length: u64, flags: u32) -> Section {
    Section {
        type_id,
        flags,
        offset,
        length,
        stored_digest: [0; 32],
    }
}
fn manifest(bytes: &[u8], data_len: u64) -> Result<Metadata> {
    let data = section(1, 64, data_len, 3);
    let mut meta = section(2, 64 + data_len, bytes.len() as u64, 1);
    meta.stored_digest = *blake3::hash(bytes).as_bytes();
    parse_metadata(bytes, &data, &meta)
}
fn directory(sections: &[Section], end: u64) -> Result<Vec<Section>> {
    let wire = encode_directory(sections)?;
    let footer = Footer {
        dir_offset: end,
        dir_len: wire.len() as u64,
        dir_digest: *blake3::hash(&wire).as_bytes(),
    };
    parse_directory(&wire, &footer)
}

#[test]
fn t14_golden_matches_independently_specified_fields_and_cbor() {
    assert_eq!(parse_header(&GOLDEN[..64]).unwrap(), 0);
    let footer = parse_footer(&GOLDEN[321..], 417).unwrap();
    assert_eq!((footer.dir_offset, footer.dir_len), (185, 136));
    let sections = parse_directory(&GOLDEN[185..321], &footer).unwrap();
    let m = parse_metadata(&GOLDEN[70..185], &sections[0], &sections[1]).unwrap();
    assert_eq!((m.files.len(), m.chunks.len()), (2, 1));
    assert_eq!(m.files[0].path, "docs");
    assert_eq!(m.files[0].kind, 1);
    let f = &m.files[1];
    assert_eq!((f.path.as_str(), f.kind, f.size), ("docs/a.txt", 0, 6));
    assert_eq!(
        (f.mode, f.mtime_sec, f.mtime_nsec),
        (Some(0o644), Some(-1), Some(1))
    );
    assert_eq!(f.chunk_ids, [1]);
    assert_eq!(f.content_digest, Some(*blake3::hash(b"hello\n").as_bytes()));
    assert_eq!(m.chunks[0].digest, f.content_digest.unwrap());
    assert_eq!(m.chunks[0].stored_offset, 64);
    assert_eq!(&GOLDEN[64..70], b"hello\n");
    assert_eq!(encode_header(), GOLDEN[..64]);
    assert_eq!(encode_metadata(&m).unwrap(), GOLDEN[70..185]);
    assert_eq!(encode_directory(&sections).unwrap(), GOLDEN[185..321]);
    assert_eq!(
        encode_footer(185, &GOLDEN[185..321]).unwrap(),
        GOLDEN[321..]
    );
}

#[test]
fn t06_fixed_records_reject_mutations_and_footer_relocation() {
    for i in [0, 8, 10, 12, 16, 32, 63] {
        let mut b = GOLDEN[..64].to_vec();
        b[i] ^= 1;
        assert!(parse_header(&b).is_err(), "header byte {i}");
    }
    for i in [0, 8, 10, 12, 16, 24, 32, 40, 80, 95] {
        let mut b = GOLDEN[321..].to_vec();
        b[i] ^= 1;
        assert!(parse_footer(&b, 417).is_err(), "footer byte {i}");
    }
    for missing in 1..=96 {
        assert!(parse_footer(&GOLDEN[321 - missing..417 - missing], 417 - missing as u64).is_err());
    }
    let mut extra = GOLDEN[322..].to_vec();
    extra.push(0);
    assert!(parse_footer(&extra, 418).is_err());
    let mut b = GOLDEN[321..].to_vec();
    b[16..24].copy_from_slice(&u64::MAX.to_le_bytes());
    assert!(parse_footer(&b, 417).is_err());
    let footer = parse_footer(&GOLDEN[321..], 417).unwrap();
    let mut d = GOLDEN[185..321].to_vec();
    d[25] ^= 1;
    assert!(parse_directory(&d, &footer).is_err());
    let mut sections = parse_directory(&GOLDEN[185..321], &footer).unwrap();
    sections[1].stored_digest[0] ^= 1;
    assert!(parse_metadata(&GOLDEN[70..185], &sections[0], &sections[1]).is_err());
}

#[test]
fn t07_cbor_rejects_noncanonical_trailing_deep_and_oversized_records() {
    assert!(manifest(&[0x83, 1, 0x80, 0x80], 0).is_ok());
    for bytes in [
        vec![0x98, 3, 1, 0x80, 0x80],
        vec![0x83, 0x18, 1, 0x80, 0x80],
        vec![0x83, 1, 0x98, 0, 0x80],
        vec![0x83, 1, 0x80, 0x9a, 0, 0, 0, 0],
        vec![0x83, 1, 0x80, 0x80, 0],
        vec![0x83, 1, 0x9f, 0xff, 0x80],
        vec![0x83, 1, 0xa0, 0x80],
        vec![0x83, 1, 0x9b, 255, 255, 255, 255, 255, 255, 255, 255],
        vec![0x83, 1, 0x9a, 0, 0, 0x10, 0, 0x80],
        vec![0x81; 8192],
    ] {
        assert!(manifest(&bytes, 0).is_err());
    }
    let raw = &GOLDEN[70..185];
    let mut invalid_utf8 = raw.to_vec();
    invalid_utf8[6] = 0xff;
    assert!(manifest(&invalid_utf8, 6).is_err());
    for (at, replacement) in [(5, vec![0x78, 4]), (35, vec![0x38, 0])] {
        // Replace a short CBOR text length or signed integer with a longer encoding.
        let mut noncanonical = raw.to_vec();
        noncanonical.splice(at..=at, replacement);
        assert!(manifest(&noncanonical, 6).is_err());
    }
}

fn reference() -> Metadata {
    manifest(&GOLDEN[70..185], 6).unwrap()
}

#[test]
fn t07_manifest_rejects_inconsistent_sizes_ids_shapes_and_references() {
    let bad_cases: &[fn(&mut Metadata)] = &[
        |m| m.files[1].id = 1,
        |m| m.files[1].path = "other/f".into(),
        |m| m.files[0].content_digest = Some([0; 32]),
        |m| m.files[0].size = 3,
        |m| m.files[1].mode = Some(0o4000),
        |m| m.files[1].mtime_nsec = None,
        |m| m.files[1].mtime_nsec = Some(1_000_000_000),
        |m| m.files[1].chunk_ids[0] = 0,
        |m| m.files[1].chunk_ids[0] = u64::MAX,
        |m| m.files[1].size += 1,
        |m| m.files[1].size = MAX_LOGICAL + 1,
        |m| m.chunks[0].id = 0,
        |m| m.chunks[0].codec_id = 2,
        |m| m.chunks[0].stored_offset = u64::MAX,
        |m| m.chunks[0].stored_len = 0,
        |m| m.chunks[0].raw_len = MAX_CHUNK + 1,
        |m| m.chunks[0].codec_id = 1,
        |m| m.files.clear(),
    ];
    for bad in bad_cases {
        let mut m = reference();
        bad(&mut m);
        assert!(manifest(&encode_metadata(&m).unwrap(), 6).is_err());
    }
    let mut m = reference();
    m.files[1].size = 0;
    m.files[1].chunk_ids.clear();
    m.chunks.clear();
    assert!(manifest(&encode_metadata(&m).unwrap(), 0).is_err());
    m.files[1].content_digest = Some(*blake3::hash(b"").as_bytes());
    assert!(manifest(&encode_metadata(&m).unwrap(), 0).is_ok());
}

#[test]
fn t09_portable_paths_and_canonical_caseless_collisions() {
    for path in [
        "",
        ".",
        "..",
        "/root",
        "a/../b",
        "a//b",
        "a/",
        "C:foo",
        "\\\\host\\x",
        "name.",
        "a ",
        "p/nul.ExT",
        "COM¹.log",
        "lpt²",
        "cOn .local",
        "NUL\0",
        "a\u{85}",
        "x?",
        "d/CONIN$",
    ] {
        assert!(validate_path(path).is_err(), "{path:?}");
    }
    for path in [".hidden", "日本語/海", "comic.txt", "com12", "PRNews"] {
        assert!(validate_path(path).is_ok());
    }
    assert!(validate_path(&"x".repeat(256)).is_err());
    assert!(validate_path(&["a"; 129].join("/")).is_err());
    for (a, b) in [("Å", "A\u{30a}"), ("straße", "STRASSE"), ("Σ", "ς")] {
        assert_eq!(collision_key(a), collision_key(b));
        let mut m = reference();
        let (a, b) = if a < b { (a, b) } else { (b, a) };
        m.files[0].path = a.into();
        m.files[1].path = b.into();
        assert!(matches!(
            manifest(&encode_metadata(&m).unwrap(), 6),
            Err(Error::Policy(_))
        ));
    }
}

#[test]
fn t12_extensions_validate_flags_hash_and_coverage() {
    let mut h = encode_header();
    h[24] = 16;
    assert_eq!(parse_header(&h).unwrap(), 16);
    let base = [
        section(1, 64, 0, 3),
        section(2, 64, 4, 1),
        section(3, 68, 3, 0),
    ];
    assert!(directory(&base, 71).is_ok());
    let reordered = [section(2, 64, 4, 1), section(1, 68, 0, 3)];
    assert!(directory(&reordered, 68).is_ok());
    for flags in [1, 2, 3, 4, 1 << 31] {
        let mut bad = base.clone();
        bad[2].flags = flags;
        assert!(matches!(directory(&bad, 71), Err(Error::Unsupported(_))));
    }
    let mut bad = base.clone();
    bad[1].flags = 0;
    assert!(directory(&bad, 71).is_err());
    let mut bad = base.clone();
    bad[2].type_id = 2;
    assert!(directory(&bad, 71).is_err());
    let mut bad = base.clone();
    bad[2].offset = 67;
    assert!(directory(&bad, 71).is_err());
    let mut bad = base.clone();
    bad[2].length = 0;
    assert!(directory(&bad, 68).is_err());
    let mut bad = base.clone();
    bad[1].length = u64::MAX;
    assert!(directory(&bad, 71).is_err());
    let mut bad = base.clone();
    bad[1].length = MAX_METADATA + 1;
    assert!(matches!(directory(&bad, 71), Err(Error::Limit(_))));
    let mut bad = base;
    bad[0].stored_digest[10] = 1;
    assert!(directory(&bad, 71).is_err());
}

proptest! {
    #[test]
    fn t13_arbitrary_wire_and_paths_do_not_panic(b in prop::collection::vec(any::<u8>(),0..2048),name in ".{0,500}") {
        let _=parse_header(&b);
        let _=parse_footer(&b,b.len() as u64);
        let _=parse_directory(&b,&Footer{dir_offset:64,dir_len:b.len() as u64,dir_digest:*blake3::hash(&b).as_bytes()});
        let _=manifest(&b,0);
        let _=validate_path(&name);
        if validate_path(&name).is_ok() {
            prop_assert_eq!(collision_key(&name),collision_key(&collision_key(&name)));
        }
    }

    #[test]
    fn t13_reference_model_roundtrip(n in 1..=128usize, mode in prop::option::of(0..=511u16), s in any::<i64>()) {
        let mut m=reference();
        m.files[1].size=(6*n) as u64;
        m.files[1].chunk_ids=vec![1;n];
        m.files[1].mode=mode;
        m.files[1].mtime_sec=Some(s);
        prop_assert_eq!(manifest(&encode_metadata(&m).unwrap(),6).unwrap(),m);
    }
}
