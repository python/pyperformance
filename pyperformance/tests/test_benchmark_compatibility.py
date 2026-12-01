import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pyperformance import (
    _benchmark_metadata,
    _manifest,
    _pythoninfo,
    _venv,
    cli,
    commands,
)


def target_info(name, version, implementation_version=None):
    """Return minimal interpreter information for selection tests.

    name: Value reported by sys.implementation.name.
    version: Python language version.
    implementation_version: Implementation version, defaulting to the language version.
    Return: Interpreter information containing the fields used by selection.
    """
    implementation = SimpleNamespace(
        name=name, version=implementation_version or version
    )
    return SimpleNamespace(
        sys=SimpleNamespace(version_info=version, implementation=implementation)
    )


class BenchmarkCompatibilityTests(unittest.TestCase):
    """Exercise allowlist metadata and selection for the effective interpreter."""

    def setUp(self):
        """Provide isolated benchmark metadata and representative interpreters."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cpython = target_info("cpython", (3, 12, 0))
        self.pypy = target_info("pypy", (3, 11, 0), (7, 3, 23))
        self.other = target_info("new_python", (3, 12, 0), (1, 0, 0))

    def write_benchmark(self, name, tool_text="", requires_python=">=3.10"):
        """Write one benchmark's metadata in the isolated directory.

        name: Benchmark name used for its directory and metadata.
        tool_text: Additional TOML lines in the pyperformance tool section.
        requires_python: Python language-version requirement.
        Return: Path to the new metadata file.
        """
        directory = self.root / ("bm_" + name)
        directory.mkdir()
        path = directory / "pyproject.toml"
        path.write_text(
            f'[project]\nname = "pyperformance_bm_{name}"\nversion = "1.0"\n'
            f'requires-python = "{requires_python}"\n\n'
            f'[tool.pyperformance]\nname = "{name}"\n{tool_text}\n'
        )
        return path

    def make_manifest(self):
        """Create a catalog exercising unrestricted and combined restrictions.

        Return: Parsed manifest with default and named groups.
        """
        paths = {
            "portable": self.write_benchmark("portable"),
            # PyPy fails both checks, so its allowlist notice must precede version filtering.
            "cpython_only": self.write_benchmark(
                "cpython_only", 'python_implementations = ["cpython"]', ">=3.12"
            ),
            "both_filters": self.write_benchmark(
                "both_filters",
                'python_implementations = ["cpython", "pypy"]\nunsupported_implementations = ["pypy"]',
            ),
        }
        text = "[benchmarks]\n\nname\tmetafile\n"
        text += "".join(f"{name}\t{path}\n" for name, path in paths.items())
        text += "\n[group default]\nportable\ncpython_only\nboth_filters\n"
        text += "\n[group gc]\nportable\ncpython_only\n"
        return _manifest.parse_manifest(text, filename=str(self.root / "MANIFEST"))

    def select(self, selection, manifest, info):
        """Select with resolved interpreter information and capture notices.

        selection: Command-line benchmark selection.
        manifest: Catalog containing the test benchmarks.
        info: Resolved target interpreter information.
        Return: Sorted selected names and captured stderr.
        """
        options = SimpleNamespace(benchmarks=selection, python="/unused")
        stderr = io.StringIO()
        with (
            mock.patch.object(cli, "_manifest_from_options", return_value=manifest),
            mock.patch.object(
                _pythoninfo,
                "get_info",
                side_effect=AssertionError("resolved target was not reused"),
            ),
            contextlib.redirect_stderr(stderr),
        ):
            selected = cli._benchmarks_from_options(options, info)
        return sorted(benchmark.name for benchmark in selected), stderr.getvalue()

    def test_metadata_normalizes_names(self):
        """Names should be case-insensitive without requiring a central registry."""
        path = self.write_benchmark(
            "restricted", 'python_implementations = ["CPython", "PyPy", "New_Python"]'
        )
        metadata, _ = _benchmark_metadata.load_metadata(str(path))
        self.assertEqual(
            metadata["python_implementations"], ["cpython", "pypy", "new_python"]
        )

    def test_metadata_inherits_and_replaces_restrictions(self):
        """Variants should inherit a restriction unless they supply another list."""
        base = self.write_benchmark("base", 'python_implementations = ["cpython"]')
        inherited = base.parent / "bm_inherited.toml"
        inherited.write_text('[tool.pyperformance]\nname = "inherited"\n')
        overridden = base.parent / "bm_overridden.toml"
        overridden.write_text(
            '[tool.pyperformance]\nname = "overridden"\npython_implementations = ["PyPy"]\n'
        )
        metadata, _ = _benchmark_metadata.load_metadata(str(inherited))
        self.assertEqual(metadata["python_implementations"], ["cpython"])
        metadata, _ = _benchmark_metadata.load_metadata(str(overridden))
        self.assertEqual(metadata["python_implementations"], ["pypy"])

    def test_invalid_implementation_metadata(self):
        """Malformed restrictions should fail while metadata is loaded."""
        cases = (
            ('"cpython"', TypeError),
            ("[]", ValueError),
            ("[1]", TypeError),
            ('[""]', ValueError),
            ('["bad name"]', ValueError),
        )
        for index, (value, error) in enumerate(cases):
            with self.subTest(value=value):
                path = self.write_benchmark(
                    f"invalid_{index}", "python_implementations = " + value
                )
                with self.assertRaises(error):
                    _benchmark_metadata.load_metadata(str(path))

    def test_selection_uses_target_compatibility(self):
        """Selection should apply allowlists, version limits, and denylists in order."""
        manifest = self.make_manifest()
        pypy_notice = "Skipping cpython_only: target implementation pypy is not supported (supported: cpython)\n"
        other_notice = "Skipping cpython_only: target implementation new_python is not supported (supported: cpython)\n"
        cases = (
            ("default", self.cpython, ["both_filters", "cpython_only", "portable"], ""),
            ("default", self.pypy, ["portable"], pypy_notice),
            ("all", self.pypy, ["portable"], pypy_notice),
            ("gc", self.pypy, ["portable"], pypy_notice),
            ("cpython_only", self.pypy, [], pypy_notice),
            ("portable,cpython_only", self.pypy, ["portable"], pypy_notice),
            ("all,-cpython_only", self.pypy, ["portable"], ""),
            ("portable", self.other, ["portable"], ""),
            ("cpython_only", self.other, [], other_notice),
        )
        for selection, info, names, notice in cases:
            with self.subTest(
                selection=selection, implementation=info.sys.implementation.name
            ):
                self.assertEqual(
                    self.select(selection, manifest, info), (names, notice)
                )

    def test_empty_run_stops_before_benchmark_preparation(self):
        """An empty selection should fail before preparing benchmark environments."""
        options = SimpleNamespace(output=None, python=sys.executable)
        stdout = io.StringIO()
        with (
            mock.patch("pyperformance.run.run_benchmarks") as run_benchmarks,
            contextlib.redirect_stdout(stdout),
        ):
            with self.assertRaises(SystemExit) as error:
                commands.cmd_run(options, [])
        self.assertEqual(error.exception.code, 1)
        self.assertIn("ERROR: No benchmark was run", stdout.getvalue())
        run_benchmarks.assert_not_called()

    def test_registered_gc_benchmarks_use_supported_implementations(self):
        """Default selection should retain portable GC coverage on PyPy."""
        manifest = _manifest.load_manifest(None)
        portable = {"gc_collect_self_lists", "gc_tuple_survivors"}
        restricted = {"btree_gc_only_frozen", "gc_resurrection_partial"}
        names, _ = self.select("default", manifest, self.cpython)
        self.assertTrue(portable | restricted <= set(names))
        names, stderr = self.select("default", manifest, self.pypy)
        self.assertTrue(portable <= set(names))
        self.assertTrue(restricted.isdisjoint(names))
        for name in restricted:
            self.assertIn(
                f"Skipping {name}: target implementation pypy is not supported", stderr
            )

    def test_dispatch_selects_for_the_effective_interpreter(self):
        """Commands should select for execution; list_groups should remain unfiltered."""
        cases = (
            ("run", None, False),
            ("list", None, False),
            ("venv", "create", False),
            ("venv", "recreate", False),
            ("venv", "create", True),
            ("venv", "recreate", True),
            ("list_groups", None, False),
        )
        for action, venv_action, explicit_venv in cases:
            with self.subTest(
                action=action, venv_action=venv_action, explicit_venv=explicit_venv
            ):
                options = SimpleNamespace(
                    action=action,
                    python="/target-pypy",
                    benchmarks="all",
                    manifest=None,
                    venv="/explicit-venv" if explicit_venv else None,
                    venv_action=venv_action,
                    tags=False,
                )
                command_name = (
                    "cmd_venv_" + venv_action if action == "venv" else "cmd_" + action
                )
                with (
                    mock.patch.object(cli, "is_installed", return_value=True),
                    mock.patch.object(
                        cli, "parse_args", return_value=(mock.Mock(), options)
                    ),
                    mock.patch.object(
                        _pythoninfo, "get_info", return_value=self.pypy
                    ) as get_info,
                    mock.patch.object(
                        _venv, "get_venv_root", return_value="/generated-venv"
                    ),
                    mock.patch.object(
                        cli,
                        "_manifest_from_options",
                        return_value=mock.sentinel.manifest,
                    ),
                    mock.patch.object(
                        cli,
                        "_benchmarks_from_options",
                        return_value=mock.sentinel.benchmarks,
                    ) as select,
                    mock.patch.object(cli, command_name) as command,
                ):
                    cli._main()
                if action == "list_groups":
                    select.assert_not_called()
                    command.assert_called_once_with(
                        mock.sentinel.manifest, showtags=False
                    )
                elif action == "venv":
                    target = sys.executable if explicit_venv else self.pypy
                    select.assert_called_once_with(options, target)
                    command.assert_called_once_with(
                        options,
                        options.venv or "/generated-venv",
                        None if explicit_venv else self.pypy,
                        mock.sentinel.benchmarks,
                    )
                else:
                    select.assert_called_once_with(options, options.python)
                    command.assert_called_once_with(options, mock.sentinel.benchmarks)
                if action == "venv" and not explicit_venv:
                    get_info.assert_called_once_with(options.python)
                else:
                    get_info.assert_not_called()


if __name__ == "__main__":
    unittest.main()
