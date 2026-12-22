# Testing

What tests quarry has, what each layer is there to catch, and what no layer covers. DuckDB, pinned
in `uv.lock`, is the reference engine for everything that compares answers.

## In short

1. **Every result is compared with DuckDB's.** The four queries are checked cell by cell against
   DuckDB's answers on the committed test data ([tests/tpch/tpch_test.cc](../tests/tpch/tpch_test.cc)),
   and so are the SQL tests whose expected results were generated from DuckDB
   ([tests/sql/results.test](../tests/sql/results.test)). A seeded generator of random tables and random
   queries (filters, joins, aggregates, NULLs, extreme values, row groups to prune) runs each query on
   both engines with random engine options and compares the results
   ([tests/differential](../tests/differential), run on every push and, with many more seeds, nightly by
   [nightly.yml](../.github/workflows/nightly.yml)).
2. **The test suite can turn red.** Each of a set of deliberately injected defects (a selection vector
   off by one, NULL treated as false, a decimal rescale one digit short, a hash probe that gives up at
   a collision, a spill that loses its last batch, ...) is compiled in and must make the tests fail;
   a CI job per defect asserts it ([scripts/run-flaws.sh](../scripts/run-flaws.sh), the table in
   [the flaws matrix](#the-flaws-matrix)).
3. **Memory has a limit, and what it covers is measured.** With `--memory-limit`, hash joins and hash
   aggregations that do not fit spill to disk and return the same answer; a sort that does not fit
   stops with an error that says what it needed. The hash tables' storage (key index, key arena,
   aggregate states, join chains) is allocated from the query's memory pool, and a table pays for a
   growth before it allocates it. The pool the operators allocate from stays within the limit plus a margin of 256 KiB <!-- const: the margin the tests assert --> for what the budget charges: for the TPC-H queries under a tiny limit
   ([tests/tpch/tpch_budget_test.cc](../tests/tpch/tpch_budget_test.cc)) and for an aggregate with
   600,000 groups and joins at several limits
   ([tests/unit/exec/near_limit_test.cc](../tests/unit/exec/near_limit_test.cc), with its measured peaks in
   [ADR 0006](design/0006-memory-and-spill.md#the-margin-and-how-it-is-measured)). What the limit covers and what it does not is under
   [picking a memory limit](operations.md#picking-a-memory-limit).
   Spilling itself is tested in [tests/unit/exec/spill_test.cc](../tests/unit/exec/spill_test.cc).
4. **Where the time goes is measured, not guessed.** `--explain-analyze` prints the rows, batches, own
   time and peak state of every operator, a sampling profile is attributed to the operators, and
   [docs/where-time-goes.md](where-time-goes.md) ties each gap to DuckDB to a number. The tables
   are rendered from the committed result files ([bench/render_tables.py](../bench/render_tables.py),
   tested by [bench/test_render_tables.py](../bench/test_render_tables.py)) and the check that they
   match runs in CI ([scripts/check-readme-numbers.sh](../scripts/check-readme-numbers.sh)).
5. **The ablation covers batch size and three of the six rules.** The ablation times batch size and
   switches off `prune_row_groups`, `prune_columns` and `order_joins`, one at a time, as the
   specification asked ([batch size](benchmarks.md#ablation-batch-size),
   [row-group pruning](benchmarks.md#ablation-row-group-pruning),
   [rules](benchmarks.md#ablation-optimizer-rules)). `fold_constants`, `push_filters` and
   `pick_build_side` are switchable too (`--disable-rule`). That every
   rule can be switched off and the four queries still return DuckDB's answers is tested in
   [tests/tpch/tpch_test.cc](../tests/tpch/tpch_test.cc); that a switch changes the plan, in
   [tests/unit/planner/rules_test.cc](../tests/unit/planner/rules_test.cc) and
   [tests/planner/plan_golden_test.cc](../tests/planner/plan_golden_test.cc).

- **Answers.** The four queries at scale factor 0.01 equal DuckDB's, with decimals digit for digit
  ([tests/tpch](../tests/tpch)); the same queries under a 64 KiB limit <!-- const: the budget test's limit -->, spilling, equal them too.
- **Plans.** The plan chosen for each query is a golden file, so an optimizer change that alters a plan
  nobody meant to alter fails a test ([tests/planner/plans](../tests/planner/plans)).
- **Random queries.** The [differential test](#the-differential-test) runs seeded random
  queries on random tables on quarry and DuckDB. Its generator is tested to keep producing every
  feature, so it cannot decay into simple queries; the rules for comparing results (and the one
  intended difference, the type name of `SUM` over integers) are written down.
- **A suite that can fail.** The [flaws matrix](#the-flaws-matrix): every injected
  defect must be caught.
- **Hostile input.** libFuzzer targets for the parser and for whole queries
  ([fuzz](../fuzz)) run in CI under AddressSanitizer and UndefinedBehaviorSanitizer, and the whole suite
  runs under both.
- **Repository rules.** Include direction between layers, no `arrow::compute` in quarry's own code
  or objects, English only, no absolute paths ([scripts](../scripts) and
  [tests/scripts](../tests/scripts)).

## The layers

| Layer | Where | What it catches |
| --- | --- | --- |
| Unit tests | `tests/unit/`, GoogleTest | a kernel, a rule or an operator wrong in isolation: decimal arithmetic, the lexer and parser, the binder's types, the optimizer rules, hash tables, spilling, the Parquet scan |
| Expression property test | `tests/unit/expr/eval_property_test.cc` | the vectorized evaluator disagreeing with a row-at-a-time reference evaluator (`tests/support/reference_eval.cc`) on random expression trees, selections included |
| SQL tests | `tests/sql/*.test` | syntax and binder errors with their positions; 58 query results generated from DuckDB (`scripts/gen_goldens.py`) |
| Plan goldens | `tests/planner/plans/` | an optimizer change that alters a plan nobody meant to alter |
| TPC-H | `tests/tpch/` | Q1, Q3, Q5 and Q6 at scale factor 0.01 against DuckDB's answers, and the same queries under 64 KiB with spilling, whose measured memory must stay inside the budget plus a margin <!-- const: the parameters of the tests --> |
| Differential test | `tests/differential/` | everything else a query can do: seeded random tables and queries, run on quarry and DuckDB with random engine options, results compared |
| Flaws matrix | `scripts/run-flaws.sh` | holes in the suite itself (below) |
| Fuzzing | `fuzz/` | crashes, hangs and sanitizer reports on arbitrary bytes: `fuzz_parser` as SQL text, `fuzz_query` as a query over two fixed tables, run with random engine options |
| Sanitizers, coverage | CI jobs `sanitize`, `coverage` | memory errors and undefined behaviour anywhere the tests reach; at least 90% of the lines of `src/` and `tools/` |
| Repository checks | `scripts/check-*.sh`, `scripts/release-check.sh`, `scripts/run-readme-blocks.sh` and their tests in `tests/scripts/` | include direction between layers, no `arrow::compute` in quarry's objects, English only, no attribution, no absolute paths; that a release tag is the project's version and its changelog entry exists; that the README's marked commands are found and run |

## CI and preflight

Every push runs these jobs of [ci.yml](../.github/workflows/ci.yml); each has a time limit and the
Arrow build is cached by version, compiler and the hash of `scripts/build_arrow.sh`.

| Job | What it runs |
| --- | --- |
| `lint` | clang-format, clang-tidy with warnings as errors, the layering and hygiene checks and their tests |
| `build-test` | GCC 14 and Clang 18, Debug and Release; the object check for `arrow::compute`; the whole `ctest` suite, which includes the tests of the repository's own scripts |
| `coverage` | line coverage of `src/` and `tools/` with a floor |
| `sanitize` | the whole suite under AddressSanitizer and UndefinedBehaviorSanitizer |
| `fuzz` | `fuzz_parser` and `fuzz_query` for a minute each |
| `differential` | the generator's own tests, then a fixed range of seeds against DuckDB |
| `flaws` | one job per injected flaw |
| `bench-smoke` | the benchmark harness on the SF0.01 data, its tests, and the check that every number in the README and the docs is the one the committed results produce |
| `clean-clone` | a fresh checkout, Arrow built by `scripts/build_arrow.sh`, then every command the README marks `<!-- run -->` (`scripts/run-readme-blocks.sh`) |
| `build-test-macos` | Apple Clang, Release; runs only while the repository is public |

The macOS job pins CMake 4.4.3, installed from the PyPI wheel with `uv tool install`. The runner's
CMake 4.5.0 fails while configuring the Boost 1.92 that Arrow bundles: `libs/locale/CMakeLists.txt`
calls `source_group` with a prefix that CMake 4.5 checks and 4.4 does not (`is not a prefix of
file`). `CMAKE_POLICY_VERSION_MINIMUM=3.5` (already passed by `scripts/build_arrow.sh`) does not
affect that check. Arrow is still built from source, with no Homebrew Arrow, and the Linux jobs and
`build_arrow.sh` are unchanged, so the Arrow cache keys are too. Unpin it when Arrow's bundled Boost
builds under the runner's CMake.

The nightly workflow runs the differential test over many more seeds, also only while the repository
is public. The release workflow ([release.yml](../.github/workflows/release.yml)) is described in
[RELEASING.md](../RELEASING.md); its script and workflow are tested by
`tests/scripts/release_check_test.sh` and `tests/scripts/release_workflow_test.sh`, which hold the
workflow, the document and the version in `CMakeLists.txt` to each other.

`scripts/preflight.sh` runs the same stages locally in the same order and fails when a tool is missing.
It does not run the coverage job, the other compilers of the matrix, the macOS job or the nightly
seeds.

## The differential test

```
uv run tests/differential/run.py --quarry build/release/tools/quarry --seeds 0:300
uv run tests/differential/run.py --quarry build/release/tools/quarry --seed 17 --keep
uv run python -m unittest discover -s tests/differential
```

For each seed, `gen_data.py` writes 2 to 4 Parquet tables of 0 to 2,000 rows to a temporary
directory (every 20 seeds one table is empty and one has a single row; one table in four is sorted
and written with row groups of 50 so that pruning has something to prune), `gen_query.py` makes 5
queries, and `run.py` runs each on quarry (the CLI with `--format json`) and on DuckDB over the same
files. The options of each run are drawn per query: batch size 1, 7 or 2048; unlimited memory or
64 KiB; one optimizer rule switched off, or none. `regression_seeds.txt` lists the seeds that once
exposed a bug; they run first. <!-- const: the generator's options -->

The data has NULLs in every column (0 to 30%) <!-- const: the generator's parameters -->, keys from small domains so that joins find
duplicates, DECIMAL columns of several scales per table (so that joins and comparisons cross scales),
and extremes: `INTEGER` and `BIGINT` limits, `DECIMAL(18)` and `DECIMAL(25)` near their widest
values, a `DECIMAL(38, s)` column holding values near 10^37 (beyond 64 bits), the earliest and
latest `DATE`, and `DOUBLE` values `k/1024` with `|k| <= 2^30` (exact binary fractions, so sums have
no rounding and no dependence on order).

The queries cover filters with every predicate form (comparisons, `IS [NOT] NULL`, `[NOT] BETWEEN`,
`[NOT] IN` over literals, `AND`, `OR`, `NOT`, DATE arithmetic and intervals on literals), projections
with arithmetic, 1 to 4 tables joined by plain column equalities (`JOIN ... ON` or a comma and
`WHERE`; self joins, several key pairs, cycles), `GROUP BY` with 1 to 3 keys and every aggregate,
`HAVING`, `ORDER BY` and `LIMIT`. `test_generator_coverage.py` counts how often each of these appears
over seeds 0..299 and fails, naming the feature, when any appears fewer than 5 times, so that the
generator cannot decay into producing only simple queries.

### What the generator leaves out, and why

Every query stays inside the subset in [docs/sql.md](sql.md), so that a difference from DuckDB is a
bug in quarry rather than an unsupported feature: aliases only as a bare `ORDER BY` name (`GROUP BY`
and `HAVING` repeat the expression), literal `IN` lists, DATE literals instead of strings, no `SELECT *`,
`DISTINCT`, division, `LIKE`, `CASE`, subqueries or outer joins. `LIMIT` appears only with an
`ORDER BY` over every output column, so the result is unique.

Three rules keep two correct engines from disagreeing about overflow, which depends on which rows
an engine evaluates (DuckDB evaluates the conjuncts of a `WHERE` one after another on the
survivors, and joins in its own order):

- arithmetic uses small columns and literals; columns holding extremes take part in arithmetic only
  in a *plain* query (one table, no `WHERE`), where both engines evaluate every row;
- a comparison is generated only when the common type of its two sides fits 38 digits;
- a `DECIMAL(38)` extreme column is summed only in a plain query, where it cannot be added to
  itself more often than the table has rows.

### How results are compared

`compare.py` states the rules; they follow spec section 12.3.

- Without `ORDER BY` the rows are compared as multisets, with it in order. In an aggregate query the
  group keys come first in the `ORDER BY`, so ties cannot reorder rows that differ only in an AVG.
- Column names are compared case-sensitively and types by name, with one intended exception:
  `SUM` of an `INTEGER` or `BIGINT` is `HUGEINT` in DuckDB and `DECIMAL(38,0)` in quarry, and the two
  are compared by value.
- Integers and decimals are compared by exact value. `DOUBLE` is compared exactly, except an `AVG`
  column, where the relative error may be 1e-12: DuckDB's own `AVG` of a `DECIMAL` varies by one
  ulp between queries on the same group. `-0.0` equals `0.0`, NULL equals NULL.
- Both engines failing counts as agreement only when both raise an overflow-class error (quarry
  `decimal overflow` or `integer overflow`, DuckDB `Out of Range` or a failed cast); the run prints
  the pairs of messages. Any other pair of errors, or one engine failing alone, is a mismatch.
- Under the 64 KiB limit <!-- const: the differential run's limit --> exactly two refusals are by design and are matched by their messages: a
  `Sort` whose input does not fit (a sort needs its whole input in memory), and a `HashJoin`
  partition that still does not fit at the deepest split. Such a query is run again without the
  limit and that run is compared; the summary tallies the re-runs by reason and asserts the set. Any
  other `resource exhausted` under the limit (a hash aggregate that should have spilled, say) is a
  mismatch.
- A query whose `FROM` and `WHERE` return more than 400,000 rows is skipped.

A mismatch prints the seed, the SQL, the engine options and a row diff, and the command that
repeats it. `--keep` leaves the Parquet files in place.

## The flaws matrix

`QUARRY_FLAW=<name>` compiles one deliberate defect into quarry (`src/common/flaws.h`, one
`if constexpr` at the point of the defect). `scripts/run-flaws.sh <name>` builds that variant, runs
the tests that are meant to catch it and succeeds only if every one of them fails; CI runs it once
per flaw. A flaw that gets through means the suite cannot see that kind of bug.

| Flaw | The defect | Caught by |
| --- | --- | --- |
| `selection_off_by_one` | the evaluator gathers one row too far at the end of a selection vector | `EvalProperty_test` |
| `null_as_false` | `NOT NULL` is TRUE | the differential run |
| `decimal_scale_slip` | a decimal rescale by two or more digits moves one digit too few | `Tpch_test` |
| `join_order_drops_predicate` | when a relation is reached by two key pairs, one equality is lost | `JoinOrder_test`, `Tpch_test` |
| `drop_hash_collisions` | a probe gives up at the first occupied slot that is not the key | `JoinHashTable_test`, the differential run |
| `prune_wrong_bound` | row-group pruning treats `<=` as `<` at a group's maximum | `ScanTest.PrunesRowGroupsOnBoundaries`, the differential run |
| `spill_drops_last_batch` | a spill writer does not flush its last rows | `TpchBudget_test` |
| `spill_retains_rows` | spilling keeps a copy of every row in memory, outside the budget | `TpchBudget_test`, `HighCardinalityAgg_test` |

## What the suite does not cover

- Data larger than scale factor 1, and the behaviour of a real machine that runs out of memory:
  spilling is tested within a budget the process can afford, with the memory measured through the
  query's Arrow pool.
- AddressSanitizer on macOS. The suite runs under it on Linux, in CI. On macOS the tests that scan a
  Parquet file or write a spill file stop at reports whose top frames are in libarrow and
  libparquet (an over-read in the reader's `DecodeRowGroups`, and libc++ container annotations that
  trip inside Arrow's IPC writer), so `scripts/preflight.sh` skips that stage on macOS and says why.
- Concurrent queries: an `Engine` runs one query at a time and refuses a second by construction.
- DuckDB's own errors: when the reference is wrong, both engines may be wrong together. One result,
  a join with a filter and an aggregate, is worked out by hand from its rows and asserted in
  `EngineTest.ResultsWorkedOutByHandAgree` (`tests/unit/engine/engine_test.cc`); the golden results
  are DuckDB's own.
- The cold Arrow cache of the `clean-clone` job: the job restores the Arrow build from the cache like
  the others, so on a cache hit the README's first command (`scripts/build_arrow.sh`, which is not
  marked to run) does not run. A fresh checkout is tested; a build of Arrow from nothing is tested only
  when the cache misses, and by `scripts/preflight.sh` on a developer's machine.
- Where quarry and DuckDB are known to differ and the comparator allows it: the name of the
  `SUM` type of integers, `DATE + INTERVAL` (DuckDB returns a `TIMESTAMP`), and the text of error
  messages.
- Overflow that depends on the order in which an engine evaluates the rows of a filter or a join,
  for the reason given above: the generator keeps such overflow out of the comparison instead of
  deciding which engine is right.
- Cancellation inside one Parquet row group read or inside the single copy that joins a join's,
  sort's or top-N's input: the scan checks between row groups and batches, and the loops that build,
  split and merge check as they go, but one call into the Parquet reader or one concatenation is not
  interrupted ([operations](operations.md#how-promptly-a-timeout-or-ctrl-c-ends-a-query)).
