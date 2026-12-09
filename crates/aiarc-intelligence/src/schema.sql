CREATE TABLE index_info(singleton INTEGER PRIMARY KEY, generation TEXT NOT NULL, metadata_digest BLOB NOT NULL) STRICT;
CREATE TABLE documents(file_id INTEGER PRIMARY KEY, source_digest BLOB NOT NULL, status TEXT NOT NULL, body TEXT, summary TEXT) STRICT;
CREATE TABLE vector_cache(singleton INTEGER PRIMARY KEY, payload BLOB NOT NULL) STRICT;
CREATE VIRTUAL TABLE word_search USING fts5(body, content='', tokenize='unicode61');
CREATE VIRTUAL TABLE gram_search USING fts5(body, content='', tokenize='trigram');
