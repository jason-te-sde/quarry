# quarry

[![CI](https://github.com/jason-te-sde/quarry/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jason-te-sde/quarry/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

quarry is a vectorized SQL query engine in C++20 over Apache Arrow and Parquet. It plans `SELECT`
queries with a rule-based and cost-based optimizer and runs them on Arrow column batches with its own
kernels, hash joins and hash aggregation. Every result in its tests is checked against DuckDB.

quarry runs one query at a time on one thread, and covers a focused subset of SQL: inner joins,
filters, grouping, the common aggregates, `ORDER BY` and `LIMIT` ([SQL dialect](docs/sql.md),
[scope](docs/design/0007-scope.md)).

## Features

- Parquet scans with column pruning and row-group pruning on min/max statistics.
- Optimizer rules for constant folding, filter pushdown, join ordering and build-side choice. Each
  rule can be switched off with `--disable-rule`.
- Vectorized execution on Arrow arrays with selection vectors, using its own kernels and no
  `arrow::compute`.
- Hash joins and hash aggregations that spill to disk under `--memory-limit` and return the same
  answer.
- DECIMAL arithmetic that follows DuckDB's type rules digit for digit.
- `--explain` and `--explain-analyze`, which print the plan and each operator's rows, batches, time
  and peak state.
- A differential tester that runs random queries on quarry and DuckDB and compares the results.

## Quick start

Requirements: a C++20 compiler (GCC 14, Clang 18 or Apple Clang), CMake 4.4.3
(`uv tool install cmake==4.4.3`), Ninja and [uv](https://docs.astral.sh/uv/).

Build Arrow and Parquet once, from the pinned source release, into `~/.local/opt`. This takes a
while. Arrow and quarry must be built by the same compiler, and on Ubuntu 24.04 the default `c++` is
too old:

```sh
export CC=gcc-14 CXX=g++-14   # or: export CC=clang-18 CXX=clang++-18
```

```sh
scripts/build_arrow.sh
```

Build quarry:

<!-- run -->
```sh
cmake --preset release
cmake --build --preset release
```

Run TPC-H-derived queries on the scale factor 0.01 data in the repository. The last one runs Q5
under a tiny memory limit, so its joins spill:

<!-- run -->
```sh
build/release/tools/quarry schema tests/data/pruning/events.parquet
build/release/tools/quarry query --data tests/data/tpch-sf0.01 -f tests/tpch/queries/q1.sql
build/release/tools/quarry query --data tests/data/tpch-sf0.01 -f tests/tpch/queries/q3.sql --explain-analyze
build/release/tools/quarry query --data tests/data/tpch-sf0.01 -f tests/tpch/queries/q5.sql --memory-limit 64KiB --explain-analyze
```

Compare quarry with DuckDB on a range of random seeds:

<!-- run -->
```sh
uv run --locked tests/differential/run.py --quarry build/release/tools/quarry --seeds 0:20
```

`quarry query --help` lists the options: output format, `--explain`, `--explain-analyze`,
`--memory-limit`, `--batch-size`, `--disable-rule` and `--timeout`. The library is one class,
`quarry::Engine` ([include/quarry/engine.h](include/quarry/engine.h)). To use it, add this repository
with `add_subdirectory` and link the `quarry_engine` target, as `tools/` does. The full test suite is
`ctest --preset release`.

## Performance

quarry on one thread against DuckDB 2.0.1 on one thread and on all 8 threads, on TPC-H-derived
Parquet data at scale factor 1, on an Apple M2. The data and queries are derived from TPC-H; these
are not TPC-H benchmark results.

<!-- bench:main -->
| Query | quarry, 1 thread | DuckDB, threads=1 | DuckDB, default (8 threads) | quarry / DuckDB (threads=1) |
|---|---|---|---|---|
| Q1 | 608.3 (603.3-611.5) | 141.0 (140.7-179.7) | 33.3 (33.2-34.4) | 4.31 |
| Q3 | 321.3 (318.8-321.4) | 90.0 (89.6-90.1) | 27.9 (27.7-29.4) | 3.57 |
| Q5 | 590.5 (575.0-610.3) | 93.9 (93.4-94.9) | 29.7 (29.5-30.1) | 6.29 |
| Q6 | 342.4 (342.0-356.3) | 56.6 (55.7-58.6) | 15.8 (15.5-16.0) | 6.05 |

A ratio above 1.00 means quarry is slower than single-threaded DuckDB.

Source: `bench/results/main-20261121T163719Z.json` (commit `2676a9805ba8`, 2026-11-21T16:37:19Z); times are milliseconds, median (min-max) of 5 runs after 1 warm-up.
The 1-minute load average stayed at or below 1.5 before every run of every measured cell.
<!-- /bench:main -->

A fix to the join-size estimate took Q5 from <!-- n:before.main.q5.quarry -->4,730<!-- /n --> ms to <!-- n:main.q5.quarry -->590.5<!-- /n --> ms and its peak memory from
<!-- n:before.main.q5.rss -->6,288<!-- /n --> MiB to <!-- n:main.q5.rss -->125<!-- /n --> MiB.

[docs/benchmarks.md](docs/benchmarks.md) has the protocol, peak memory, the ablations, the cost of
spilling and a second run on Linux x86. [docs/where-time-goes.md](docs/where-time-goes.md) explains
each gap to DuckDB from operator timings and a sampling profile.

## Documentation

- [Architecture](docs/architecture.md): the pipeline and one query traced through every layer.
- [SQL dialect](docs/sql.md): types, grammar and what is refused.
- [Design records](docs/design): vectorization, pull-based batches, the Arrow boundary, decimals, the
  optimizer, memory and spilling, scope.
- [Operations](docs/operations.md): memory limits, timeouts, spill files and error messages.
- [Testing](docs/testing.md): the test layers, the differential test and the injected-defect matrix.
- [Benchmarks](docs/benchmarks.md) and [where the time goes](docs/where-time-goes.md).
- [Contributing](CONTRIBUTING.md), [Security](SECURITY.md), [Changelog](CHANGELOG.md),
  [Releasing](RELEASING.md).

## Limitations

- One thread and one query at a time per `Engine`.
- No outer joins, subqueries, window functions, set operators, `DISTINCT`, `LIKE`, `CASE` or division.
- Only joins and aggregations spill. A sort that does not fit the memory limit fails with an error.
- The optimizer knows only row counts and per-row-group min/max. On Q5 its join order is slower than
  the order the query is written in.
- No install step or exported CMake package; use `add_subdirectory`.

## License

MIT. See [LICENSE](LICENSE).
