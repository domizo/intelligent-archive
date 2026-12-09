//! Opt-in local search for frames that resemble a query image.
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
        "AVFoundation and Apple Vision require macOS",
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
        Coverage, IndexLimits, IndexedFile, MAX_QUERIES, OriginalRef, TOP, build_index,
        check_deadline, open_archive,
    };
    use aiarc_core::{Error, FileRecord, Result};
    use serde::Serialize;
    use serde_json::json;
    use std::ffi::{CString, c_char, c_void};
    use std::io::{self, Write};
    use std::os::unix::ffi::OsStrExt;
    use std::path::{Path, PathBuf};
    use std::ptr::{self, NonNull};
    use std::time::{Duration, Instant};

    const SAMPLE_INTERVAL_MS: usize = 1_000;
    const MAX_DURATION_MS: i64 = 30_000;
    const MAX_FRAMES: usize = 120;
    const VIDEO_LIMITS: IndexLimits = IndexLimits {
        extensions: &["mp4", "mov"],
        file_bytes: 16 << 20,
        index_bytes: 64 << 20,
        candidates: 8,
    };

    unsafe extern "C" {
        fn ia_probe_video_open(
            path: *const c_char,
            out: *mut *mut c_void,
            duration_ms: *mut i64,
        ) -> i32;
        fn ia_probe_video_feature(
            handle: *mut c_void,
            requested_ms: i64,
            feature: *mut *mut c_void,
            elements: *mut u32,
            actual_ms: *mut i64,
        ) -> i32;
        fn ia_probe_video_release(handle: *mut c_void);
    }

    fn video_status(status: i32) -> Result<()> {
        match status {
            0 => Ok(()),
            1 => Err(Error::Invalid(
                "unsupported H.264 video or unreadable frame",
            )),
            2 => Err(Error::Limit("video dimensions, duration or decoding time")),
            _ => Err(Error::Unsupported(
                "AVFoundation or Apple Vision unavailable",
            )),
        }
    }

    struct Video {
        handle: NonNull<c_void>,
        duration_ms: i64,
    }

    impl Video {
        fn open(path: &Path) -> Result<Self> {
            let path = CString::new(path.as_os_str().as_bytes())
                .map_err(|_| Error::Policy("invalid video staging path"))?;
            let mut handle = ptr::null_mut();
            let mut duration_ms = 0;
            // The temporary path stays valid throughout the call. The returned handle is retained.
            video_status(unsafe {
                ia_probe_video_open(path.as_ptr(), &mut handle, &mut duration_ms)
            })?;
            let handle = NonNull::new(handle).ok_or(Error::Invalid("missing video handle"))?;
            let video = Self {
                handle,
                duration_ms,
            };
            if !(1..=MAX_DURATION_MS).contains(&duration_ms) {
                return Err(Error::Limit("video duration"));
            }
            Ok(video)
        }

        fn frame(&self, requested_ms: i64) -> Result<Frame> {
            let mut observation = ptr::null_mut();
            let mut elements = 0;
            let mut actual_ms = -1;
            // The source and generator are held by self for the duration of this call.
            video_status(unsafe {
                ia_probe_video_feature(
                    self.handle.as_ptr(),
                    requested_ms,
                    &mut observation,
                    &mut elements,
                    &mut actual_ms,
                )
            })?;
            // The successful native call transfers one retained observation.
            let feature = unsafe { Feature::from_retained(observation, elements)? };
            if !(0..self.duration_ms).contains(&actual_ms) {
                return Err(Error::Invalid("video frame timestamp"));
            }
            Ok(Frame {
                requested_ms,
                actual_ms,
                feature,
            })
        }
    }

    impl Drop for Video {
        fn drop(&mut self) {
            unsafe { ia_probe_video_release(self.handle.as_ptr()) }
        }
    }

    struct Frame {
        requested_ms: i64,
        actual_ms: i64,
        feature: Feature,
    }

    struct Clip {
        duration_ms: i64,
        frames: Vec<Frame>,
    }

    fn index_clip(
        record: &FileRecord,
        bytes: &[u8],
        staging: &Path,
        frames_remaining: &mut usize,
        deadline: Instant,
    ) -> Result<Clip> {
        let extension = if record
            .path
            .rsplit_once('.')
            .is_some_and(|(_, ext)| ext.eq_ignore_ascii_case("mov"))
        {
            ".mov"
        } else {
            ".mp4"
        };
        // Native code receives a path created inside a fresh private directory,
        // never a path supplied by the archive.
        let mut staged = tempfile::Builder::new()
            .suffix(extension)
            .tempfile_in(staging)?;
        staged.write_all(bytes)?;
        staged.flush()?;
        let video = Video::open(staged.path())?;
        let timestamps = (0..video.duration_ms).step_by(SAMPLE_INTERVAL_MS);
        let count = timestamps.clone().count();
        if count > *frames_remaining {
            return Err(Error::Limit("video sample budget"));
        }
        // Reserve the whole clip so a failed decode cannot bypass the work budget.
        *frames_remaining -= count;
        let frames = timestamps
            .map(|time| {
                check_deadline(deadline)?;
                video.frame(time)
            })
            .collect::<Result<Vec<_>>>()?;
        check_deadline(deadline)?;
        Ok(Clip {
            duration_ms: video.duration_ms,
            frames,
        })
    }

    #[derive(Serialize)]
    struct ReportCoverage {
        #[serde(flatten)]
        videos: Coverage,
        frames: usize,
    }

    #[derive(Serialize)]
    struct Hit<'a> {
        #[serde(flatten)]
        original: OriginalRef<'a>,
        requested_ms: i64,
        actual_ms: i64,
        distance: f32,
    }

    #[derive(Serialize)]
    struct Query<'a> {
        query: String,
        query_ms: f64,
        results: Vec<Hit<'a>>,
    }

    fn query<'a>(
        clips: &[IndexedFile<'a, Clip>],
        path: &Path,
        deadline: Instant,
    ) -> Result<Query<'a>> {
        let start = Instant::now();
        check_deadline(deadline)?;
        let image = Feature::load_query(path)?;
        let mut ranked = clips
            .iter()
            .flat_map(|clip| {
                clip.value
                    .frames
                    .iter()
                    .map(move |frame| (clip.file, frame))
            })
            .map(|(file, frame)| Ok((file, frame, image.distance(&frame.feature)?)))
            .collect::<Result<Vec<_>>>()?;
        check_deadline(deadline)?;
        ranked.sort_by(|(a, frame_a, distance_a), (b, frame_b, distance_b)| {
            distance_a
                .total_cmp(distance_b)
                .then(a.id.cmp(&b.id))
                .then(frame_a.actual_ms.cmp(&frame_b.actual_ms))
                .then(frame_a.requested_ms.cmp(&frame_b.requested_ms))
        });
        let results = ranked
            .into_iter()
            .take(TOP)
            .map(|(file, frame, distance)| {
                Ok(Hit {
                    original: OriginalRef::new(file)?,
                    requested_ms: frame.requested_ms,
                    actual_ms: frame.actual_ms,
                    distance,
                })
            })
            .collect::<Result<Vec<_>>>()?;
        let basename = path
            .file_name()
            .ok_or(Error::Policy("query image filename"))?;
        Ok(Query {
            query: basename.to_string_lossy().into_owned(),
            query_ms: start.elapsed().as_secs_f64() * 1000.0,
            results,
        })
    }

    pub(crate) fn run() -> Result<()> {
        let mut arguments = std::env::args_os().skip(1).map(PathBuf::from);
        let archive = arguments.next().ok_or(Error::Policy(
            "usage: phase5_video_search ARCHIVE QUERY_IMAGE [QUERY_IMAGE ...]",
        ))?;
        let queries: Vec<_> = arguments.take(MAX_QUERIES + 1).collect();
        if !(1..=MAX_QUERIES).contains(&queries.len()) {
            return Err(Error::Policy("provide 1 to 32 query images"));
        }
        let start = Instant::now();
        let deadline = start + Duration::from_secs(60);
        let reader = open_archive(&archive)?;
        let staging = tempfile::Builder::new().prefix("aiarc-video-").tempdir()?;
        let mut frame_budget = MAX_FRAMES;
        let (clips, coverage) = build_index(&reader, VIDEO_LIMITS, deadline, |file, bytes| {
            index_clip(file, bytes, staging.path(), &mut frame_budget, deadline).map(Some)
        })?;
        let first = clips
            .first()
            .and_then(|clip| clip.value.frames.first())
            .ok_or(Error::Unsupported("no suitable archived H.264 video"))?;
        let index_ms = start.elapsed().as_secs_f64() * 1000.0;
        let queries = queries
            .iter()
            .map(|image| query(&clips, image, deadline))
            .collect::<Result<Vec<_>>>()?;
        let coverage = ReportCoverage {
            videos: coverage,
            frames: clips.iter().map(|clip| clip.value.frames.len()).sum(),
        };
        let videos: Vec<_> = clips
            .iter()
            .map(|clip| {
                json!({
                    "file_id": clip.file.id,
                    "path": clip.file.path,
                    "duration_ms": clip.value.duration_ms,
                    "frames": clip.value.frames.len(),
                })
            })
            .collect();
        reader.check_identity()?;
        // Each staged file normally leaves scope before this point.
        staging.close()?;
        let response = json!({
            "schema_version": 1,
            "model": {
                "id": "apple-vision-feature-print",
                "revision": 2,
                "elements": first.feature.elements,
                "preprocessing": "avfoundation-thumbnail-512-orientation;vision-scale-fit",
            },
            "sample_interval_ms": SAMPLE_INTERVAL_MS,
            "coverage": coverage,
            "videos": videos,
            "index_ms": index_ms,
            "queries": queries,
        });
        let mut out = io::stdout().lock();
        serde_json::to_writer_pretty(&mut out, &response).map_err(io::Error::other)?;
        Ok(writeln!(out)?)
    }
}
