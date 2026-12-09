#ifndef AIARC_H
#define AIARC_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct IaJob IaJob;
typedef struct IaArchive IaArchive;
typedef struct IaQuickLookMedia IaQuickLookMedia;
typedef struct { const uint8_t *ptr; size_t len; } IaText;
typedef struct { uint8_t *ptr; size_t len; int32_t code; } IaResult;
typedef struct { uint64_t completed, total; } IaProgress;

/* ABI v1. IaText is borrowed UTF-8 for this call only (NULL,0 is valid).
   An IaResult owns its bytes. Success (0) holds UTF-8 JSON unless documented
   otherwise. Failure holds a UTF-8
   diagnostic. Free it exactly once with ia_result_free, including on error.
   Error codes are 2 argument, 3 format, 4 unsupported, 5 IO, 6 limit, 7
   policy, 8 cancellation, 9 internal failure. */
IaJob *ia_job_new(void);
/* One job per operation. Cancellation and polling are thread-safe. An operation
   already committing may finish successfully. Retain jobs/readers until all
   calls using them have returned, and free each handle only once. */
void ia_job_cancel(const IaJob *);
IaProgress ia_job_progress(const IaJob *);
void ia_job_free(IaJob *);
void ia_result_free(IaResult);
/* On success, out receives a newly owned read-only handle. The overview JSON
   includes archive_digest, the hex digest of the validated directory.
   Concurrent non-mutating operations on one handle are supported. */
IaResult ia_open(IaText path, const IaJob *, IaArchive **out);
void ia_archive_free(IaArchive *);
IaResult ia_page(const IaArchive *, const IaJob *, IaText query, uint64_t after, size_t limit);
/* file_id==0 chooses a representative preview. Only embedded previews are read. */
IaResult ia_preview(const IaArchive *, const IaJob *, uint64_t file_id);
/* Finder-specific single open, no output paths; payload comes from embedded previews. */
IaResult ia_quicklook(IaText path, const IaJob *);
/* Continue a Quick Look listing using the snapshot's archiveDigest and last
   item ID (or the prior page's nextCursor). Returns up to 48 entries and the
   nextCursor (null at the end). Revalidates bounded metadata without DATA. */
IaResult ia_quicklook_page(IaText path, const IaJob *, IaText archive_digest, uint64_t after);
/* Compatibility entry point from ABI v1. Search entry names using a non-blank
   query (maximum 512 UTF-8 bytes).
   Matches substrings case-insensitively after NFC normalization. Returns up
   to 48 entries, with nextCursor null if there are no further matches. Use
   after=0 to start, or the previous nextCursor and the same query to continue.
   Revalidates bounded metadata without DATA. */
IaResult ia_quicklook_search(IaText path, const IaJob *, IaText archive_digest,
                            IaText query, uint64_t after);
/* A selection from the application or Quick Look listing. Pass the directory
   digest from ia_open or ia_quicklook, and a file ID. Success returns {"size":N} and a newly owned
   read-only media handle.
   The handle retains the cancellation state of the supplied job. Cancel the
   job to stop this selection. The handle serves this file's bytes only. */
IaResult ia_quicklook_media_open(IaText path, const IaJob *, IaText archive_digest,
                                 uint64_t file_id, IaQuickLookMedia **out);
/* One concurrent read per handle. Success holds the exact binary bytes of the
   requested range, at most 1 MiB. Reads outside the selected file fail. */
IaResult ia_quicklook_media_read(const IaQuickLookMedia *, uint64_t offset, size_t length);
void ia_quicklook_media_free(IaQuickLookMedia *);
/* profile: 0 Basic, 1 Preview. Levels: 1, 3, 15. Output must be new. */
IaResult ia_pack(IaText input, IaText output, uint32_t profile, int32_t level, const IaJob *);
/* inputs points to 1–256 initialized IaText values borrowed for this call.
   Multiple items retain their names at the archive root. Output must be new. */
IaResult ia_pack_selection(const IaText *inputs, size_t input_count, IaText output,
                           uint32_t profile, int32_t level, const IaJob *);
/* selection is a JSON array of one or more UTF-8 archive paths. */
IaResult ia_extract(const IaArchive *, IaText selection, IaText output, const IaJob *);
#ifdef __cplusplus
}
#endif
#endif
