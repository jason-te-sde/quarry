"""Tests of bench/run_bench.py: when it refuses, and what the result file holds.

Run from the repository root:  uv run python -m unittest discover -s bench -v

Each test of the script makes a scratch git repository holding only the committed TPC-H query files and
an empty bench/results/, and points the script at it with --repo-root. The data (tests/data/tpch-sf0.01)
and the quarry binary (tools/quarry in build/release, or in $QUARRY_BUILD_DIR) are the real ones, outside
the scratch repository. A missing binary fails the tests; it does not skip them. PeakRssTest runs quarry
and the DuckDB worker directly, without the script, to check the peak RSS they report.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_bench  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "bench" / "run_bench.py"
DATA = REPO / "tests" / "data" / "tpch-sf0.01"
BUILD_DIR = (REPO / os.environ.get("QUARRY_BUILD_DIR", "build/release")).resolve()
QUARRY = BUILD_DIR / "tools" / "quarry"


# The start of an absolute path on macOS, Linux or Windows, built in pieces so that this file does not
# itself look like one to scripts/check-hygiene.sh.
HOME_LIKE = r"(^|\s)(/" + "Users/|/" + "home/|/private/|/var/|[A-Za-z]:" + r"\\)"


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def make_repo(root):
    """A committed scratch repository: the four query files and an empty bench/results/."""
    shutil.copytree(REPO / "tests" / "tpch" / "queries", root / "tests" / "tpch" / "queries")
    (root / "bench" / "results").mkdir(parents=True)
    (root / "bench" / "results" / ".gitkeep").write_text("")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Bench Test")
    git(root, "config", "user.email", "bench-test@example.invalid")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "scratch")


def write_script(path, source):
    """An executable `path` that runs `source` with this Python. A shell launcher, because the
    interpreter's own path may hold spaces, which a shebang line cannot."""
    body = path.with_name(path.name + ".py")
    body.write_text(source)
    path.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{body}' \"$@\"\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class RunBenchTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(QUARRY.exists(), f"build quarry first: cmake --preset release && cmake --build --preset release ({QUARRY})")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        make_repo(self.root)
        self.tools = Path(self.temp.name) / "tools"
        self.tools.mkdir()

    def run_bench(self, suite="smoke", quarry=None, extra=()):
        command = [
            sys.executable, str(SCRIPT), "--suite", suite, "--data", str(DATA),
            "--repo-root", str(self.root), "--build-dir", str(BUILD_DIR),
            "--quarry", str(quarry or QUARRY), "--no-build", "--no-load-wait", *extra,
        ]
        return subprocess.run(command, capture_output=True, text=True, timeout=600)

    def results(self):
        return sorted((self.root / "bench" / "results").glob("*.json"))

    # The dirty-tree refusal.

    def test_refuses_a_modified_tracked_file(self):
        path = self.root / "tests" / "tpch" / "queries" / "q1.sql"
        path.write_text(path.read_text() + "\n-- edited\n")
        done = self.run_bench()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("tests/tpch/queries/q1.sql", done.stderr)
        self.assertEqual(self.results(), [])

    def test_refuses_an_untracked_file(self):
        (self.root / "notes.txt").write_text("not committed")
        done = self.run_bench()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("notes.txt", done.stderr)
        self.assertEqual(self.results(), [])

    def test_refuses_a_staged_file(self):
        (self.root / "staged.txt").write_text("staged")
        git(self.root, "add", "staged.txt")
        done = self.run_bench()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("staged.txt", done.stderr)

    def test_names_every_dirty_path(self):
        (self.root / "a.txt").write_text("a")
        (self.root / "b.txt").write_text("b")
        done = self.run_bench()
        self.assertEqual(done.returncode, 2)
        self.assertIn("a.txt", done.stderr)
        self.assertIn("b.txt", done.stderr)

    def test_refuses_when_the_tree_turns_dirty_during_the_run(self):
        wrapper = self.tools / "quarry-that-dirties"
        write_script(
            wrapper,
            "import os, sys\n"
            f"open({str(self.root / 'stray.txt')!r}, 'w').write('x')\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + sys.argv[1:])\n",
        )
        done = self.run_bench(quarry=wrapper)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("stray.txt", done.stderr)
        self.assertEqual(self.results(), [])

    def test_results_directory_may_be_dirty(self):
        (self.root / "bench" / "results" / "older-run.json").write_text("{}")
        done = self.run_bench()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.results()), 2)

    # What the result file holds.

    def test_result_file_content(self):
        done = self.run_bench()
        self.assertEqual(done.returncode, 0, done.stderr)
        files = self.results()
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].name, r"^smoke-\d{8}T\d{6}Z\.json$")
        text = files[0].read_text()
        result = json.loads(text)

        self.assertIs(result["tree_dirty"], False)
        self.assertEqual(result["repo_commit"], git(self.root, "rev-parse", "HEAD"))
        self.assertEqual(result["suite"], "smoke")
        for key in ("model", "cores", "memory_bytes", "os"):
            self.assertIn(key, result["machine"])
        self.assertIn("O3", result["compiler"]["flags"])
        self.assertIs(result["compiler"]["march_native"], False)
        self.assertEqual(result["arrow"]["arrow_version"], "26.0.1")
        self.assertIn("-DARROW_COMPUTE=OFF", result["arrow"]["flags"])
        self.assertRegex(result["duckdb_version"], r"^\d+\.\d+")
        self.assertEqual(result["data"]["default"]["scale_factor"], 0.01)
        self.assertIs(result["data"]["default"]["sorted_lineitem"], False)
        self.assertGreater(result["data"]["default"]["row_group_rows"], 0)

        cells = result["cells"]
        self.assertEqual(
            {(c["engine"], c["config"], c["query"]) for c in cells},
            {(e, c, q) for e, c in (("quarry", "default"), ("duckdb", "threads=1"), ("duckdb", "threads=default")) for q in ("q1", "q3", "q5", "q6")},
        )
        for cell in cells:
            self.assertEqual(cell["status"], "ok", cell)
            self.assertEqual(len(cell["runs_ms"]), 5)
            self.assertEqual(len(cell["load_1m"]), 5)
            self.assertLessEqual(cell["min_ms"], cell["median_ms"])
            self.assertLessEqual(cell["median_ms"], cell["max_ms"])
            self.assertGreater(cell["peak_rss_bytes"], 0)
            self.assertIn("warmup_ms", cell)
            self.assertIn("load_flag", cell)
            if cell["engine"] == "quarry":
                for key in ("pool_peak_bytes", "scan_pool_peak_bytes", "spilled_bytes"):
                    self.assertIn(key, cell)
            else:
                self.assertGreater(cell["idle_rss_bytes"], 0)

    def test_result_file_has_no_absolute_path(self):
        done = self.run_bench()
        self.assertEqual(done.returncode, 0, done.stderr)
        text = self.results()[0].read_text()

        def strings(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, dict):
                for key, item in value.items():
                    yield key
                    yield from strings(item)
            elif isinstance(value, list):
                for item in value:
                    yield from strings(item)

        for string in strings(json.loads(text)):
            self.assertFalse(string.startswith("/"), string)
            self.assertNotRegex(string, HOME_LIKE, string)
        for forbidden in (str(REPO), str(Path.home()), self.temp.name, str(DATA), str(QUARRY)):
            self.assertNotIn(forbidden, text)

    # Failures are results, not omissions.

    def test_a_wrong_answer_stops_the_run_and_writes_nothing(self):
        wrapper = self.tools / "quarry-with-a-wrong-answer"
        write_script(
            wrapper,
            "import os, sys\n"
            "if '--format' in sys.argv:\n"
            "    print('{\"columns\":[{\"name\":\"x\",\"type\":\"INTEGER\"}],\"rows\":[[1]]}')\n"
            "    sys.exit(0)\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + sys.argv[1:])\n",
        )
        done = self.run_bench(quarry=wrapper)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("differs from DuckDB", done.stderr)
        self.assertEqual(self.results(), [])

    def test_a_refused_cell_is_recorded_as_the_cell_result(self):
        wrapper = self.tools / "quarry-that-refuses"
        write_script(
            wrapper,
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            "if '--timing-json' in args and '--memory-limit' in args:\n"
            "    path = args[args.index('--timing-json') + 1]\n"
            "    json.dump({'error': 'resource exhausted: Sort #3 needs 1 bytes', 'timed_out': False,\n"
            "               'warmup': {'ns': 5, 'load_1m': 0.1, 'waited_s': 0.0}, 'runs': [],\n"
            "               'idle_rss_bytes': 1, 'peak_rss_bytes': 2, 'pool_peak_bytes': 0,\n"
            "               'scan_pool_peak_bytes': 0, 'spilled_bytes': 0, 'rows': 0}, open(path, 'w'))\n"
            "    sys.exit(1)\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + args)\n",
        )
        done = self.run_bench(suite="spill", quarry=wrapper)
        self.assertEqual(done.returncode, 0, done.stderr)
        cells = json.loads(self.results()[0].read_text())["cells"]
        by_budget = {}
        for cell in cells:
            by_budget.setdefault(cell["config"], []).append(cell)
        self.assertEqual(set(by_budget), {"unlimited", "256MB", "64MB", "16MB"})
        for cell in by_budget["unlimited"]:
            self.assertEqual(cell["status"], "ok")
        self.assertEqual(len(cells), 12)
        for budget in ("256MB", "64MB", "16MB"):
            for cell in by_budget[budget]:
                self.assertEqual(cell["status"], "error")
                self.assertIn("resource exhausted", cell["error"])
                self.assertNotIn("median_ms", cell)

    def test_a_cell_that_outlives_the_cell_limit_is_killed_and_recorded(self):
        wrapper = self.tools / "quarry-that-hangs"
        write_script(
            wrapper,
            "import os, sys, time\n"
            "if '--timing-json' in sys.argv:\n"
            "    time.sleep(600)\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + sys.argv[1:])\n",
        )
        done = self.run_bench(suite="spill", quarry=wrapper, extra=("--cell-limit", "1"))
        self.assertEqual(done.returncode, 0, done.stderr)
        cells = json.loads(self.results()[0].read_text())["cells"]
        self.assertEqual(len(cells), 12)
        for cell in cells:
            self.assertEqual(cell["status"], "timeout")
            self.assertIn("cell limit", cell["error"])
            self.assertNotIn("median_ms", cell)
            self.assertIsNone(cell["load_flag"])

    def test_a_crashed_cell_is_recorded_and_the_other_cells_are_kept(self):
        wrapper = self.tools / "quarry-that-crashes-on-q5"
        write_script(
            wrapper,
            "import os, signal, sys\n"
            "if '--timing-json' in sys.argv and 'c_nationkey' in ' '.join(sys.argv):\n"
            "    os.kill(os.getpid(), signal.SIGKILL)\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + sys.argv[1:])\n",
        )
        done = self.run_bench(quarry=wrapper)
        self.assertEqual(done.returncode, 0, done.stderr)
        cells = json.loads(self.results()[0].read_text())["cells"]
        self.assertEqual(len(cells), 12)
        crashed = [c for c in cells if c["status"] == "crashed"]
        self.assertEqual([(c["engine"], c["query"]) for c in crashed], [("quarry", "q5")])
        self.assertIn("signal 9", crashed[0]["error"])
        self.assertIsNone(crashed[0]["load_flag"])
        self.assertNotIn("median_ms", crashed[0])
        self.assertEqual(sum(c["status"] == "ok" for c in cells), 11)

    # Every variant's answer is checked, not only the default configuration.

    def sorted_copy(self):
        path = Path(self.temp.name) / "sorted"
        shutil.copytree(DATA, path)
        return path

    def test_a_wrong_answer_in_an_ablation_variant_stops_the_run_and_writes_nothing(self):
        wrapper = self.tools / "quarry-wrong-at-a-small-batch"
        write_script(
            wrapper,
            "import os, sys\n"
            "if '--format' in sys.argv and '--batch-size' in sys.argv:\n"
            "    print('{\"columns\":[{\"name\":\"x\",\"type\":\"INTEGER\"}],\"rows\":[[1]]}')\n"
            "    sys.exit(0)\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + sys.argv[1:])\n",
        )
        done = self.run_bench(suite="ablation", quarry=wrapper, extra=("--sorted-data", str(self.sorted_copy())))
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("differs from DuckDB", done.stderr)
        self.assertIn("batch_size=", done.stderr)
        self.assertEqual(self.results(), [])

    def test_a_wrong_answer_under_a_memory_limit_stops_the_run_and_writes_nothing(self):
        wrapper = self.tools / "quarry-wrong-under-a-limit"
        write_script(
            wrapper,
            "import os, sys\n"
            "if '--format' in sys.argv and '--memory-limit' in sys.argv:\n"
            "    print('{\"columns\":[{\"name\":\"x\",\"type\":\"INTEGER\"}],\"rows\":[[1]]}')\n"
            "    sys.exit(0)\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + sys.argv[1:])\n",
        )
        done = self.run_bench(suite="spill", quarry=wrapper)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("differs from DuckDB", done.stderr)
        self.assertEqual(self.results(), [])

    def test_a_variant_whose_check_hits_the_timeout_is_recorded_and_not_timed(self):
        wrapper = self.tools / "quarry-that-times-out-at-64mb"
        write_script(
            wrapper,
            "import os, sys\n"
            "if '--format' in sys.argv and '64MB' in sys.argv:\n"
            "    sys.stderr.write('quarry: query cancelled: the timeout of 600000 ms was exceeded\\n')\n"
            "    sys.exit(1)\n"
            f"os.execv({str(QUARRY)!r}, [{str(QUARRY)!r}] + sys.argv[1:])\n",
        )
        done = self.run_bench(suite="spill", quarry=wrapper)
        self.assertEqual(done.returncode, 0, done.stderr)
        cells = json.loads(self.results()[0].read_text())["cells"]
        self.assertEqual(len(cells), 12)
        for c in cells:
            if c["config"] == "64MB":
                self.assertEqual(c["status"], "timeout")
                self.assertIn("not timed", c["error"])
                self.assertIsNone(c["load_flag"])
                self.assertNotIn("median_ms", c)
            else:
                self.assertEqual(c["status"], "ok", c)

    # What a failed first run records: null, not a zero that reads like a time.

    def test_summarize_writes_null_for_a_warmup_that_never_ran(self):
        raw = {
            "error": "query cancelled: the timeout of 600000 ms was exceeded", "timed_out": True, "warmup": None,
            "runs": [], "idle_rss_bytes": 1, "peak_rss_bytes": 2, "rows": 0,
        }
        result = run_bench.summarize(raw)
        self.assertEqual(result["status"], "timeout")
        self.assertIsNone(result["warmup_ms"])
        self.assertIsNone(result["warmup_load_1m"])
        self.assertIsNone(result["load_flag"])

    def test_the_duckdb_worker_writes_a_null_warmup_after_a_first_run_failure(self):
        out = Path(self.temp.name) / "worker.json"
        done = subprocess.run(
            [sys.executable, str(REPO / "bench" / "duckdb_worker.py"), "--data", str(DATA), "--sql",
             "SELECT * FROM no_such_table", "--repeat", "1", "--out", str(out)],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(done.returncode, 1, done.stderr)
        raw = json.loads(out.read_text())
        self.assertIn("error", raw)
        self.assertIsNone(raw["warmup"])
        self.assertEqual(raw["runs"], [])

    def test_quarry_writes_a_null_warmup_when_its_first_run_times_out(self):
        out = Path(self.temp.name) / "quarry.json"
        sql = (REPO / "tests" / "tpch" / "queries" / "q5.sql").read_text()
        done = subprocess.run(
            [str(QUARRY), "query", "--data", str(DATA), "-c", sql, "--repeat", "1", "--timing-json", str(out),
             "--timeout", "1ms"],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(done.returncode, 1, done.stderr)
        raw = json.loads(out.read_text())
        self.assertTrue(raw["timed_out"])
        self.assertIsNone(raw["warmup"])


# A parent that writes HELD bytes, so that all of them are resident, checks that its own peak RSS is at
# least that, and then runs the command it is given and exits with the command's status.
HELD = 2**30
LARGE_PARENT = f"""
import resource, subprocess, sys
held = b"\\x01" * {HELD}
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
if peak < {HELD}:
    sys.exit(f"the parent's own peak RSS is {{peak}} bytes, less than the {HELD} it holds")
sys.exit(subprocess.run(sys.argv[1:]).returncode)
"""


class PeakRssTest(unittest.TestCase):
    """The peak RSS a cell reports is its own process's, whatever the size of the process that started it.

    The harness that starts every cell can be large (every cell of the Linux spill suite, which read
    ru_maxrss, reported the same 1.49 GB), so a figure that included the parent would report the harness,
    not the cell.
    """

    def setUp(self):
        self.assertTrue(QUARRY.exists(), f"build quarry first: cmake --preset release && cmake --build --preset release ({QUARRY})")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sql = (REPO / "tests" / "tpch" / "queries" / "q6.sql").read_text()

    def run_under_a_large_parent(self, command, out):
        done = subprocess.run([sys.executable, "-c", LARGE_PARENT, *command], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(out.read_text())

    def assert_own_peak(self, raw):
        self.assertGreater(raw["idle_rss_bytes"], 0, raw)
        self.assertLessEqual(raw["idle_rss_bytes"], raw["peak_rss_bytes"], raw)
        self.assertLess(raw["peak_rss_bytes"], HELD, f"the peak RSS includes the parent's: {raw}")

    def test_quarry_reports_its_own_peak_rss_under_a_large_parent(self):
        out = Path(self.temp.name) / "quarry.json"
        raw = self.run_under_a_large_parent(
            [str(QUARRY), "query", "--data", str(DATA), "-c", self.sql, "--repeat", "1", "--timing-json", str(out)], out
        )
        self.assert_own_peak(raw)

    def test_the_duckdb_worker_reports_its_own_peak_rss_under_a_large_parent(self):
        out = Path(self.temp.name) / "worker.json"
        raw = self.run_under_a_large_parent(
            [sys.executable, str(REPO / "bench" / "duckdb_worker.py"), "--data", str(DATA), "--sql", self.sql,
             "--repeat", "1", "--out", str(out)],
            out,
        )
        self.assert_own_peak(raw)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux reads the peak from /proc/self/status")
    def test_the_duckdb_worker_reads_its_peak_rss_whatever_its_process_name(self):
        # /proc/self/status starts with the process's name, which is bytes and need not be ASCII.
        code = (
            "import sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import duckdb_worker\n"
            "with open('/proc/self/comm', 'wb') as comm:\n"
            "    comm.write('w\\u00f6rker'.encode())\n"
            "print(duckdb_worker.peak_rss_bytes())\n"
        )
        done = subprocess.run([sys.executable, "-c", code, str(REPO / "bench")], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertGreater(int(done.stdout), 0, "the worker could not read its peak RSS")


if __name__ == "__main__":
    unittest.main()
