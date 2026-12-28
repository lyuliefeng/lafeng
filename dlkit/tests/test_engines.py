import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dlkit import config, engines


class YtdlpEnvTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.env_patch = mock.patch.dict(os.environ, {
            "DLKIT_HOME": str(self.home),
            "CONDA_PREFIX": str(self.tmp.name),
        }, clear=False)
        self.env_patch.start()
        (Path(self.tmp.name) / "ssl").mkdir()
        (Path(self.tmp.name) / "ssl" / "cacert.pem").write_text("dummy-ca")
        self.cfg = config.load()

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_strips_host_node_shim(self):
        with mock.patch.dict(os.environ, {
            "ELECTRON_RUN_AS_NODE": "1",
            "NODE_OPTIONS": "--require=/x/sandbox-center-runtime-kit/shim.js",
        }):
            env = engines.ytdlp_env(self.cfg)
        self.assertNotIn("ELECTRON_RUN_AS_NODE", env)
        self.assertNotIn("NODE_OPTIONS", env)

    def test_sets_ca_bundle_when_missing(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SSL_CERT_FILE", None)
            env = engines.ytdlp_env(self.cfg)
        self.assertTrue(env.get("SSL_CERT_FILE"), "未设置 SSL_CERT_FILE")
        self.assertTrue(Path(env["SSL_CERT_FILE"]).is_file())
        self.assertEqual(env.get("REQUESTS_CA_BUNDLE"), env["SSL_CERT_FILE"])

    def test_keeps_user_ca_bundle(self):
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": "/custom/ca.pem"}):
            env = engines.ytdlp_env(self.cfg)
        self.assertEqual(env["SSL_CERT_FILE"], "/custom/ca.pem")

    def test_path_contains_js_runtime_dir(self):
        env = engines.ytdlp_env(self.cfg)
        dirs = env["PATH"].split(os.pathsep)
        if Path("/opt/homebrew/bin/node").is_file():
            self.assertIn("/opt/homebrew/bin", dirs)
            cmd = engines.ytdlp_foreground_cmd(self.cfg, "https://example.com/v")
            self.assertIn("--js-runtimes", cmd)
        else:
            self.skipTest("本机没有 /opt/homebrew/bin/node")

    def test_hf_mirror_disables_xet(self):
        self.cfg.hf_mirror = True
        env = engines.hf_env(self.cfg, "/bin/echo")
        self.assertEqual(env.get("HF_ENDPOINT"), "https://hf-mirror.com")
        self.assertEqual(env.get("HF_HUB_DISABLE_XET"), "1")

    def test_hf_no_mirror_keeps_xet(self):
        self.cfg.hf_mirror = False
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HF_HUB_DISABLE_XET", None)
            env = engines.hf_env(self.cfg, "/bin/echo")
        self.assertNotIn("HF_HUB_DISABLE_XET", env)

    def test_sum_hf_sizes_include_matching(self):
        sib = [
            {"rfilename": "a.gguf", "size": 100},
            {"rfilename": "sub/b.gguf", "size": 50},
            {"rfilename": ".gitattributes", "size": 1},
            {"rfilename": "other/c.bin", "size": 7},
        ]
        self.assertEqual(engines.sum_hf_sizes(sib, "a.gguf"), 100)
        self.assertEqual(engines.sum_hf_sizes(sib, "sub"), 50)
        self.assertEqual(engines.sum_hf_sizes(sib, "sub/"), 50)
        self.assertEqual(engines.sum_hf_sizes(sib, ""), 158)

    def test_dir_size_counts_hidden_cache(self):
        root = Path(self.tmp.name) / "model"
        (root / ".cache" / "download").mkdir(parents=True)
        (root / ".cache" / "download" / "x.incomplete").write_bytes(b"a" * 10)
        (root / "ready.gguf").write_bytes(b"b" * 25)
        self.assertEqual(engines.dir_size(root), 35)


if __name__ == "__main__":
    unittest.main()
