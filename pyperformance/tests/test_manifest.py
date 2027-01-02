import pathlib
import tempfile
import unittest

from pyperformance import _manifest


class TestOptInTags(unittest.TestCase):
    def load(self, groups=""):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        root = pathlib.Path(tmpdir.name)
        lines = ["[benchmarks]", "name\tmetafile"]
        for name, tag in [("cpu", "math"), ("disk", "io")]:
            bench_dir = root / f"bm_{name}"
            bench_dir.mkdir()
            (bench_dir / "run_benchmark.py").touch()
            (bench_dir / "pyproject.toml").write_text(
                f'[project]\nname = "pyperformance_bm_{name}"\nversion = "1.0"\n'
                f'[tool.pyperformance]\nname = "{name}"\ntags = "{tag}"\n',
                encoding="utf-8",
            )
            lines.append(f"{name}\t<local>")
        manifest = root / "MANIFEST"
        manifest.write_text("\n".join(lines) + "\n" + groups, encoding="utf-8")
        return _manifest.load_manifest(str(manifest))

    def names(self, manifest, group):
        return sorted(bench.name for bench in manifest.resolve_group(group))

    def test_not_in_all_or_default(self):
        for groups in (
            "",
            "[group default]\n[group io]\n",
            "[group default]\n-missing\n[group io]\n",
        ):
            with self.subTest(groups=groups):
                manifest = self.load(groups)
                self.assertEqual(self.names(manifest, "all"), ["cpu"])
                self.assertEqual(self.names(manifest, "default"), ["cpu"])
                self.assertEqual(self.names(manifest, "io"), ["disk"])

    def test_explicit_group_entry(self):
        manifest = self.load("[group default]\ndisk\n")
        self.assertEqual(self.names(manifest, "default"), ["disk"])

    def test_builtin_manifest(self):
        manifest = _manifest.load_manifest(None)
        opt_in = set(self.names(manifest, "io"))
        self.assertIn("io_whole_file", opt_in)
        self.assertTrue(opt_in.isdisjoint(self.names(manifest, "all")))
        self.assertTrue(opt_in.isdisjoint(self.names(manifest, "default")))


if __name__ == "__main__":
    unittest.main()
