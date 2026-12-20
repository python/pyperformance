"""
Benchmark reading and writing a whole file in a single call.
"""

import os
import pathlib
import random
import tempfile

import pyperf


SIZES = {
    "4KiB": 4 * 1024,
    "1MiB": 1024 * 1024,
}


def make_text(size):
    line = "0123456789abcdef" * 4
    return (line[:-1] + "\n") * (size // len(line))


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def write_bytes(path, data):
    with open(path, "wb") as f:
        f.write(data)


def read_text(path):
    return path.read_text(encoding="utf-8")


def write_text(path, text):
    path.write_text(text, encoding="utf-8")


def drop_page_cache(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    finally:
        os.close(fd)


def remove_file(path):
    path.unlink(missing_ok=True)


def bench_with_reset(loops, reset, func, path, *args):
    # reset(path) has to run before every call, outside the timed region.
    elapsed = 0
    for _ in range(loops):
        reset(path)
        t0 = pyperf.perf_counter()
        func(path, *args)
        elapsed += pyperf.perf_counter() - t0
    return elapsed


def add_benchmarks(runner, tmp_path, size_name, size):
    prefix = "io_whole_file"
    data = random.randbytes(size)
    text = make_text(size)

    path = tmp_path / f"read_{size_name}.bin"
    with open(path, "wb") as f:
        f.write(data)
        # Only clean pages can be dropped from the page cache.
        os.fsync(f.fileno())
    runner.bench_func(f"{prefix}_read_bytes_{size_name}", read_bytes, path)

    # Wait for the storage device on every read. Not on macOS and Windows.
    if hasattr(os, "posix_fadvise"):
        runner.bench_time_func(
            f"{prefix}_read_bytes_uncached_{size_name}",
            bench_with_reset, drop_page_cache, read_bytes, path,
        )

    path = tmp_path / f"read_{size_name}.txt"
    write_text(path, text)
    runner.bench_func(f"{prefix}_read_text_{size_name}", read_text, path)

    # Always write a new file: truncating an existing one can make the
    # filesystem write it to disk on close (ext4 auto_da_alloc).
    path = tmp_path / "write"
    runner.bench_time_func(
        f"{prefix}_write_bytes_{size_name}",
        bench_with_reset, remove_file, write_bytes, path, data,
    )
    runner.bench_time_func(
        f"{prefix}_write_text_{size_name}",
        bench_with_reset, remove_file, write_text, path, text,
    )


if __name__ == "__main__":
    runner = pyperf.Runner()
    runner.metadata["description"] = (
        "Read and write a whole file in a single call"
    )

    # glibc raises its mmap and trim thresholds when this is freed. Otherwise
    # the 1 MiB buffers can go back to the kernel on every call.
    bytes(8 * 1024 * 1024)

    with tempfile.TemporaryDirectory() as tmp_dir:
        for size_name, size in SIZES.items():
            add_benchmarks(runner, pathlib.Path(tmp_dir), size_name, size)
