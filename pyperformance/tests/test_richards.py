import importlib.util
import pathlib
import sys
import types
import unittest
from unittest import mock


REPO_ROOT = pathlib.Path(__file__).parents[2]
BENCHMARKS = REPO_ROOT / "pyperformance" / "data-files" / "benchmarks"


def load_benchmark(name):
    path = BENCHMARKS / name / "run_benchmark.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {"pyperf": types.ModuleType("pyperf")}):
        spec.loader.exec_module(module)
    return module


def task_count(task_list):
    count = 0
    while task_list is not None:
        count += 1
        task_list = task_list.link
    return count


class RichardsTests(unittest.TestCase):
    def test_benchmark_can_run_repeatedly(self):
        for name in ("bm_richards", "bm_richards_super"):
            with self.subTest(benchmark=name):
                module = load_benchmark(name)
                richards = module.Richards()
                self.assertTrue(richards.run(1))
                self.assertEqual(task_count(module.taskWorkArea.taskList), 6)
                self.assertTrue(richards.run(1))
                self.assertEqual(task_count(module.taskWorkArea.taskList), 6)
                self.assertTrue(richards.run(2))
                self.assertEqual(task_count(module.taskWorkArea.taskList), 6)


if __name__ == "__main__":
    unittest.main()
