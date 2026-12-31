"""動画からの音声の取り出しと、音声付きノートの往復。"""

import io
import json
import subprocess
import time
import unittest
from unittest.mock import patch

from . import support
import config
import jobs as s


@unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
class Video(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)

    def receive(self, ext="mp4", sound=True):
        path = self.root / ("demo." + ext)
        subprocess.run(
            [
                config.FFMPEG,
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=320x180:r=10",
                "-f",
                "lavfi",
                "-i",
                "sine=f=440",
                "-t",
                "3",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                *([] if sound else ["-an"]),
                str(path),
            ],
            check=True,
        )
        raw = path.read_bytes()
        status, ref = s.register(path.name, len(raw))
        self.assertEqual(status, 201)
        j = s.store.items[ref["id"]]
        self.assertEqual(s.upload(j, io.BytesIO(raw), len(raw)), 200)
        for _ in range(200):
            with s.lock:
                if j["id"] not in s.receiving.stops:
                    break
            time.sleep(0.05)
        self.assertNotIn(j["id"], s.receiving.stops)
        d = s.directory(j)
        self.assertFalse((d / "incoming").exists())
        self.assertFalse((d / "extract.mp3").exists())
        return j, d

    def test_first_audio_only_and_expiry(self):
        for ext in ("MKV", "mov", "mp4"):
            with self.subTest(ext=ext):
                j, d = self.receive(ext)
                self.assertEqual(j["state"], "queued")
                shown = subprocess.run(
                    [config.FFMPEG, "-hide_banner", "-i", str(d / "source")], capture_output=True
                ).stderr.decode()
                self.assertEqual(shown.count("Stream #"), 1)
                self.assertIn(": Audio: mp3", shown)
                self.assertAlmostEqual(j["duration"], 3, delta=0.2)
                self.assertNotEqual(j["audioFingerprint"], j["extractedFingerprint"])
                s.update(
                    j,
                    state="done",
                    finished=time.time(),
                    created=time.time() - 3 * 86400 - 1,
                )
                s.tick()
                self.assertFalse((d / "source").exists())

    def test_unknown_duration_over_limit_fails(self):
        duration = s.audio_files.duration
        with (patch.object(s.audio_files, "longest", return_value=1),
              patch.object(s.audio_files, "duration", lambda path: None if path.name == "incoming" else duration(path))):
            j, folder = self.receive()
        self.assertEqual(j["state"], "failed")
        self.assertIn("長すぎ", j["error"])
        self.assertFalse((folder / "source").exists())

    def test_video_without_sound(self):
        j, d = self.receive(sound=False)
        self.assertTrue(s.info(j)["videoError"])
        self.assertEqual(j["state"], "failed")
        self.assertFalse((d / "source").exists())
        self.assertEqual(s.operate(j, "restart"), 409)
        self.assertIn("音声", s.info(j)["error"])

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_portable_audio(self):
        job, d = self.receive("mkv")
        (d / "result").write_text("[0:00:00]\nテスト\n")
        (d / "speakers").write_text(
            json.dumps([dict(start=0, end=2, original="テスト", speaker="話者1")])
        )
        s.complete(job)
        mp3 = (d / "source").read_bytes()
        url = support.serve(self)
        with support.sync_playwright() as w:
            b = w.chromium.launch(channel="chrome", args=["--mute-audio"])
            p = b.new_page(locale="ja-JP", viewport=dict(width=390, height=844))
            p.set_default_timeout(20000)
            support.sign_in(p, url)
            p.click("#list .name")
            p.locator("#sections textarea").first.fill("確認済み")
            p.click("#saveMenu")
            with p.expect_download() as dl:
                p.click("#exportAudio")
            bundle = self.root / "saved.voicenote"
            dl.value.save_as(bundle)
            raw = bundle.read_bytes()
            self.assertEqual(raw[:8], b"VNOTE01\n")
            self.assertEqual(raw[12 + int.from_bytes(raw[8:12], "little") :], mp3)
            p.close()
            s.operate(job, "delete")
            s.tick()
            self.assertFalse(d.exists())
            p = b.new_page(locale="ja-JP", viewport=dict(width=375, height=812))
            p.set_default_timeout(20000)
            support.sign_in(p, url)
            p.set_input_files(
                "#noteFile",
                dict(
                    name="corrupt.voicenote",
                    mimeType="application/octet-stream",
                    buffer=raw[:-1],
                ),
            )
            p.locator("#notice", has_text="読み取れません").wait_for()
            self.assertFalse(s.store.items)
            p.set_input_files("#noteFile", bundle)
            with patch.object(
                s.note_archive, "unpack", wraps=s.note_archive.unpack
            ) as received:
                p.click("#importApply")
                p.wait_for_selector("#reader[open]")
                received.assert_called_once_with(raw[12 : -len(mp3)])
            self.assertEqual(
                p.locator("#sections textarea").first.input_value(), "確認済み"
            )
            p.locator("#sections .transport > button:enabled").first.wait_for()
            self.assertGreater(p.locator("#reviewAudio").evaluate("a=>a.duration"), 2)
            p.locator("#sections .transport > button").first.click()
            audio = p.locator("#reviewAudio")
            for _ in range(40):
                if audio.evaluate("a=>a.currentTime>0"):
                    break
                p.wait_for_timeout(50)
            self.assertGreater(audio.evaluate("a=>a.currentTime"), 0)
            p.reload()
            p.click("#list .name")
            p.locator("#sections .transport > button:enabled").first.wait_for()  # 開き直しても、音声が残る
            self.assertGreater(p.locator("#reviewAudio").evaluate("a=>a.duration"), 2)
            self.assertEqual(len(s.store.items), 1)
            b.close()


if __name__ == "__main__":
    unittest.main()
