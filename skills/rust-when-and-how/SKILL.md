---
name: rust-when-and-how
description: Decide when a job should be written in Rust instead of Python/JS, and how to build it (PyO3/maturin extension, standalone binary, Tauri backend). Use when code is slow and CPU-bound, when a long-running service leaks or stalls, when you need one binary with no Python install, when touching a Tauri app's Rust backend, or when someone asks "should this be Rust?".
---

# Rust: when and how

Python stays the default for Nymrax: glue, scripts, routing, workflow helpers,
AI calls, data work, prototypes. Rust is for the small part of the code that has to be
fast and safe on every request. The pattern the AI companies use (OpenAI's tiktoken
tokenizer is Rust called from Python, about 20x faster than the pure Python version)
is the pattern here too: keep the Python program, move the hot function to Rust.

## When to use Rust

Use it when at least one of these is true AND you measured it:

1. **CPU-bound hot loop.** A profiler shows one function eating the time (parsing big
   exports, log streams, OCR post-processing, tokenizing, diffing
   large projects, checksum/hash work over many files). Rust usually gives 10-50x on
   pure-Python loops.
2. **Long-running service that must not stall or leak.** Something that runs for weeks
   and handles a request every second (a tag poller, a protocol bridge, a file
   watcher). No garbage-collector pauses, and the compiler stops most memory bugs.
3. **One binary, no runtime.** A tool that has to drop onto a machine with no Python
   (a Raspberry Pi, a small server, a customer laptop, an installer helper). `cargo build --release`
   gives one `.exe` or ELF file.
4. **It already is Rust.** The backend of a Tauri desktop app (`src-tauri`) is Rust.
   Changes there are Rust, full stop.
5. **Untrusted input parsed at speed.** Binary protocols, file formats from the field.
   Rust's bounds checks beat C/C++ for this.

## When NOT to use Rust

- The wait is network, disk, an LLM call or the GPU. Rust won't make the API answer
  faster.
- Scripts, one-offs, glue between tools, workflow code nodes, model adapters.
- ML training and research: stay in Python (PyTorch etc.).
- Anything nobody has profiled yet. Measure first: `python -m cProfile -s cumtime x.py`
  or `py-spy top --pid <pid>`.
- A prototype whose shape is still changing daily. Get it right in Python, then port.

Rule of thumb: if the slow part is under ~200 lines and you can describe its input and
output exactly, port that part. If you can't, it isn't ready.

## How: three shapes

### A. Rust function called from Python (most common)

PyO3 + maturin builds a Python wheel from a Rust crate.

```bash
pip install maturin
maturin new -b pyo3 fastparse   # creates Cargo.toml, src/lib.rs, pyproject.toml
cd fastparse
maturin develop --release       # builds and installs into the active venv
```

```rust
use pyo3::prelude::*;

#[pyfunction]
fn count_tags(text: &str) -> usize {
    text.lines().filter(|l| l.starts_with("TAG ")).count()
}

#[pymodule]
fn fastparse(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(count_tags, m)?)?;
    Ok(())
}
```

Python side: `import fastparse; fastparse.count_tags(text)`. Ship with
`maturin build --release` (wheel in `target/wheels/`).

### B. Standalone binary

```bash
cargo new tagwatch && cd tagwatch
cargo add clap --features derive   # CLI args
cargo add anyhow serde serde_json  # errors + JSON
cargo build --release              # target/release/tagwatch(.exe)
```

Cross-compile for a Pi: `rustup target add aarch64-unknown-linux-gnu` and build with
`cargo build --release --target aarch64-unknown-linux-gnu` (needs a linker; `cargo zigbuild`
is the easy path).

### C. Tauri backend

Work in the app's `src-tauri` folder. Commands are `#[tauri::command]` functions
registered in `main.rs`/`lib.rs`; the web UI calls them with `invoke`. Build through
the app's normal `npm run tauri build` step.

## Port workflow (follow it every time)

1. Write or keep the Python version. It is the reference.
2. Profile. Name the one function that matters and its time share.
3. Freeze its behavior: save real inputs and the Python outputs as test fixtures.
4. Port only that function to Rust (shape A unless there's a reason for B).
5. Run the same fixtures through both and diff the outputs. They must match.
6. Benchmark both on the same input (`python -m timeit` or `hyperfine`). Write the
   numbers down. If it isn't at least ~3x faster, throw the port away.
7. Keep the Python fallback importable for one release (`try: import fastparse`).

## Daily commands

| Command | What it does |
| --- | --- |
| `cargo check` | fast type check, run it constantly |
| `cargo clippy -- -D warnings` | lints; treat warnings as errors |
| `cargo fmt` | formatting |
| `cargo test` | unit tests in `#[cfg(test)]` modules and `tests/` |
| `cargo build --release` | optimized build (debug builds are 10x+ slower, never benchmark them) |
| `cargo add <crate>` | add a dependency |

Useful crates: `anyhow`/`thiserror` (errors), `serde`/`serde_json` (JSON), `clap`
(CLI), `rayon` (parallel loops: `.par_iter()`), `regex`, `tokio` (async network
services), `notify` (file watching), `quick-xml` (XML files).

## Working with the compiler (agents)

The compiler is the reviewer. Read the whole error, it usually names the fix.

- **Borrow errors:** clone first to get it working (`.clone()`, `String` instead of
  `&str`), optimize later only if the profiler says so.
- **Lifetimes:** if you are writing `'a` in a struct, you probably want owned data
  (`String`, `Vec<T>`) instead.
- Don't use `unsafe` and don't `.unwrap()` in library code. Return `Result` and use `?`.
- Keep it one crate, a few files. No workspaces or trait hierarchies unless asked.
## Setup

Installing Rust is an install, so ask the owner first.

- **Windows:** `winget install Rustlang.Rustup` (or download `rustup-init.exe` from rustup.rs),
  then `rustup default stable`. The MSVC toolchain needs Visual Studio Build Tools with
  "Desktop development with C++".
- **macOS / Linux:** `curl https://sh.rustup.rs -sSf | sh -s -- -y`.
- Check: `rustc --version && cargo --version`.
