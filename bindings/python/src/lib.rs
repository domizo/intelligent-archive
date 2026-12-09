//! Read-only Python access to one local archive. Files and indexes stay in Rust.
#![forbid(unsafe_code)]

use aiarc_core::{ArchiveReader, Error, LocalFile, ReadLimits, Result};
use aiarc_intelligence::{Filters, SearchIndex, SearchRequest, SearchResponse};
use pyo3::exceptions::{PyNotImplementedError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

fn py_error(error: Error) -> PyErr {
    match error {
        Error::Io(inner) => inner.into(),
        Error::Unsupported(_) => PyNotImplementedError::new_err(error.to_string()),
        Error::Invalid(_) | Error::Authentication | Error::Limit(_) | Error::Policy(_) => {
            PyValueError::new_err(error.to_string())
        }
    }
}

struct Session {
    reader: ArchiveReader<LocalFile>,
    index: Mutex<Option<SearchIndex>>,
}

impl Session {
    fn search(&self, request: &SearchRequest, model: Option<&str>) -> Result<SearchResponse> {
        self.reader.check_identity()?;
        let model = request.open_model(model)?;
        let response = if request.uses_only_metadata() {
            SearchIndex::metadata_only(&self.reader)?.search(&self.reader, request)?
        } else {
            let mut cached = self
                .index
                .lock()
                .map_err(|_| Error::Policy("search index unavailable"))?;
            let index = match cached.as_ref() {
                Some(index) => index,
                None => cached.insert(SearchIndex::load(&self.reader)?),
            };
            index.search_with_model(&self.reader, request, model.as_ref())?
        };
        self.reader.check_identity()?;
        Ok(response)
    }
}

/// An open local Intelligent Archive. Use as a context manager or call close().
#[pyclass(frozen, module = "intelligent_archive")]
struct Archive {
    // Operations hold an Arc while detached from the interpreter. Concurrent close()
    // prevents new operations and lets an already-started read finish on the same file.
    session: Mutex<Option<Arc<Session>>>,
}

impl Archive {
    fn session(&self) -> PyResult<Arc<Session>> {
        self.session
            .lock()
            .map_err(|_| PyRuntimeError::new_err("archive handle unavailable"))?
            .clone()
            .ok_or_else(|| PyValueError::new_err("archive is closed"))
    }
}

#[pymethods]
impl Archive {
    fn __enter__(slf: PyRef<'_, Self>) -> PyResult<PyRef<'_, Self>> {
        slf.session()?;
        Ok(slf)
    }

    fn __exit__(
        &self,
        py: Python<'_>,
        _exc_type: &Bound<'_, PyAny>,
        _exc_value: &Bound<'_, PyAny>,
        _traceback: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        self.close(py)
    }

    /// Release the file and the lazy search index. Repeated calls are safe.
    fn close(&self, py: Python<'_>) -> PyResult<()> {
        let session = self
            .session
            .lock()
            .map_err(|_| PyRuntimeError::new_err("archive handle unavailable"))?
            .take();
        py.detach(move || drop(session));
        Ok(())
    }

    /// Return entries in UTF-8 byte order and next_cursor for the next page.
    #[pyo3(signature = (*, prefix=None, after=None, limit=100))]
    fn list<'py>(
        &self,
        py: Python<'py>,
        prefix: Option<&str>,
        after: Option<&str>,
        limit: usize,
    ) -> PyResult<Bound<'py, PyDict>> {
        let session = self.session()?;
        let page = py
            .detach(|| {
                let page = session.reader.list(prefix, after, limit)?;
                session.reader.check_identity()?;
                Ok(page)
            })
            .map_err(py_error)?;
        Ok(pythonize::pythonize(py, &page)?.cast_into()?)
    }

    /// Return one whole file as bytes, verifying the file digest (up to 16 MiB).
    fn read<'py>(&self, py: Python<'py>, path: &str) -> PyResult<Bound<'py, PyBytes>> {
        let session = self.session()?;
        let size = py
            .detach(|| {
                let entry = session.reader.stat(path)?;
                if entry.kind != 0 {
                    return Err(Error::Policy("cannot read a directory"));
                }
                if entry.size > ReadLimits::default().range_bytes as u64 {
                    return Err(Error::Limit(
                        "whole-file read exceeds 16 MiB; use read_range",
                    ));
                }
                Ok(entry.size as usize)
            })
            .map_err(py_error)?;
        PyBytes::new_with(py, size, |mut dest| {
            py.detach(|| session.reader.copy_file_to(path, &mut dest))
                .map_err(py_error)
        })
    }

    /// Return an exact byte range after verifying its referenced chunks (up to 16 MiB).
    fn read_range<'py>(
        &self,
        py: Python<'py>,
        path: &str,
        offset: u64,
        length: u64,
    ) -> PyResult<Bound<'py, PyBytes>> {
        let session = self.session()?;
        let data = py
            .detach(|| session.reader.read_range(path, offset, length))
            .map_err(py_error)?;
        PyBytes::new_with(py, data.len(), |dest| {
            dest.copy_from_slice(&data);
            Ok(())
        })
    }

    /// Check the opened archive's identity. full=True also verifies every file and section.
    #[pyo3(signature = (*, full=false))]
    fn verify(&self, py: Python<'_>, full: bool) -> PyResult<()> {
        let session = self.session()?;
        py.detach(|| {
            if full {
                session.reader.verify_full()
            } else {
                session.reader.check_identity()
            }
        })
        .map_err(py_error)
    }

    /// Search metadata or the embedded index; results include the route and original byte locators.
    #[allow(
        clippy::too_many_arguments,
        reason = "Keyword arguments mirror the CLI search filters"
    )]
    #[pyo3(signature = (query, *, mode="auto", top_k=10, prefix=None, extension=None, min_size=None, max_size=None, allow_fallback=false, model=None))]
    fn search<'py>(
        &self,
        py: Python<'py>,
        query: String,
        mode: &str,
        top_k: usize,
        prefix: Option<String>,
        extension: Option<String>,
        min_size: Option<u64>,
        max_size: Option<u64>,
        allow_fallback: bool,
        model: Option<&str>,
    ) -> PyResult<Bound<'py, PyDict>> {
        let session = self.session()?;
        let request = SearchRequest {
            query,
            mode: serde_json::from_value(serde_json::Value::String(mode.to_owned()))
                .map_err(|_| PyValueError::new_err("unknown search mode"))?,
            top_k,
            filters: Filters {
                prefix,
                extension,
                min_size,
                max_size,
            },
            allow_fallback,
        };
        let response = py
            .detach(|| session.search(&request, model))
            .map_err(py_error)?;
        let result = pythonize::pythonize(py, &response)?.cast_into::<PyDict>()?;
        result.set_item("schema_version", 1)?;
        Ok(result)
    }
}

/// Open a local .aiarc file for verified, read-only access.
#[pyfunction]
fn open(py: Python<'_>, path: PathBuf) -> PyResult<Archive> {
    let reader = py
        .detach(|| ArchiveReader::open(LocalFile::open(&path)?))
        .map_err(py_error)?;
    Ok(Archive {
        session: Mutex::new(Some(Arc::new(Session {
            reader,
            index: Mutex::new(None),
        }))),
    })
}

#[pymodule]
fn intelligent_archive(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Archive>()?;
    module.add_function(wrap_pyfunction!(open, module)?)?;
    Ok(())
}
