# FileProbe 0.1.0

Small native C11 command-line tool that reads one explicitly supplied
local fixture. No network calls, shell execution, writes to the input file,
installation, global configuration, or automatic file discovery.

## Output and limit

Run with exactly one file path:

```text
fileprobe fixtures/foobar.bin
bytes=6
fnv1a32=bf9cf968
```

The example assumes the file contains the six ASCII bytes `foobar` with
no trailing newline. FNV-1a 32-bit is a deterministic **non-cryptographic**
checksum; it must not be used to verify signatures, security, authenticity,
or adversarial integrity. The maximum accepted file size is 1,048,576 bytes
(1 MiB); at most one extra byte is read to detect growth beyond that limit.
The buffer is fixed at 4 KiB.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | success; byte count and checksum on stdout |
| 2 | missing or extra argument |
| 3 | path invalid, missing, non-regular, disallowed, or I/O error |
| 4 | file exceeds the input limit |

Errors are reported to stderr; no successful checksum is emitted if the
input operation fails.

## Scope and limitations

Only select stable, ordinary local regular files which you are authorized
to read. Windows uses a wide-character native path and rejects UNC,
device namespaces, alternate data streams, DOS-device names, drive-relative
paths and final reparse points. POSIX rejects final symbolic links and
non-regular objects and requests nonblocking open. Neither branch is a
sandbox, a directory-confinement mechanism, or a defense against every
concurrent alteration to the filesystem. Use local fixtures only (remote,
mapped, virtual, or malfunctioning filesystems may block in OS I/O).
On POSIX, the last path object is compared before and after open; parent
components may contain symlinks. On Windows, parent directories may contain
junctions. The checksum is for the bytes actually observed, not an atomic
snapshot of a changing file.

## Build and acceptance (when tools are present)

Requires native C compiler supporting C11, CMake 3.20+, and Python 3 for
the acceptance suite. No dependency is downloaded by the build.

```sh
cmake -S . -B build -DBUILD_TESTING=ON
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure --no-tests=error
```

Windows: executable location depends on the selected CMake generator.
For a Visual Studio multi-config build it is normally
`build/Release/fileprobe.exe`; for a single-config build it is
`build/fileprobe.exe`. Native Linux output is normally `build/fileprobe`.
Test fixtures are temporary files inside the build directory (no external
fixture files required).

The suite checks golden checksums and CLI behavior: argument errors, missing
files, directories, empty/ASCII/binary data, Unicode paths, relative paths,
exact and exceeded limits, repeatability, no modifications to fixture bytes,
and OS-specific disallowed objects. The actual CLI is called directly with
explicit argument arrays, no shell. Each invocation has a five-second timeout.

To check only the Python reference vectors without a built executable:

```sh
python -B tests/fileprobe_test.py --reference-only
```

Reference-vector success is **not** executable acceptance.

## Winsetup status

- Preflight on the requested computer: native C/C++ tools and CMake not
  found on PATH or in the surveyed common locations. Python 3.13 available.
- Tests authored first. Python reference-vector run: 3/3 PASS.
- C compilation: **BLOCKED (compiler toolchain unavailable)**.
- Compiled CLI / CTest / Windows and Linux execution: **NOT RUN**.
- No installations attempted. No changes outside this project directory.
