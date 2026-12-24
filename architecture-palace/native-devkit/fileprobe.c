/* fileprobe: bounded read-only checksum for an explicitly selected fixture. */
#ifndef _WIN32
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#endif

#include <stdint.h>
#include <inttypes.h>
#include <stddef.h>
#include <stdio.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>
#else
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

#define PROBE_LIMIT UINT32_C(1048576)
#define FNV_OFFSET UINT32_C(2166136261)
#define FNV_PRIME UINT32_C(16777619)
enum { OK = 0, USAGE = 2, IO_ERROR = 3, TOO_LARGE = 4 };

typedef struct {
    uint32_t bytes;
    uint32_t checksum;
} Probe;

static int accept_chunk(Probe *state, const unsigned char *data, size_t count) {
    size_t i;
    if (count > (size_t)(PROBE_LIMIT - state->bytes)) {
        return TOO_LARGE;
    }
    for (i = 0; i < count; ++i) {
        /* Unsigned 32-bit multiplication wraps intentionally (FNV-1a). */
        state->checksum = (state->checksum ^ (uint32_t)data[i]) * FNV_PRIME;
    }
    state->bytes += (uint32_t)count;
    return OK;
}

static size_t read_request(const Probe *state, size_t capacity) {
    /* At most limit+1 bytes read, including the oversize sentinel byte. */
    size_t remaining = (size_t)(PROBE_LIMIT - state->bytes) + 1U;
    return remaining < capacity ? remaining : capacity;
}

#ifdef _WIN32
static int sep(wchar_t c) { return c == L'\\' || c == L'/'; }
static wchar_t upper_ascii(wchar_t c) {
    return c >= L'a' && c <= L'z' ? (wchar_t)(c - L'a' + L'A') : c;
}

static int equals_ascii(const wchar_t *part, size_t n, const wchar_t *name) {
    size_t i;
    if (n != wcslen(name)) return 0;
    for (i = 0; i < n; ++i) {
        if (upper_ascii(part[i]) != name[i]) return 0;
    }
    return 1;
}

static int forbidden_part(const wchar_t *part, size_t n) {
    size_t base = 0;
    wchar_t d;
    if (!n) return 1;
    if ((n == 1 && part[0] == L'.') ||
        (n == 2 && part[0] == L'.' && part[1] == L'.')) {
        return 0;
    }
    if (part[n - 1] == L'.' || part[n - 1] == L' ') return 1;
    while (base < n && part[base] != L'.') ++base;
    while (base && part[base - 1] == L' ') --base;
    if (equals_ascii(part, base, L"CON") ||
        equals_ascii(part, base, L"PRN") ||
        equals_ascii(part, base, L"AUX") ||
        equals_ascii(part, base, L"NUL") ||
        equals_ascii(part, base, L"CONIN$") ||
        equals_ascii(part, base, L"CONOUT$")) return 1;
    if (base != 4) return 0;
    d = part[3];
    return (equals_ascii(part, 3, L"COM") || equals_ascii(part, 3, L"LPT")) &&
           ((d >= L'0' && d <= L'9') || d == 0x00b9 ||
            d == 0x00b2 || d == 0x00b3);
}

/* Deliberately excludes UNC, device namespaces, drive-relative paths and ADS. */
static int ordinary_path(const wchar_t *path) {
    size_t start = 0, i = 0;
    if (!path || !path[0] || sep(path[0])) return 0;
    if (path[1] == L':') {
        wchar_t drive = upper_ascii(path[0]);
        if (drive < L'A' || drive > L'Z' || !sep(path[2])) return 0;
        start = i = 3;
    }
    for (;;) {
        wchar_t c = path[i];
        if (!c || sep(c)) {
            if (forbidden_part(path + start, i - start)) return 0;
            if (!c) return 1;
            start = i + 1;
        } else if (c < 32 || c == L':' || c == L'<' || c == L'>' ||
                   c == L'"' || c == L'|' || c == L'?' || c == L'*') {
            return 0;
        }
        ++i;
    }
}

static int probe_file(const wchar_t *path, Probe *state) {
    HANDLE handle;
    BY_HANDLE_FILE_INFORMATION info;
    LARGE_INTEGER size;
    unsigned char buffer[4096];
    int result = IO_ERROR;
    if (!ordinary_path(path)) return IO_ERROR;
    handle = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                         OPEN_EXISTING,
                         FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN,
                         NULL);
    if (handle == INVALID_HANDLE_VALUE) return IO_ERROR;
    if (GetFileType(handle) != FILE_TYPE_DISK ||
        !GetFileInformationByHandle(handle, &info) ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) ||
        !GetFileSizeEx(handle, &size) || size.QuadPart < 0) goto done;
    if ((uint64_t)size.QuadPart > (uint64_t)PROBE_LIMIT) {
        result = TOO_LARGE;
        goto done;
    }
    for (;;) {
        DWORD got = 0;
        DWORD request = (DWORD)read_request(state, sizeof buffer);
        if (!ReadFile(handle, buffer, request, &got, NULL)) {
            result = IO_ERROR;
            break;
        }
        if (!got) {
            result = OK;
            break;
        }
        result = accept_chunk(state, buffer, (size_t)got);
        if (result != OK) break;
    }
done:
    if (!CloseHandle(handle) && result == OK) result = IO_ERROR;
    return result;
}

#else
static int probe_file(const char *path, Probe *state) {
    int fd;
    struct stat prior, status;
    unsigned char buffer[4096];
    int result = IO_ERROR;
    if (!path || !path[0]) return IO_ERROR;
    /* Reject ordinary devices/FIFOs before open; check the opened object too. */
    if (lstat(path, &prior) != 0 || !S_ISREG(prior.st_mode)) return IO_ERROR;
    fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return IO_ERROR;
    if (fstat(fd, &status) != 0 || !S_ISREG(status.st_mode) ||
        prior.st_dev != status.st_dev || prior.st_ino != status.st_ino ||
        status.st_size < 0) goto done;
    if ((uintmax_t)status.st_size > (uintmax_t)PROBE_LIMIT) {
        result = TOO_LARGE;
        goto done;
    }
    for (;;) {
        ssize_t got = read(fd, buffer, read_request(state, sizeof buffer));
        if (got < 0) {
            /* Fail instead of an unbounded retry on interrupted I/O. */
            result = IO_ERROR;
            break;
        }
        if (!got) {
            result = OK;
            break;
        }
        result = accept_chunk(state, buffer, (size_t)got);
        if (result != OK) break;
    }
done:
    if (close(fd) != 0 && result == OK) result = IO_ERROR;
    return result;
}
#endif

#ifdef _WIN32
int wmain(int argc, wchar_t **argv)
#else
int main(int argc, char **argv)
#endif
{
    Probe state = {0, FNV_OFFSET};
    int result;
    if (argc != 2) {
        fputs("usage: fileprobe FIXTURE_FILE\n", stderr);
        return USAGE;
    }
    result = probe_file(argv[1], &state);
    if (result == TOO_LARGE) {
        fputs("fileprobe: fixture exceeds 1048576 bytes\n", stderr);
        return result;
    }
    if (result != OK) {
        fputs("fileprobe: cannot read a regular local fixture\n", stderr);
        return result;
    }
    if (printf("bytes=%" PRIu32 "\nfnv1a32=%08" PRIx32 "\n",
               state.bytes, state.checksum) < 0 || fflush(stdout) == EOF) {
        fputs("fileprobe: output error\n", stderr);
        return IO_ERROR;
    }
    return OK;
}
