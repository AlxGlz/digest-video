"""Synthetic behavioral tests for the Astra workflow. No external media or models."""
import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from citations import matches, parse_citation
from common import dump_lines, read, sha, write
from digest import init, passage, record_agreement, register
from documents import extract
from media import audio, clip, crop, frames, normalize
from publication import build, release, validate
from speech import machine, performance_profile, token_words
import test_workflow


def agreement(mode):
    return {"type": "lecture", "sections": ["Example"], "response": "Synthetic test fixture", "media": mode}


class SpeechCase(unittest.TestCase):
    def test_decoded_and_encoded_boundaries_and_standalone_spaces(self):
        for pieces in (["▁ре", "зультат", "▁не", "▁изменился"],
                       [" ре", "зультат", " не", " изменился"],
                       ["ре", "зультат", " ", "не", " ", "изменился"]):
            words = token_words(pieces, list(range(len(pieces))), 2, 10)
            self.assertEqual([w["word"].strip() for w in words], ["результат", "не", "изменился"])
            self.assertEqual(words[0]["start"], 2)
            self.assertEqual(words[-1]["end"], 10)

    def test_missing_times_retain_entire_text(self):
        words = token_words([" no", " change"], [1], 0, 3)
        self.assertEqual(words, [])
        self.assertEqual(token_words([" no change"], [1], 0, 3), [])
        result = normalize([{"offset": 4, "keep": [4, 8], "raw": "a",
                             "segments": [{"id": 0, "text": "no change", "words": words,
                                           "start": 0, "end": 3}]}], "video", 4, 8)
        self.assertEqual(result[0]["text"], "no change")
        self.assertNotIn("words", result[0])

    def test_cross_window_negation_survives_once(self):
        parts = []
        for offset, keep in [(0, [0,5]), (3, [5,10])]:
            words = token_words([" result", " did", " not", " change"], [0,1,2,3], 3-offset, 7-offset)
            parts.append({"offset": offset, "keep": keep, "raw": "raw",
                          "segments": [{"id": 0, "text": "result did not change", "words": words}]})
        self.assertEqual([r["text"] for r in normalize(parts, "video", 0, 10)], ["result did", "not change"])


class AuthoringCase(unittest.TestCase):
    setUp = test_workflow.RunCase.setUp

    def test_performance_cache_excludes_private_source_and_resumed_timings(self):
        settings = dict(engine="zipformer", model_sha256={}, versions={}, language="ru", cpu_budget=2,
                        jobs=1, batch_size=0, vad=True, chunk=60, overlap=4, ffmpeg_version="ffmpeg",
                        machine=machine(), model="private/model")
        timing = dict(new_windows=2, reused_windows=0, realtime_factor=.12)
        name = "evidence/asr/example/index.json"
        data = {"range":[20,140], "source":"private.mp4", "timing":timing, "settings":settings}
        with patch.dict(os.environ, {"DIGEST_VIDEO_CACHE": str(self.root / "cache")}):
            write(self.root / name, data)
            performance_profile(self.root, name)
            rows = performance_profile(self.root)["profiles"]
            self.assertEqual(rows[0]["sample_seconds"], 120)
            self.assertNotIn("private", str(rows))
            timing["reused_windows"] = 1
            write(self.root / name, data)
            with self.assertRaises(ValueError):
                performance_profile(self.root, name)

    def test_locator_beyond_verified_attachment_length(self):
        notes = self.root / "notes.txt"
        notes.write_text("One line")
        register(self.root, "notes", notes)
        manifest = self.root / "content/manifest.json"
        data = read(manifest)
        data["evidence"] = extract(self.root, "notes")["files"]
        write(manifest, data)
        path = self.root / "content/topics/method.md"
        path.write_text(path.read_text() + "\n[Line 9](source:notes#line=9)")
        self.assertFalse(validate(self.root)["passed"])

    def change_manifest(self, change):
        path = self.root / "content/manifest.json"
        value = read(path)
        change(value["topics"][0]["blocks"])
        write(path, value)

    def test_specific_time_in_each_source(self):
        path = self.root / "publication/reading.md"
        text = path.read_text()
        for bad in ["[00:05](source:video#t=5)", "[00:05](source:video#t=45)",
                    "[00:45](source:video#t=45&t=5)", "[00:45](source:video#page=45)"]:
            path.write_text(text.replace("[Source](source:video#t=45)", bad))
            self.assertFalse(validate(self.root)["passed"], bad)

    def test_two_distant_intervals_require_two_citations(self):
        self.change_manifest(lambda bs: bs[0]["sources"].append({"source":"video", "start":50, "end":55}))
        self.assertFalse(validate(self.root)["passed"])
        for name in ("publication/reading.md", "content/topics/method.md"):
            path = self.root / name
            path.write_text(path.read_text().replace("An explanation.", "An explanation. [00:51](source:video#t=51)"))
        self.assertTrue(validate(self.root)["passed"])

    def test_page_and_cell(self):
        ref = parse_citation("source:slides#page=4")
        self.assertFalse(matches(ref, "source:slides#page=40"))
        self.assertFalse(matches(ref, "source:slides#slide=4"))
        cell = parse_citation("source:book#sheet=Sheet%201&cell=B2")
        self.assertTrue(matches(cell, "source:book#cell=B2&sheet=Sheet%201"))
        self.assertFalse(matches(cell, "source:book#cell=B2&sheet=Sheet%202"))

    def test_adjacent_intervals_do_not_share_a_boundary_citation(self):
        first = {"source":"video", "start":0, "end":45}
        point = {"source":"video", "start":45, "end":45}
        self.assertFalse(matches(first, "source:video#t=45"))
        self.assertTrue(matches(point, "source:video#t=45"))

    def test_missing_transcript_provenance(self):
        path = self.root / "run.json"
        write(path, dict(read(path), schema_version=2))
        record_agreement(self.root, agreement("local"))
        manifest = self.root / "content/manifest.json"
        name = "evidence/asr/example/segments.jsonl"
        write(manifest, dict(read(manifest), evidence=[name]))
        dump_lines(self.root / name, [dict(source="video", id="s1", start=0, end=3, text="word")])
        write((self.root / name).with_name("index.json"), {})
        self.assertTrue(any("provenance" in e for e in validate(self.root)["errors"]))

    def test_excerpt_excludes_earlier_links(self):
        run = read(self.root / "run.json")
        run["scope"] = [5, 60]
        write(self.root / "run.json", run)
        write(self.root / "review/coverage.json",
              [{"start":5, "end":60, "kind":"content", "blocks":["method", "limit"]}])
        self.assertFalse(validate(self.root)["passed"])

    def test_unmapped_block_or_silence_only(self):
        for row in ({"kind":"silence"}, {"kind":"content", "blocks":["method"]}):
            write(self.root / "review/coverage.json", [dict(row, start=0, end=60)])
            self.assertFalse(validate(self.root)["passed"])

    def test_changed_attachment_cannot_reuse_old_extract(self):
        notes = self.root / "notes.txt"
        notes.write_text("Old")
        register(self.root, "notes", notes)
        data = read(self.root / "content/manifest.json")
        data["evidence"] = extract(self.root, "notes")["files"]
        write(self.root / "content/manifest.json", data)
        self.assertTrue(validate(self.root)["passed"])
        notes.write_text("New")
        register(self.root, "notes", notes)
        self.assertFalse(validate(self.root)["passed"])

    def test_passage_overlaps_and_stale_index(self):
        path = "evidence/asr/example/segments.jsonl"
        dump_lines(self.root / path, [dict(source="video", id=f"s{i}", start=i, end=i+2, text=str(i),
                                          words=[{"word":"private metadata"}]) for i in [0, 2, 4]])
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            passage(self.root, path, 1, 4)
        self.assertEqual(result.getvalue(), "s0\t0.00\t2.00\t0\ns2\t2.00\t4.00\t2\n")
        write((self.root / path).with_name("index.json"), {"source":"video", "source_sha256":"old"})
        with self.assertRaises(ValueError):
            passage(self.root, path, 1, 4)

    def test_agreement_must_match_source_and_scope(self):
        path = self.root / "run.json"
        run = read(path)
        run["schema_version"] = 2
        write(path, run)
        with self.assertRaises(ValueError):
            record_agreement(self.root, agreement("unspecified"))
        record_agreement(self.root, agreement("local"))
        run = read(path)
        self.assertEqual(run["agreement"]["video_sha256"], sha(self.root / "source.txt"))
        run["scope"] = [0, 51]
        write(path, run)
        self.assertTrue(any("media choice" in e for e in validate(self.root)["errors"]))

    @unittest.skipUnless(shutil.which("pandoc") and shutil.which("typst"), "Requires Pandoc and Typst")
    def test_new_run_index_and_restyle(self):
        path = self.root / "run.json"
        run = read(path)
        run["schema_version"] = 2
        write(path, run)
        record_agreement(self.root, agreement("local"))
        for name in ("publication/reading.md", "content/topics/method.md"):
            f = self.root / name
            f.write_text(f.read_text().replace("[Source]", "[00:00]", 1).replace("[Source]", "[00:45]"))
        manifest = self.root / "content/manifest.json"
        data = read(manifest)
        data["evidence"] = ["evidence/log.json"]
        write(self.root / data["evidence"][0], {"source":"video", "source_sha256":sha(self.root / "source.txt")})
        write(manifest, data)
        self.assertFalse(validate(self.root)["passed"])
        data["topics"][0]["keywords"] = ["term", "условие"]
        write(manifest, data)
        build(self.root)
        output = self.root / "output"
        self.assertIn("условие", (output / "index.md").read_text(encoding="utf-8"))
        hashes = [sha(output / f) for f in ["index.md", "topics/method.md", "digest.pdf"]]
        build(self.root, size=13)
        self.assertEqual(hashes[:2], [sha(output / f) for f in ["index.md", "topics/method.md"]])
        self.assertNotEqual(hashes[2], sha(output / "digest.pdf"))
        self.assertEqual(release(self.root)["state"], "draft")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
class MediaCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.video = self.root / "test.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=10:d=6",
                        "-itsoffset", "2", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:d=4",
                        "-c:v", "ffv1", "-c:a", "pcm_s16le", str(self.video)], check=True)
        init(SimpleNamespace(work=self.root, video=self.video, start=0, end=None, language="en", ffprobe="ffprobe"))

    def test_delayed_tone_in_full_and_excerpt_audio(self):
        for begin in [0, 1, 3]:
            wav, _ = audio(self.root, start=begin, end=5)
            with wave.open(str(wav), "rb") as reader:
                self.assertAlmostEqual(reader.getnframes()/reader.getframerate(), 5-begin, places=2)
                self.assertFalse(any(reader.readframes(max(0, 2-begin)*16000)))
                self.assertTrue(any(reader.readframes(1600)))

    def test_pts_batch_and_crop(self):
        from PIL import Image
        results = frames(self.root, [1.01, 2.52, 1.01], width=400)
        self.assertEqual(len(results), 2)
        record = results[0]["files"][2]
        frame = read(self.root / record)
        self.assertAlmostEqual(frame["time"], 1.1)
        self.assertTrue(frames(self.root, [1.01], width=400)[0]["cached"])
        enlarged = crop(self.root, record, [10, 5, 160, 80], width=800)
        image, info = [self.root / f for f in enlarged["files"]]
        with Image.open(image) as result:
            self.assertEqual(result.size, (800,400))
        self.assertEqual(read(info)["time"], frame["time"])
        self.assertEqual(read(info)["original_sha256"], sha(self.root / frame["original"]))
        with self.assertRaises(ValueError):
            crop(self.root, record, [300, 5, 100, 10])
        with self.assertRaises(ValueError):
            frames(self.root, [6])

    def test_nonzero_clock_origin(self):
        shifted = self.root / "shifted.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.video), "-c", "copy",
                        "-output_ts_offset", "7", str(shifted)], check=True)
        work = self.root / "shifted"
        result = init(SimpleNamespace(work=work, video=shifted, start=0, end=None, language="en", ffprobe="ffprobe"))
        self.assertAlmostEqual(result["scope"][1], 6.0, places=2)
        record = read(work / frames(work, [1.01], width=400)[0]["files"][2])
        self.assertAlmostEqual(record["time"], 1.1)
        self.assertAlmostEqual(record["pts_time"], 8.1)

    def test_small_digit_change_on_static_screen(self):
        from PIL import Image, ImageChops, ImageDraw
        for i, digit in enumerate(("1", "9")):
            picture = Image.new("RGB", (640, 360), "white")
            ImageDraw.Draw(picture).text((40, 100), "threshold = 0." + digit, fill="black", font_size=22)
            picture.save(self.root / f"digit-{i}.png")
        path = self.root / "digits.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-framerate", "1", "-i", str(self.root / "digit-%d.png"),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
        work = self.root / "digits"
        init(SimpleNamespace(work=work, video=path, start=0, end=None, language="en", ffprobe="ffprobe"))
        copies = []
        for op in frames(work, [0,1], width=320):
            region = crop(work, op["files"][2], [30, 80, 200, 60], width=800)
            with Image.open(work / region["files"][0]) as image:
                copies.append(image.convert("L"))
        diff = ImageChops.difference(*copies)
        self.assertGreater(diff.getextrema()[1], 150)
        self.assertEqual(diff.size, (800,240))

    def test_clips_bound_to_agreement(self):
        for mode in [None, "local"]:
            if mode:
                record_agreement(self.root, agreement(mode))
            with self.assertRaises(ValueError):
                clip(self.root, 1, 3)
        record_agreement(self.root, agreement("clips"))
        with self.assertRaises(ValueError):
            clip(self.root, 0, 6)
        files = clip(self.root, 2, 4)["files"]
        evidence = read(self.root / files[1])
        self.assertTrue(evidence["has_audio"])
        self.assertAlmostEqual(evidence["offset"], 2)
        self.assertAlmostEqual(evidence["duration"], 2, delta=.1)
        self.assertEqual(evidence["sha256"], sha(self.root / files[0]))


if __name__ == "__main__":
    unittest.main()
