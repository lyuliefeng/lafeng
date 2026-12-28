import unittest

from dlkit import router


class ClassifyTest(unittest.TestCase):
    def test_direct_file(self):
        r = router.classify("https://example.com/files/model.bin")
        self.assertEqual(r.kind, "direct")
        self.assertEqual(router.display_name(r), "model.bin")

    def test_direct_without_scheme(self):
        r = router.classify("example.com/a/b.tar.gz")
        self.assertEqual(r.kind, "direct")
        self.assertTrue(r.url.startswith("https://"))

    def test_youtube_variants(self):
        for url in ("https://www.youtube.com/watch?v=abc", "https://youtu.be/abc", "https://m.youtube.com/watch?v=abc"):
            r = router.classify(url)
            self.assertEqual(r.kind, "video", url)
            self.assertEqual(r.site, "YouTube")

    def test_bilibili_short(self):
        r = router.classify("https://b23.tv/xyz")
        self.assertEqual(r.kind, "video")
        self.assertEqual(r.site, "哔哩哔哩")

    def test_stream_suffix_with_query(self):
        r = router.classify("https://cdn.example.com/live/index.m3u8?token=1")
        self.assertEqual(r.kind, "video")
        self.assertEqual(r.site, "流媒体")

    def test_hf_model_repo(self):
        r = router.classify("https://huggingface.co/Qwen/Qwen3-8B")
        self.assertEqual(r.kind, "hf")
        self.assertEqual(r.meta["repo"], "Qwen/Qwen3-8B")
        self.assertEqual(r.meta["repo_type"], "model")
        self.assertEqual(r.meta["revision"], "main")
        self.assertEqual(r.meta["include"], "")

    def test_hf_dataset_tree(self):
        r = router.classify("https://huggingface.co/datasets/openai/gsm8k/tree/main/grade_school_math")
        self.assertEqual(r.kind, "hf")
        self.assertEqual(r.meta["repo"], "openai/gsm8k")
        self.assertEqual(r.meta["repo_type"], "dataset")
        self.assertEqual(r.meta["revision"], "main")
        self.assertEqual(r.meta["include"], "grade_school_math")

    def test_hf_resolve_is_direct_file(self):
        r = router.classify("https://huggingface.co/Qwen/Qwen3-8B/resolve/main/config.json")
        self.assertEqual(r.kind, "direct")
        self.assertEqual(r.meta["filename"], "config.json")
        self.assertIn("HuggingFace", r.site)

    def test_hf_blob_is_single_file_hf_task(self):
        r = router.classify(
            "https://huggingface.co/AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF/blob/main/Muse-Glimmer-1.5-30B-Uncensored-AD-IQ2_V2.gguf"
        )
        self.assertEqual(r.kind, "hf")  # /blob/ 是网页，不能交给 aria2 当直链
        self.assertEqual(r.meta["repo"], "AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF")
        self.assertEqual(r.meta["revision"], "main")
        self.assertEqual(r.meta["include"], "Muse-Glimmer-1.5-30B-Uncensored-AD-IQ2_V2.gguf")
        self.assertIn("--include", r.reason)

    def test_hf_dataset_blob_nested_path(self):
        r = router.classify("https://huggingface.co/datasets/foo/bar/blob/main/data/train.parquet")
        self.assertEqual(r.kind, "hf")
        self.assertEqual(r.meta["repo_type"], "dataset")
        self.assertEqual(r.meta["include"], "data/train.parquet")

    def test_hf_mirror(self):
        r = router.classify("https://hf-mirror.com/datasets/foo/bar")
        self.assertEqual(r.kind, "hf")
        self.assertEqual(r.meta["host"], "hf-mirror.com")

    def test_hf_scheme(self):
        r = router.classify("hf://Qwen/Qwen3-8B")
        self.assertEqual(r.kind, "hf")
        self.assertEqual(r.meta["repo"], "Qwen/Qwen3-8B")

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            router.classify("   ")

    def test_host_matching_not_fooled_by_suffix(self):
        # notyoutube.com 不是 YouTube
        r = router.classify("https://notyoutube.com/watch?v=1")
        self.assertEqual(r.kind, "direct")


if __name__ == "__main__":
    unittest.main()
