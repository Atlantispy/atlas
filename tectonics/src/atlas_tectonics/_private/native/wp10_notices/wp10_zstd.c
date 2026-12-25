/* Pinned zstd sources are compiled INTO this DLL. Never link its experimental
 * static APIs against a separate dynamic zstd library. See wp10_zstd.h. */
#define ZSTD_STATIC_LINKING_ONLY
#include "zstd.h"
#include "zstd_errors.h"
#include "wp10_zstd.h"
#include <string.h>

#if ZSTD_VERSION_NUMBER != 10507
#error WP10 ABI 1 requires the reviewed zstd 1.5.7 source
#endif
#ifdef ZSTD_MULTITHREAD
#error WP10 codec must be built without ZSTD_MULTITHREAD
#endif

#define MAX_CHUNK ((size_t)65536)
#define MAX_DICT ((size_t)65536)
#define MAX_ARENA ((size_t)8 * 1024 * 1024)
#define BAD_ARGUMENT 1
#define BAD_WORKSPACE 2
#define BAD_FRAME 3
#define BAD_DICTIONARY 4
#define ZSTD_STATUS_BASE 1000

typedef struct {
    size_t context, dictionary, scratch, output, total;
    ZSTD_compressionParameters params;
} Plan;

static size_t align8(size_t n) { return (n + 7) & ~(size_t)7; }
static int zerror(size_t n) {
    return ZSTD_isError(n) ? ZSTD_STATUS_BASE + (int)ZSTD_getErrorCode(n) : 0;
}
static int dimensions(size_t n, unsigned width, unsigned filter) {
    return n && n <= MAX_CHUNK && (width == 1 || width == 2 || width == 4 || width == 8)
        && n % width == 0 && filter <= 2;
}
static int dictionary_ok(const void *dict, size_t n) {
    if (!n) return dict == NULL;
    return dict && n >= 256 && n <= MAX_DICT && ZSTD_getDictID_fromDict(dict, n) != 0;
}
static int finish_plan(Plan *p) {
    /* Each part is individually bounded before arithmetic. */
    if (p->context > MAX_ARENA || p->dictionary > MAX_ARENA ||
        p->scratch > MAX_ARENA || p->output > MAX_ARENA) return BAD_WORKSPACE;
    p->total = align8(p->context) + align8(p->dictionary)
        + align8(p->scratch) + align8(p->output);
    return p->total <= MAX_ARENA ? 0 : BAD_WORKSPACE;
}
static int encode_plan(size_t n, unsigned width, unsigned filter, int level,
    const void *dict, size_t dict_n, Plan *p) {
    int status;
    if (!dimensions(n, width, filter) || level < 0 || level > 9) return BAD_ARGUMENT;
    if (!dictionary_ok(dict, dict_n)) return BAD_DICTIONARY;
    memset(p, 0, sizeof(*p));
    p->params = ZSTD_getCParams(level, n, dict_n);
    p->context = ZSTD_estimateCCtxSize_usingCParams(p->params);
    if ((status = zerror(p->context))) return status;
    if (dict_n) {
        p->dictionary = ZSTD_estimateCDictSize_advanced(dict_n, p->params, ZSTD_dlm_byRef);
        if ((status = zerror(p->dictionary))) return status;
    }
    p->scratch = filter ? n : 0;
    p->output = ZSTD_compressBound(n);
    if ((status = zerror(p->output))) return status;
    return finish_plan(p);
}
static int decode_plan(size_t n, unsigned width, unsigned filter,
    const void *dict, size_t dict_n, Plan *p) {
    int status;
    if (!dimensions(n, width, filter)) return BAD_ARGUMENT;
    if (!dictionary_ok(dict, dict_n)) return BAD_DICTIONARY;
    memset(p, 0, sizeof(*p));
    p->context = ZSTD_estimateDCtxSize();
    if ((status = zerror(p->context))) return status;
    if (dict_n) {
        p->dictionary = ZSTD_estimateDDictSize(dict_n, ZSTD_dlm_byRef);
        if ((status = zerror(p->dictionary))) return status;
    }
    p->scratch = filter ? n : 0;
    p->output = n;
    return finish_plan(p);
}
static int inspect(const void *src, size_t src_n, size_t expected_n,
    const void *dict, size_t dict_n) {
    ZSTD_frameHeader header;
    size_t result;
    if (!src || !src_n || src_n > MAX_CHUNK + 4096) return BAD_ARGUMENT;
    memset(&header, 0, sizeof(header));
    result = ZSTD_getFrameHeader(&header, src, src_n);
    if (result != 0 || header.frameType != ZSTD_frame ||
        header.frameContentSize != expected_n || !header.checksumFlag ||
        header.windowSize > MAX_CHUNK || header.blockSizeMax > MAX_CHUNK)
        return BAD_FRAME;
    if (header.dictID != (dict_n ? ZSTD_getDictID_fromDict(dict, dict_n) : 0))
        return BAD_DICTIONARY;
    result = ZSTD_findFrameCompressedSize(src, src_n);
    return ZSTD_isError(result) || result != src_n ? BAD_FRAME : 0;
}
static unsigned char *take(unsigned char **cursor, size_t n) {
    unsigned char *result = *cursor;
    *cursor += align8(n);
    return result;
}

unsigned wp10_zstd_abi_version(void) { return 1; }
unsigned wp10_zstd_library_version(void) { return ZSTD_versionNumber(); }
const char *wp10_zstd_status_name(int status) {
    switch (status) {
        case 0: return "success";
        case BAD_ARGUMENT: return "invalid bounded codec argument";
        case BAD_WORKSPACE: return "fixed codec arena is insufficient";
        case BAD_FRAME: return "invalid single checksummed zstd frame";
        case BAD_DICTIONARY: return "invalid or mismatched trained dictionary";
        default:
            return status >= ZSTD_STATUS_BASE
                ? ZSTD_getErrorString((ZSTD_ErrorCode)(status - ZSTD_STATUS_BASE))
                : "unknown codec error";
    }
}
int wp10_zstd_plan_encode(size_t n, unsigned width, unsigned filter, int level,
    const void *dict, size_t dict_n, size_t *arena_n, size_t *out_cap) {
    Plan p;
    int status;
    if (!arena_n || !out_cap) return BAD_ARGUMENT;
    *arena_n = *out_cap = 0;
    status = encode_plan(n, width, filter, level, dict, dict_n, &p);
    if (status) return status;
    *arena_n = p.total;
    *out_cap = p.output;
    return 0;
}
int wp10_zstd_inspect_decode(const void *src, size_t src_n, size_t expected_n,
    unsigned width, unsigned filter, const void *dict, size_t dict_n, size_t *arena_n) {
    Plan p;
    int status;
    if (!arena_n) return BAD_ARGUMENT;
    *arena_n = 0;
    status = decode_plan(expected_n, width, filter, dict, dict_n, &p);
    if (!status) status = inspect(src, src_n, expected_n, dict, dict_n);
    if (status) return status;
    *arena_n = p.total;
    return 0;
}

int wp10_zstd_transform(const void *source, void *destination, size_t n,
    unsigned width, unsigned filter, unsigned inverse) {
    const unsigned char *src = (const unsigned char *)source;
    unsigned char *dst = (unsigned char *)destination;
    size_t count, i, j, b, bit;
    uintptr_t sp = (uintptr_t)source, dp = (uintptr_t)destination;
    if (!dimensions(n, width, filter) || !src || !dst || inverse > 1 ||
        (sp <= dp ? dp - sp < n : sp - dp < n)) return BAD_ARGUMENT;
    count = n / width;
    if (!filter) { memcpy(dst, src, n); return 0; }
    if (filter == 1) {
        for (j = 0; j < width; j++) for (i = 0; i < count; i++) {
            if (inverse) dst[i * width + j] = src[j * count + i];
            else dst[j * count + i] = src[i * width + j];
        }
        return 0;
    }
    memset(dst, 0, n);
    for (j = 0; j < width; j++) for (b = 0; b < 8; b++) for (i = 0; i < count; i++) {
        bit = (j * 8 + b) * count + i;
        if (inverse) dst[i * width + j] |= (unsigned char)(((src[bit >> 3] >> (bit & 7)) & 1u) << b);
        else dst[bit >> 3] |= (unsigned char)(((src[i * width + j] >> b) & 1u) << (bit & 7));
    }
    return 0;
}

int wp10_zstd_encode(void *arena, size_t arena_n, const void *src, size_t src_n,
    unsigned width, unsigned filter, int level, const void *dict, size_t dict_n,
    const void **out, size_t *out_n) {
    Plan p;
    int status;
    unsigned char *cursor = (unsigned char *)arena;
    unsigned char *c_mem, *d_mem, *scratch, *dst;
    const void *input = src;
    ZSTD_CCtx *ctx;
    const ZSTD_CDict *cdict = NULL;
    size_t result;
    if (!out || !out_n) return BAD_ARGUMENT;
    *out = NULL; *out_n = 0;
    status = encode_plan(src_n, width, filter, level, dict, dict_n, &p);
    if (status) return status;
    if (!src || !arena || ((uintptr_t)arena & 7u) || arena_n < p.total || arena_n > MAX_ARENA)
        return BAD_WORKSPACE;
    c_mem = take(&cursor, p.context); d_mem = take(&cursor, p.dictionary);
    scratch = take(&cursor, p.scratch); dst = take(&cursor, p.output);
    ctx = ZSTD_initStaticCCtx(c_mem, p.context);
    if (!ctx) return BAD_WORKSPACE;
    if (dict_n) {
        cdict = ZSTD_initStaticCDict(d_mem, p.dictionary, dict, dict_n,
            ZSTD_dlm_byRef, ZSTD_dct_fullDict, p.params);
        if (!cdict) return BAD_DICTIONARY;
    }
    if ((status = zerror(ZSTD_CCtx_setCParams(ctx, p.params)))) return status;
    if ((status = zerror(ZSTD_CCtx_setParameter(ctx, ZSTD_c_checksumFlag, 1)))) return status;
    if ((status = zerror(ZSTD_CCtx_setParameter(ctx, ZSTD_c_contentSizeFlag, 1)))) return status;
    if ((status = zerror(ZSTD_CCtx_setParameter(ctx, ZSTD_c_dictIDFlag, 1)))) return status;
    if ((status = zerror(ZSTD_CCtx_refCDict(ctx, cdict)))) return status;
    if (filter) {
        status = wp10_zstd_transform(src, scratch, src_n, width, filter, 0);
        if (status) return status;
        input = scratch;
    }
    result = ZSTD_compress2(ctx, dst, p.output, input, src_n);
    if ((status = zerror(result))) return status;
    *out = dst; *out_n = result;
    return 0;
}
int wp10_zstd_decode(void *arena, size_t arena_n, const void *src, size_t src_n,
    size_t expected_n, unsigned width, unsigned filter, const void *dict, size_t dict_n,
    const void **out, size_t *out_n) {
    Plan p;
    int status;
    unsigned char *cursor = (unsigned char *)arena;
    unsigned char *c_mem, *d_mem, *scratch, *dst, *decoded;
    ZSTD_DCtx *ctx;
    const ZSTD_DDict *ddict = NULL;
    size_t result;
    if (!out || !out_n) return BAD_ARGUMENT;
    *out = NULL; *out_n = 0;
    status = decode_plan(expected_n, width, filter, dict, dict_n, &p);
    if (!status) status = inspect(src, src_n, expected_n, dict, dict_n);
    if (status) return status;
    if (!arena || ((uintptr_t)arena & 7u) || arena_n < p.total || arena_n > MAX_ARENA)
        return BAD_WORKSPACE;
    c_mem = take(&cursor, p.context); d_mem = take(&cursor, p.dictionary);
    scratch = take(&cursor, p.scratch); dst = take(&cursor, p.output);
    ctx = ZSTD_initStaticDCtx(c_mem, p.context);
    if (!ctx) return BAD_WORKSPACE;
    if (dict_n) {
        ddict = ZSTD_initStaticDDict(d_mem, p.dictionary, dict, dict_n,
            ZSTD_dlm_byRef, ZSTD_dct_fullDict);
        if (!ddict) return BAD_DICTIONARY;
    }
    if ((status = zerror(ZSTD_DCtx_refDDict(ctx, ddict)))) return status;
    decoded = filter ? scratch : dst;
    result = ZSTD_decompressDCtx(ctx, decoded, expected_n, src, src_n);
    if ((status = zerror(result))) return status;
    if (result != expected_n) return BAD_FRAME;
    if (filter) {
        status = wp10_zstd_transform(decoded, dst, expected_n, width, filter, 1);
        if (status) return status;
    }
    *out = dst; *out_n = result;
    return 0;
}
