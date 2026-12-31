"""ノートの書き出しと読み込み。"""

import json
import io
import hashlib
import wave
import time
import unittest
from unittest.mock import patch

from . import support
import jobs as s
import note_archive
import note_store


class Archive(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        audio = io.BytesIO()
        with wave.open(audio, "wb") as f:
            f.setnchannels(2)
            f.setsampwidth(2)
            f.setframerate(48000)
            f.writeframes(bytes(24 * 48000 * 4))
        self.audio = audio.getvalue()
        _, data = s.register("会議.wav", len(self.audio))
        self.job = s.store.items[data["id"]]
        d = s.directory(self.job)
        self.assertEqual(
            s.upload(self.job, io.BytesIO(self.audio), len(self.audio)), 200
        )
        (d / "result").write_text(
            "[0:00:01]\n原文\n\n[0:00:12]\n報告\n\n―――\n録音（0:00:20）\n"
        )
        (d / "speakers").write_text(
            json.dumps(
                [
                    dict(
                        start=1.25,
                        end=11.78,
                        original="原文",
                        speaker="話者1",
                        cues=[[1, 1.25, 4], [2, 5, 10]],
                    ),
                    dict(start=12, end=20, original="報告", speaker="話者2"),
                ]
            )
        )
        self.custom = "custom-" + "a" * 16
        (d / "minutes").write_text("決定事項\n承認")
        (d / self.custom).write_text("独自の文書")
        s.complete(self.job)
        version = note_store.update(
            d, dict(version="0", changes={"0": "修正後"}, speakers={"0": "田中"})
        )
        s.update(
            self.job,
            version=version,
            records={
                "minutes": dict(name="議事録", version="0", model="m", finished=self.job["finished"]),
                self.custom: dict(name="説明会", version=version, model="m", finished=self.job["finished"]),
            },
        )
        self.raw = note_archive.pack(d, s.info(self.job))

    def test_fingerprint_at_upload_and_after_expiry(self):
        chunks = [self.audio[:4194304], self.audio[4194304:]]
        expected = (
            "sha256-4m-v1:"
            + hashlib.sha256(
                b"".join(hashlib.sha256(b).digest() for b in chunks)
            ).hexdigest()
        )
        self.assertEqual(json.loads(self.raw)["audioFingerprint"], expected)
        with patch.object(s.time, "time", return_value=time.time() + 3 * 86400 + 10):
            s.tick()
        self.assertFalse((s.directory(self.job) / "source").exists())
        self.assertEqual(s.info(self.job)["audioFingerprint"], expected)
        legacy = json.loads(self.raw)
        del legacy["audioFingerprint"]
        _, restored = s.import_note(
            note_archive.unpack(json.dumps(legacy).encode())
        )
        self.assertNotIn("audioFingerprint", restored)

    def test_last_second_of_day_roundtrip(self):
        data = json.loads(self.raw)
        row = data["parts"][-1]
        row.update(start=86399, end=86400, cues=[[1, 86399, 86400]])
        restored = note_archive.unpack(json.dumps(data).encode())
        code, view = s.import_note(restored)
        self.assertEqual(code, 201)
        folder = s.directory(s.store.items[view["id"]])
        saved = json.loads(note_archive.pack(folder, view))["parts"][-1]
        self.assertEqual(saved["end"], 86400)
        self.assertEqual(saved["cues"], row["cues"])
        row["end"] = note_archive.LAST_TIMESTAMP + 1
        with self.assertRaises(ValueError):
            note_archive.unpack(json.dumps(data).encode())

    def test_review_mark_roundtrip(self):
        row = dict(id=0, time=12.0, end=14.5, place=2, review="cough")
        data = dict(json.loads(self.raw), doubts=[row])
        status, view = s.import_note(note_archive.unpack(json.dumps(data).encode()))
        self.assertEqual(status, 201)
        folder = s.directory(s.store.items[view["id"]])
        self.assertEqual(json.loads(note_archive.pack(folder, view))["doubts"], [row])
        for change in (dict(end=10), dict(review="unknown"), dict(place=4), dict(text="追加"), dict(end=True)):
            data["doubts"] = [dict(row, **change)]
            with self.assertRaises(ValueError):
                note_archive.unpack(json.dumps(data).encode())

    def test_omitted_sound_becomes_a_section_and_roundtrips(self):
        import note_service

        row = dict(id=0, time=12.0, end=14.5, place=2, text="お待ちください", heard=2)
        data = dict(json.loads(self.raw), doubts=[row])
        for change in (dict(end=10), dict(heard=0), dict(heard=True), dict(text=""), dict(review="cough")):
            with self.assertRaises(ValueError):
                note_archive.unpack(json.dumps(dict(data, doubts=[dict(row, **change)])).encode())
        _, view = s.import_note(note_archive.unpack(json.dumps(data).encode()))
        job = s.store.items[view["id"]]
        folder, note = s.directory(job), note_service.Note(job)
        self.assertEqual(json.loads(note_archive.pack(folder, view))["doubts"], [row])
        before = note.read()
        with self.assertRaises(note_service.Stale):
            note.use_doubt(0, "old")
        self.assertEqual(len(note.read()["doubts"]), 1)
        made = note.use_doubt(0, before["version"])
        after = note.read()
        i = made["index"]
        self.assertEqual((after["parts"][i]["text"], after["parts"][i]["original"], after["doubts"]), ("お待ちください", "", []))
        self.assertEqual([p["text"] for p in after["parts"] if p["original"]], [p["text"] for p in before["parts"]])
        self.assertEqual([p["refs"] for p in after["parts"] if p["original"]], [p["refs"] for p in before["parts"]])  # 引用は動かない
        again = note_archive.unpack(note_archive.pack(folder, s.info(job)))
        _, view = s.import_note(again)
        back = note_service.Note(s.store.items[view["id"]]).read()["parts"]
        self.assertEqual([(p["start"], p["text"]) for p in back], [(p["start"], p["text"]) for p in after["parts"]])
        fresh = [dict(start=p["start"], end=p["end"], original=p["original"], text=p["text"], speaker="話者1", **{"from": n}) for n, p in enumerate(back)]
        folder = s.directory(s.store.items[view["id"]])
        note_store.relabel(folder, fresh)  # 話者を分け直しても、足した文と引用は残る
        again = note_store.read(folder)["parts"]
        self.assertEqual([(p["text"], p["refs"]) for p in again], [(p["text"], p["refs"]) for p in back])

    def test_roundtrip(self):
        self.assertNotIn(self.job["id"].encode(), self.raw)
        status, view = s.import_note(note_archive.unpack(self.raw))
        self.assertEqual(status, 201)
        self.assertNotEqual(view["id"], self.job["id"])
        self.assertNotIn("audioExpires", view)
        self.assertAlmostEqual(view["expires"] - time.time(), 14 * 86400, delta=3)
        self.assertTrue(view["outputs"]["minutes"]["stale"])
        self.assertFalse(view["outputs"][self.custom]["stale"])
        job = s.store.items[view["id"]]
        d = s.directory(job)
        self.assertFalse((d / "source").exists())
        self.assertEqual(
            note_store.transcript(d), note_store.transcript(s.directory(self.job))
        )
        self.assertEqual(json.loads(note_archive.pack(d, view)), json.loads(self.raw))
        self.assertEqual(s.operate(job, "minutes", {"kind": "summary", "model": support.MODEL}), 202)

    def test_split_note_roundtrip(self):
        d = s.directory(self.job)
        version = note_store.read(d)["version"]
        where = dict(index=0, at=2, speaker="鈴木")
        version = note_store.update(d, dict(version=version, changes={}, split=where))
        s.update(self.job, version=version)
        raw = note_archive.pack(d, s.info(self.job))
        status, view = s.import_note(note_archive.unpack(raw))
        self.assertEqual(status, 201)
        copy = s.directory(s.store.items[view["id"]])
        self.assertEqual(len(note_store.read(copy)["parts"]), 3)
        self.assertEqual(note_store.transcript(copy), note_store.transcript(d))
        self.assertEqual(json.loads(note_archive.pack(copy, view)), json.loads(raw))

    def test_expiry_and_original_without_speaker_info(self):
        folder = s.directory(self.job)
        (folder / "speakers").unlink()
        (folder / "changes").unlink()
        s.update(self.job, version="0")
        raw = note_archive.pack(folder, s.info(self.job))
        _, view = s.import_note(note_archive.unpack(raw))
        new = s.directory(s.store.items[view["id"]])
        self.assertEqual(note_store.transcript(folder), note_store.transcript(new))
        self.assertEqual(note_store.read(new)["parts"][1]["speaker"], "")
        with patch.object(s.time, "time", return_value=view["expires"] + 1):
            s.tick()
        self.assertFalse(new.exists())

    def test_reject_malformed(self):
        for edit in (
            dict(format="other"),
            dict(audioFingerprint="invalid"),
            dict(parts=[]),
            dict(documents={"../file": {}}),
            dict(parts=[dict(start=1, end=0, original="text", speaker="")]),
            dict(parts=[dict(start=0, end=float("inf"), original="text", speaker="")]),
            dict(
                parts=[dict(start=0, end=2, original="text", speaker="", rename="A:B")]
            ),
            dict(name="../escape.mp3"),
            dict(size=True),
        ):
            with self.assertRaises(ValueError):
                data = note_archive.unpack(
                    json.dumps(dict(json.loads(self.raw), **edit)).encode()
                )
                s.import_note(data)
            self.assertEqual(len(s.store.items), 1)
            self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_retired_document_kind_becomes_custom(self):
        data = json.loads(self.raw)
        data["documents"]["oldkind"] = dict(data["documents"]["minutes"], name="旧書式")
        _, view = s.import_note(note_archive.unpack(json.dumps(data).encode()))
        self.assertIn("旧書式", [d["name"] for d in view["outputs"].values()])

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_browser(self):
        self.check_browser(self.audio)

    @unittest.skipUnless(
        support.sync_playwright and support.HAS_FFMPEG, "Chrome と ffmpeg が必要"
    )
    def test_wav_playback(self):
        d = s.directory(self.job)
        work = d / "work"
        work.mkdir()
        original = self.job["audioFingerprint"]
        s.audio_files.prepare_playback(d / "source", work)
        self.assertEqual((d / "source").read_bytes(), self.audio)
        s.complete(self.job)
        s.clean_work(self.job)
        self.assertEqual(self.job["audioFingerprint"], original)
        self.assertFalse((d / "source").exists())
        mp3 = (d / "playback.mp3").read_bytes()
        self.assertLess(len(mp3), len(self.audio) // 10)
        self.assertEqual(self.job["playbackBytes"], len(mp3))
        self.check_browser(mp3)

    def test_wav_conversion_failure_keeps_original(self):
        d = s.directory(self.job)
        work = d / "work"
        work.mkdir()
        with patch.object(s.audio_files.subprocess, "run", side_effect=OSError):
            s.audio_files.prepare_playback(d / "source", work)
        s.complete(self.job)
        self.assertEqual(self.job["state"], "done")
        self.assertNotIn("extractedFingerprint", self.job)
        self.assertEqual((d / "source").read_bytes(), self.audio)

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_enter_starts_another_speaker(self):
        url = support.serve(self)
        with support.sync_playwright() as w:
            p = w.chromium.launch(channel="chrome", args=["--mute-audio"]).new_page(locale="ja-JP")
            p.set_default_timeout(20000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            support.sign_in(p, url)
            p.click("#list .name")
            fields, names = p.locator("#sections textarea"), p.locator("#sections .speaker b")
            p.locator("#sections .transport > button:enabled").first.wait_for()
            count = fields.count()
            fields.first.fill("こちらで進めます。はい、分かりました。")
            first = names.first.text_content()
            fields.first.evaluate("e=>e.setSelectionRange(9,9)")
            # 日本語の変換を Enter で確定しても、分かれない。
            keys = p.context.new_cdp_session(p)
            keys.send("Input.imeSetComposition", dict(text="では", selectionStart=2, selectionEnd=2))
            enter = dict(key="Enter", code="Enter")
            keys.send("Input.dispatchKeyEvent", dict(enter, type="rawKeyDown", windowsVirtualKeyCode=229))
            keys.send("Input.insertText", dict(text="では"))
            keys.send("Input.dispatchKeyEvent", dict(enter, type="keyUp", windowsVirtualKeyCode=13))
            self.assertEqual(fields.first.input_value(), "こちらで進めます。でははい、分かりました。")
            self.assertEqual(fields.count(), count)
            p.keyboard.press("Backspace")
            p.keyboard.press("Backspace")
            p.keyboard.press("Shift+Enter")  # 分けずに改行だけ
            self.assertEqual(fields.count(), count)
            p.keyboard.press("Backspace")
            p.keyboard.press("Enter")
            p.wait_for_function("n=>document.querySelectorAll('#sections textarea').length===n", arg=count + 1)
            self.assertEqual(fields.nth(0).input_value(), "こちらで進めます。")
            self.assertEqual(fields.nth(1).input_value(), "はい、分かりました。")
            self.assertNotEqual(names.nth(1).text_content(), first)
            # 帯の色も、分けた 2 人それぞれの印と同じになる。
            pairs = p.evaluate("""()=>{const c=document.querySelector('#voices'),g=c.getContext('2d');
              return [0,1].map(i=>{const q=note.parts[i],t=(q.start+q.end)/2/$('reviewAudio').duration;
              const d=g.getImageData(Math.round(c.width*t),4,1,1).data;
              return [`rgb(${d[0]}, ${d[1]}, ${d[2]})`,getComputedStyle(document.querySelectorAll('#sections .speaker')[i],'::before').backgroundColor]})}""")
            for strip, mark in pairs:
                self.assertEqual(strip, mark)
            self.assertNotEqual(pairs[0], pairs[1])
            self.assertTrue(fields.nth(1).evaluate("e=>e===document.activeElement&&e.selectionStart===0"))
            p.keyboard.type("ええ、")
            p.locator("#saved", has_text="保存済み").wait_for()
            text = note_store.transcript(s.directory(self.job))
            self.assertIn("：\nええ、はい、分かりました。", text)
            fields.nth(1).evaluate("e=>e.setSelectionRange(0,0)")
            p.keyboard.press("Backspace")
            p.wait_for_function("n=>document.querySelectorAll('#sections textarea').length===n", arg=count)
            self.assertEqual(fields.first.input_value(), "こちらで進めます。ええ、はい、分かりました。")
            self.assertEqual(names.first.text_content(), first)
            # もともと別の区間でも、上下とつなげられる。続けて Enter で、元の話者に戻る。
            self.assertFalse(p.locator(".joins button").last.is_visible())
            before, second = fields.nth(1).input_value(), names.nth(1).text_content()
            fields.first.click()
            p.locator(".joins button:visible", has_text="下と結合").click()
            p.wait_for_function("n=>document.querySelectorAll('#sections textarea').length===n", arg=count - 1)
            self.assertTrue(fields.first.input_value().endswith(before))
            p.keyboard.press("Enter")
            p.wait_for_function("n=>document.querySelectorAll('#sections textarea').length===n", arg=count)
            self.assertEqual((fields.nth(1).input_value(), names.nth(1).text_content()), (before, second))
            p.keyboard.press("Backspace")
            p.wait_for_function("n=>document.querySelectorAll('#sections textarea').length===n", arg=count - 1)
            p.reload()
            p.click("#list .name")
            fields.first.wait_for()
            self.assertEqual(fields.count(), count - 1)
            self.assertFalse(errors)

    def check_browser(self, bundled_audio):
        url = support.serve(self)
        with support.sync_playwright() as w:
            b = w.chromium.launch(channel="chrome", args=["--mute-audio"])
            p = b.new_page(locale="ja-JP", viewport={"width": 1120, "height": 850})
            p.set_default_timeout(20000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            support.sign_in(p, url)
            url_backup = url + "/jobs/" + self.job["id"] + "/backup"
            headers = {"X-Voice": "1", "X-Note-Version": "old"}
            self.assertEqual(p.request.get(url_backup, headers=headers).status, 409)
            p.click("#list .name")
            row = p.locator("#sections .section").first
            row.locator(".transport > button:enabled").wait_for()

            def seek(second):
                p.locator("#dockSeek").evaluate(
                    "(e,t)=>{e.value=t;e.dispatchEvent(new Event('input'))}", second
                )

            row.locator(".revert").click()
            p.locator("#dockSeek").focus()
            seek(3)
            self.assertEqual(row.locator("mark").text_content(), "原")
            seek(7)
            self.assertEqual(row.locator("mark").text_content(), "文")
            self.assertFalse(row.locator(".positionHint").is_visible())
            p.locator("#sections textarea").first.fill("保存直前の変更")
            self.assertEqual(row.locator("mark").count(), 0)
            p.locator("#dockSeek").focus()
            seek(7)
            self.assertTrue(row.locator(".positionHint").is_visible())
            p.evaluate("""Object.defineProperty(navigator,'clipboard',{value:{
                writeText:async text=>{window.savedCopy=text}
            }})""")
            p.click("#copyText")
            self.assertIn("保存直前の変更", p.evaluate("window.savedCopy"))
            with p.expect_download() as quick:
                p.click("#saveMenu")
                p.click("#saveText")
            self.assertEqual(
                quick.value.path().read_text(encoding="utf-8-sig"),
                p.evaluate("window.savedCopy"),
            )
            with p.expect_download() as markdown:
                p.click("#saveMenu")
                p.click("#saveMarkdown")
            self.assertTrue(markdown.value.suggested_filename.endswith(".md"))
            saved_md = markdown.value.path().read_text()
            self.assertTrue(saved_md.startswith("---\n"))
            self.assertIn("保存直前の変更", saved_md)
            self.assertIn(f"hs-{self.job['id']}-s1", saved_md)
            p.click("#saveMenu")
            expected = "MP3" if self.job.get("playbackBytes") else "WAV"
            self.assertIn(expected, p.locator("#audioChoice").text_content())
            with p.expect_download() as downloaded:
                p.click("#exportAudio")
            bundle = self.root / "音声付き.voicenote"
            downloaded.value.save_as(bundle)
            raw = bundle.read_bytes()
            self.assertEqual(
                raw[12 + int.from_bytes(raw[8:12], "little") :], bundled_audio
            )
            p.click("#saveMenu")
            with p.expect_download() as download:
                p.click("#exportNote")
            f = self.root / "会議.voicenote"
            download.value.save_as(f)
            self.assertEqual(
                json.loads(f.read_bytes())["parts"][0]["edit"], "保存直前の変更"
            )
            s.update(self.job, created=time.time() - 3 * 86400 - 60)
            s.tick()
            self.assertFalse((s.directory(self.job) / "source").exists())
            self.assertFalse((s.directory(self.job) / "playback.mp3").exists())
            p.evaluate("refresh()")
            p.wait_for_selector("#relink")
            p.set_input_files("#original", bundle)
            p.locator("#sections .transport > button:enabled").first.wait_for()
            self.assertAlmostEqual(
                p.locator("#reviewAudio").evaluate("a=>a.duration"), 24, delta=0.1
            )
            p.click("#back")
            p.click("#list .trash")
            with p.expect_response(lambda r: r.request.method == "DELETE"):
                p.click("#yes")
            s.tick()
            p.wait_for_selector("#none", state="visible")
            self.assertFalse(s.store.items)
            p.set_viewport_size({"width": 375, "height": 812})
            p.set_input_files("#noteFile", f)
            p.click("#importApply")
            p.wait_for_selector("#reader[open]")
            self.assertEqual(
                p.locator("#sections textarea").first.input_value(), "保存直前の変更"
            )
            self.assertEqual(
                p.locator("#sections .speaker b").first.text_content(), "田中"
            )
            self.assertTrue(p.is_visible("#relink"))
            self.assertTrue(
                p.locator("#sections .transport > button").first.is_disabled()
            )
            requests = []
            p.on(
                "request",
                lambda r: requests.append(r.method) if r.method != "GET" else None,
            )
            # Unchanged length, name and metadata cannot cover up one changed byte.
            p.set_input_files(
                "#original",
                dict(
                    name="会議.wav", mimeType="audio/wav", buffer=self.audio[:-1] + b"x"
                ),
            )
            p.locator("#audioNote", has_text="一致しません").wait_for()
            self.assertTrue(
                p.locator("#sections .transport > button").first.is_disabled()
            )
            p.set_input_files(
                "#original",
                dict(name="改名.wav", mimeType="audio/wav", buffer=self.audio),
            )
            p.locator("#relink").wait_for(state="hidden")
            self.assertTrue(p.locator("#sections .transport > button").first.is_enabled())
            self.assertTrue(
                p.locator("#reviewAudio").evaluate('a=>a.src.startsWith("blob:")')
            )
            self.assertEqual(requests, [])

            self.assertEqual(p.locator("#documentTabs button:not(.tabDrop)").count(), 2)
            p.click("#docsTab")
            p.click("#minutesTab")
            p.locator("#minutesText", has_text="決定事項").wait_for(state="visible")
            p.click("#saveMenu")
            with p.expect_download() as dl:
                p.click("#saveText")
            self.assertEqual(
                dl.value.path().read_text(encoding="utf-8-sig"), "決定事項\n承認"
            )
            p.click("#back")
            p.wait_for_selector("#list .name")
            self.assertLessEqual(
                p.evaluate("document.documentElement.scrollWidth"), 375
            )
            p.set_input_files("#noteFile", bundle)
            p.click("#importApply")
            p.wait_for_selector("#reader[open]")
            p.locator("#sections .transport > button:enabled").first.wait_for()
            self.assertAlmostEqual(
                p.locator("#reviewAudio").evaluate("a=>a.duration"), 24, delta=0.1
            )
            self.assertFalse(errors)
            b.close()


if __name__ == "__main__":
    unittest.main()
