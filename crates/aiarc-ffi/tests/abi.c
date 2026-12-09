/* Compile as C11 and link against the same static library the app links. */
#include "../include/aiarc.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static IaText text(const char *s) {
    return (IaText){(const uint8_t *)s, strlen(s)};
}
static void expect(IaResult r, int code, const char *fragment) {
    if (r.code != code) {
        fprintf(stderr, "expected %d, received %d: %.*s\n", code, r.code, (int)r.len, r.ptr);
        exit(1);
    }
    char *copy = calloc(r.len + 1, 1);
    assert(copy != NULL);
    memcpy(copy, r.ptr, r.len);
    if (fragment) { assert(strstr(copy, fragment) != NULL); }
    free(copy);
    ia_result_free(r);
}
int main(int argc, char **argv) {
    assert(argc == 2);
    IaJob *j = ia_job_new();
    assert(j);
    IaArchive *reader = NULL;
    expect(ia_open(text(argv[1]), j, &reader), 0, "\"Basic\"");
    assert(reader);
    expect(ia_page(reader, j, text(""), 0, 1), 0, "\"entries\"");
    expect(ia_page(reader, j, text(""), 0, 201), 2, NULL);
    const uint8_t invalid_utf8 = 0xff;
    expect(ia_page(reader, j, (IaText){&invalid_utf8, 1}, 0, 1), 2, NULL);
    expect(ia_preview(reader, j, 0), 0, "null");
    expect(ia_quicklook(text(argv[1]), j), 0, "\"dataBytesRead\":0");
    expect(ia_extract(reader, text("[]"), text("ignored"), j), 2, NULL);
    ia_job_cancel(j);
    expect(ia_page(reader, j, text(""), 0, 1), 8, NULL);
    IaArchive *failed = NULL;
    expect(ia_open(text(argv[1]), j, &failed), 8, NULL);
    assert(failed == NULL);
    ia_archive_free(reader);
    ia_job_free(j);
    puts("C ABI ownership, errors, bounds, cancellation, Basic overview and zero DATA on Quick Look passed");
}
