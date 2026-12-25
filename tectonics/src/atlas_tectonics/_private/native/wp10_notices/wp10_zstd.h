#ifndef WP10_ZSTD_H
#define WP10_ZSTD_H

#include <stddef.h>
#include <stdint.h>

#ifdef _WIN32
#define WP10_API __declspec(dllexport)
#else
#define WP10_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* ABI 1: a single zstd frame, <= 64 KiB typed bytes, full trained dictionary
 * <= 64 KiB. All codec objects and buffers live in the caller's aligned arena.
 * No context is retained, no worker is spawned, and no native heap is used by
 * these entry points. The caller separately charges inputs, returned copies,
 * arena alignment, and the build-audited C stack allowance. */
WP10_API unsigned wp10_zstd_abi_version(void);
WP10_API unsigned wp10_zstd_library_version(void);
WP10_API const char *wp10_zstd_status_name(int status);
WP10_API int wp10_zstd_plan_encode(size_t n, unsigned width, unsigned filter,
    int level, const void *dict, size_t dict_n, size_t *arena_n, size_t *out_cap);
WP10_API int wp10_zstd_inspect_decode(const void *src, size_t src_n,
    size_t expected_n, unsigned width, unsigned filter,
    const void *dict, size_t dict_n, size_t *arena_n);
WP10_API int wp10_zstd_encode(void *arena, size_t arena_n,
    const void *src, size_t src_n, unsigned width, unsigned filter, int level,
    const void *dict, size_t dict_n, const void **out, size_t *out_n);
WP10_API int wp10_zstd_decode(void *arena, size_t arena_n,
    const void *src, size_t src_n, size_t expected_n,
    unsigned width, unsigned filter, const void *dict, size_t dict_n,
    const void **out, size_t *out_n);
/* Filters: 0 none; 1 byte planes; 2 little-bit-order bit planes.
 * src/dst must be distinct n-byte caller-owned buffers. */
WP10_API int wp10_zstd_transform(const void *src, void *dst, size_t n,
    unsigned width, unsigned filter, unsigned inverse);

#ifdef __cplusplus
}
#endif
#endif
