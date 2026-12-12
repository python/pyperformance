import base64
import contextlib
import io
import os
import pathlib
import tempfile
import textwrap
import types
import unittest
from unittest import mock
from urllib.parse import parse_qs

from pyperformance import compile as compile_mod


class ParseConfigTests(unittest.TestCase):
    def test_parse_config_reads_tail_call_interp(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = pathlib.Path(tmpdir)
            config_path = root / "benchmark.conf"
            config_path.write_text(
                textwrap.dedent(
                    f"""\
                    [config]
                    json_dir = {root / "json"}

                    [scm]
                    repo_dir = {root / "cpython"}

                    [compile]
                    bench_dir = {root / "bench"}
                    tail_call_interp = true

                    [run_benchmark]
                    """
                ),
                encoding="utf-8",
            )

            conf = compile_mod.parse_config(str(config_path), "compile")

            self.assertTrue(conf.tail_call_interp)


class CompileCommandTests(unittest.TestCase):
    def test_compile_adds_tail_call_interp_flag(self):
        conf = types.SimpleNamespace(
            build_dir="/tmp/build",
            repo_dir="/tmp/cpython",
            prefix="",
            debug=False,
            lto=False,
            pgo=True,
            jit="",
            tail_call_interp=True,
            pkg_only=[],
            jobs=0,
        )
        app = types.SimpleNamespace(
            branch="main",
            logger=None,
            safe_makedirs=mock.Mock(),
            run=mock.Mock(),
        )

        compile_mod.Python(app, conf).compile()

        configure_call = app.run.call_args_list[0]
        self.assertEqual(
            configure_call.args,
            (os.path.join(conf.repo_dir, "configure"), "--with-tail-call-interp"),
        )
        self.assertEqual(configure_call.kwargs, {"cwd": "/tmp/build"})


class UploadAuthTests(unittest.TestCase):
    URL = "https://speed.example.org/result/add/json/"

    def setUp(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.root = pathlib.Path(tmpdir.name)
        self.password_file = self.root / "password"
        self.password_file.write_text("s3cret:pass\n", encoding="utf-8")

    def parse_upload_config(self, upload_section):
        config_path = self.root / "benchmark.conf"
        config_path.write_text(
            textwrap.dedent(
                f"""\
                [config]
                json_dir = {self.root / "json"}

                [upload]
                environment = env
                executable = exe
                project = proj
                """
            )
            + textwrap.dedent(upload_section),
            encoding="utf-8",
        )
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            try:
                conf = compile_mod.parse_config(str(config_path), "upload")
            except SystemExit:
                return None, stdout.getvalue()
        return conf, stdout.getvalue()

    def test_anonymous_request_has_no_authorization(self):
        request = compile_mod.build_upload_request(self.URL, {"json": "[]"})

        self.assertEqual(request.full_url, self.URL)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(parse_qs(request.data.decode()), {"json": ["[]"]})
        self.assertFalse(request.has_header("Authorization"))

    def test_request_sends_basic_auth_from_password_file(self):
        request = compile_mod.build_upload_request(
            self.URL, {"json": "[]"}, "runner", str(self.password_file)
        )

        scheme, _, token = request.get_header("Authorization").partition(" ")
        self.assertEqual(scheme, "Basic")
        # The trailing newline of the password file is not part of the password
        self.assertEqual(base64.b64decode(token), b"runner:s3cret:pass")

    def test_parse_config_reads_credentials(self):
        conf, _ = self.parse_upload_config(
            f"""\
            url = https://speed.example.org/
            username = runner
            password_file = {self.password_file}
            """
        )

        self.assertEqual(conf.upload_username, "runner")
        self.assertEqual(conf.upload_password_file, str(self.password_file))

    def test_parse_config_requires_username_and_password_file_together(self):
        for section in (
            "username = runner\n",
            f"password_file = {self.password_file}\n",
        ):
            with self.subTest(section=section):
                conf, output = self.parse_upload_config(
                    "url = https://speed.example.org/\n" + section
                )

                self.assertIsNone(conf)
                self.assertIn("must be set together", output)


if __name__ == "__main__":
    unittest.main()
