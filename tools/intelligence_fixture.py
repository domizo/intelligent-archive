"""Generate and check the Intelligence 1 golden vector (project fixtures only)."""
import argparse
from hashlib import sha256
from pathlib import Path
import sqlite3
import struct

from inspect_fixture import FOOTER, HEADER, HEADER_FIELDS, META, RAW, SECTION, blake3

GENERATION = "aiarc-context/1;utf8/1;lines=2048B;overlap=256B;unicode61+trigram/1"
SCHEMA = Path(__file__).resolve().parents[1] / "crates/aiarc-intelligence/src/schema.sql"


def database():
    with sqlite3.connect(":memory:") as db:
        db.execute("PRAGMA page_size=4096")
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.execute("INSERT INTO index_info VALUES(1,?,?)", (GENERATION, blake3(META).digest()))
        db.execute("INSERT INTO documents VALUES(2,?,'indexed',?,NULL)",
                   (blake3(RAW).digest(), RAW.decode()))
        for table in ("word_search", "gram_search"):
            db.execute(f"INSERT INTO {table}(rowid, body) VALUES(1, ?)", (RAW.decode(),))
        db.commit()
        return db.serialize()


def envelope(db_image):
    output = bytearray(HEADER.pack(*HEADER_FIELDS))
    rows = bytearray(struct.pack("<II", 3, 0))
    for section_id, flags, payload in ((1, 3, RAW), (2, 1, META), (768, 0, db_image)):
        digest = bytes(32) if section_id == 1 else blake3(payload).digest()
        rows.extend(SECTION.pack(section_id, flags, len(output), len(payload), digest, bytes(8)))
        output.extend(payload)
    footer = FOOTER.pack(b"AIARCFTR", 0, 1, 96, len(output), len(rows),
                         len(output) + len(rows) + FOOTER.size, 1, blake3(rows).digest(), bytes(16))
    return output + rows + footer


def inspect(path):
    with path.open("rb") as stream:
        data = stream.read(65537)
    if not 4096 <= len(data) <= 65536:
        raise ValueError("golden fixture length")
    end = len(data) - FOOTER.size - (8 + 3 * SECTION.size)
    db_image = data[HEADER.size + len(RAW) + len(META):end]
    if data != envelope(db_image):
        raise ValueError("unexpected envelope or digest")
    # A byte-exact SQLite snapshot may depend on the SQLite build. Verify this
    # checked-in fixture semantically as well as against the fixed container bytes.
    if sha256(data).hexdigest() != GOLDEN_SHA256:
        raise ValueError("golden vector SHA-256 differs")
    with sqlite3.connect(":memory:") as db:
        db.deserialize(db_image)
        db.execute("PRAGMA query_only=ON")
        row = db.execute("SELECT generation, metadata_digest FROM index_info").fetchone()
        if row != (GENERATION, blake3(META).digest()):
            raise ValueError("generation or source binding")
        rows = db.execute("SELECT file_id, source_digest, body, summary FROM documents").fetchall()
        if rows != [(2, blake3(RAW).digest(), RAW.decode(), None)]:
            raise ValueError("source document")
        for table in ("word_search", "gram_search"):
            if db.execute(f"SELECT rowid FROM {table} WHERE {table} MATCH 'hello'").fetchall() != [(1,)]:
                raise ValueError("missing FTS result")
    print(f"OK: {len(data)} bytes, SQLite image {len(db_image)} bytes, SHA-256 {GOLDEN_SHA256}")


GOLDEN_SHA256 = "b3141344a6483640adcee1d945b6e280ffdf7ff10743cfe2ba92e0c846ce311d"

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    if args.create:
        with args.path.open("xb") as output:
            output.write(envelope(database()))
    inspect(args.path)
