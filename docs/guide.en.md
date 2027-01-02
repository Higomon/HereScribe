# HereScribe guide

[Back to README](../README.en.md)

## Who this is for

This app is for **people who must not disclose what they hear at work: in medicine, law, social care, counselling, government, HR, research or journalism, for example**. It suits you especially if:

- You want correction, summaries and minutes, not just transcription, without using a cloud AI
- You have a Mac with Apple silicon and mainly transcribe Japanese
- You record on a phone or voice recorder while you are out, and want your own Mac to do the processing
- You can wait longer to have a finished recording checked by more than one speech recognizer
- You want to divide a full day of recording into work and private parts
- You want an AI agent to do the installation, without Docker or signing up somewhere to download models

Other apps can also transcribe on your own computer, and one of them will suit you better in these cases. Some also offer cloud AI, so check the settings before using them for recordings that must stay private.

| What you want | Try |
|---|---|
| Dictate into any app as you speak | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** |
| See the text live during a meeting | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)**, [Meetily](https://github.com/Zackriya-Solutions/meetily) |
| Use Linux, or Windows without an NVIDIA GPU | [Vibe](https://github.com/thewh1teagle/vibe) |
| Use it with several people and share notes | [Speakr](https://github.com/murtaza-nasir/speakr) |
| Transcribe languages other than Japanese and English | [TranscriptionSuite](https://github.com/homelab-00/TranscriptionSuite) |

The descriptions of other apps come from their own documentation as of December 2026. Accuracy was compared with two other apps on short read speech only (see Accuracy below), not on meetings. For English, this app has only been checked with read speech and short synthetic audio, not real meetings.

### How recordings and text are handled

- **Where audio goes:** audio waits in `Downloads/HereScribe/1_Unprocessed` and moves to `2_Processed` when it is done. Both folders are made for you, and files are named by date, time and title. To keep audio somewhere else, such as an external drive, choose a folder under **Settings** → **Audio folder**. If the display language is Japanese, the folders are named `1_未処理` and `2_処理済`. Changing the language renames them only while they are empty
- **Encryption:** audio and text are stored unencrypted. The Mac’s own FileVault can protect them
- **Deletion:** by default, notes stay until you delete them. You can have them deleted automatically, for example after 30 days, in the app's settings
- **Where you save:** if you save or automatically export files to a Dropbox or iCloud folder, their contents go to the cloud
- **AI agents:** HereScribe does not return audio, transcripts, documents, note titles, recording file names, meeting material names or contents, extracted terms or corrected words. An agent does see the file path you give it and any file it opens itself
- **Sending from a phone:** the original recording stays on the phone until you delete it

## Requirements

- A Mac with Apple silicon, **16 GB of memory or more**, running macOS 14 or later
- Or a Windows PC with an NVIDIA GPU (8 GB of GPU memory or more). This is experimental. See [windows.md](windows.md) (in Japanese). The rest of this page is about the Mac
- What you can do depends on the memory of your Mac. `install.sh` checks it before downloading anything and picks an AI model that fits. You can also see it in the app under **Settings** → **AI for text**

  | Memory | Transcription | AI correction and documents | Longest single recording |
  |---|---|---|---|
  | 64 GB or more (tested on 64 GB and 256 GB) | Yes | Yes, large model | about 34 hours |
  | 32 GB | Not tested | Large model (by calculation) | about 17 hours |
  | 16–24 GB | Not tested | Small model (by calculation; 5.7% errors on Japanese read speech, against 4.6% for the large one) | about 8–12 hours |
  | 8 GB | Not supported | No | — |

- 8 GB is not supported because transcription alone uses up to about 5 GB, which leaves too little room for macOS (not tried on a real 8 GB Mac)
- The longest length is calculated from measured memory use. Split anything longer. One hour of audio took about 6 minutes on an M5 Max and about 12 minutes on an M3 Ultra. Work is assigned automatically according to the free CPU cores and memory. The longest recording tested is 30 hours, on an M3 Ultra with 256 GB, without AI correction
- There is no fixed limit on file size or number of recordings. The size depends on free disk space, and recordings added together are processed in turn
- Disk space: about 13 GB for the recognition models and components, plus about 5 GB temporarily during installation. The Ollama model needs a further 10–20 GB
- To use it from a phone: [Tailscale](https://tailscale.com/download) on both the Mac and the phone, with the same account
- Homebrew and Python are not required. Neither is an administrator password, with one exception: when Ollama is newly installed, Ollama itself asks for it once to register the `ollama` command

## Usage

Double-click 「HereScribe」 (HereScribe) on your desktop, and the app appears in your browser. Deleting the icon does not delete any recordings or transcripts: search for 「HereScribe」 in Spotlight to open the app, and turn on **Desktop icon** in Settings to put it back. If your desktop syncs through iCloud, the icon may also show up on your other Macs, but it will not work there. Use the gear (Settings) at the top right to switch the language. Drop in a recording and press **Start transcription**. The app runs in the background without a window, so processing continues even if you close the browser. To quit, choose **Quit HereScribe** at the bottom of Settings.

**Start at login:** turn on **Start at login** under Settings → Startup (off by default). HereScribe starts in the background without opening its page. It starts after you log in, not when the computer is merely switched on. It never shows a window or a Dock icon. To open the page, use the 「HereScribe」 icon or Spotlight.

If you close the browser page, open 「HereScribe」 again. Typing the URL directly does not work, because the app uses a new key each time it starts. See [how your data is protected](SECURITY.md#守っていること) (in Japanese).

### Meeting materials

Whenever you create minutes, a summary, a report or another document, HereScribe automatically checks names, terms, dates and figures against the materials attached to that note. Adding or removing a file takes effect the next time you create a document. Your existing documents and transcript stay as they are.

HereScribe reads PDF, Word (`.docx`), PowerPoint (`.pptx`) and Excel (`.xlsx`) files. It uses the pages and sheets it can read and skips files such as image-only PDFs. If there’s no readable text, it creates the document without materials.

- **With a recording** — Select one recording. Under **Meeting materials**, choose **Add** or drop one or more files onto the page. Select **Start transcription**.
- **Later** — Open **Meeting materials** in the note and select **Add**. That’s all you need to do for future documents.
- **To update the transcript as well** — Select **Transcribe again** and choose the sections to redo. If **Merging AI** appears, select a model. Review the results and choose which sections to accept.
- **Review or remove a file** — The list shows each file’s status. **Open** downloads the stored copy. **Remove** deletes the copy, extracted text and terms from the note. The transcript stays as it is.

**Transcript corrections** — The model you choose under **Merging AI** checks the spelling of names and technical terms against your files. Choosing **None (Whisper only)** turns off transcript correction. The model you select under **Create with AI** still uses the materials. You can leave the glossary off.

Expand **Corrections from meeting materials**. Select a time to listen, a word to jump to it in the transcript, or **Undo** to restore just that occurrence.

**What “(from materials)” means** — This label (“（資料より）” in Japanese) follows a date, time or number found in the materials but missing from the speech used for the document. It appears once per value on a line, after the full range if there is one. Recording timestamps, speaker numbers and list numbering are excluded.

- HereScribe normally checks all the speech used for the document. A value mentioned under another topic can therefore go unmarked.
- Under **NEXT MEETING**, HereScribe also checks dates, times and places against the discussion around mentions of the next meeting and the closing remarks. A place must match the text after `Location:`, `Venue:` or `場所：` in the materials exactly. If a detail from the materials is missing from those remarks and the line has no label yet, HereScribe adds one at the end, before any recording timestamps.
- **Business digest** and **Private digest** use only passages relevant to the speech in that category. The sorting step itself uses no materials.

### Finding a conversation and asking local AI

Use **Search** at the bottom to find words in the current transcript, including edits. No AI is needed. The calendar filters by recording date, or the date received if the recording date is unknown. The notes list searches all notes. Opening a note switches to that note. Search and questions cover the entire note even when viewing a business or private excerpt.

Choose **Ask AI**, pick a local model and ask a question such as “What changes did they request for the photo?” This choice leaves the correction and document settings unchanged. HereScribe selects excerpts by keyword and includes nearby conversation. It may miss paraphrases or distant remarks. Open **Context**, click a time to listen from a few seconds earlier, or use **In transcript** to find the original passage.

**Conversation** is where you listen and edit. **Overview** shows an existing summary and excerpts with words suggesting decisions or requests. Open minutes and reports under **Documents**. Use the button marked “…” beside a document to delete it.

### Sorting business and private speech

Open a note and choose **Create with AI → Business/private split**. Choose a mode and click **Start sorting**.

- **Meeting** considers each remark separately. A remark counts as **Private** only if it deals entirely with personal matters. Mixed or unclear remarks are **Unclassified**.
- **Full day** also considers the surrounding conversation. By default, conversations with family count as private even when discussing work. Edit the criteria under **Sorting rules**.

The default is **Meeting**. Recordings of four hours or more and notes with edited sorting rules default to **Full day**. If you have sorted the note before, your previous choice takes priority.

In **Conversation**, open **Business**, **Private** or **Unclassified** to see the counts and remarks. Click a time to listen. Click a label and choose another to move the remark. You can also change **Private** and **Unclassified** labels under **All**.

Click **Undo** to reverse a change right away. Later, click a label marked with a pencil and choose **Restore AI label**. Sorting again keeps your changes. The file for **Unclassified** is called **Unsure**.

For sorted notes, **Minutes** and **Meeting notes** exclude only **Private** remarks from the input. They keep **Unclassified** remarks and any later additions without labels, even with an edited template. Click **Private remarks excluded** to review them. After changing a label, create the document again to apply the change.

For unsorted notes, both documents still use the full transcript. Creating either document adds no labels. If you sorted a note with an earlier version, sort it again to use labels.

The AI makes mistakes. **Check the business file for private talk before sharing it.**

### Saving Markdown and citing a passage

Open a note and choose **Save as file → Markdown (MD)**. The `.md` file contains **the entire edited transcript, even when viewing an excerpt**. Editing or deleting the note later leaves the saved file unchanged.

The YAML front matter lists the note ID, version, recording date and time, speakers, and each passage’s start and end in seconds and citation ID. The Markdown body shows times, speakers and citation IDs alongside the text.

Paste an ID starting with `hs-` into **Search** in the notes list. Click the time to listen. You can also use **Copy citation ID** on a search result or a source below an AI answer. Editing the text preserves the ID. When you split a passage, the first half keeps its ID. After a merge, either ID finds the combined passage. Importing a separate copy creates new IDs.

### Correcting while you listen

Press Space to play or pause. While you are typing in the text, Space works as usual. Press Esc to stop typing, and Space plays again.

Choose what you hear in the player bar, or next to the time of the passage you are playing. Notes always open with Clear voice.

| Sound | What it is |
|---|---|
| Clear voice (default) | Background noise such as traffic and chatter is reduced, and quiet voices are made louder |
| Original | The stored audio before processing. WAV files and videos may be stored as MP3 |

- Clear voice is made on your computer after transcription, or when you open an older note. A one-hour recording takes about 2 minutes on an M5 Max. You hear the original until it is ready, then playback switches over at the same place
- The recording itself is never changed, and transcription does not use this version
- Very quiet voices, or voices that overlap with others, may lose some words. Check important parts in the original as well
- To save this audio on its own, choose **Save as file** → **Clear voice audio (M4A)**. Chrome and Edge let you pick the folder; other browsers use Downloads
- It uses about 20 MB per hour of audio and is deleted together with the recording

### When several speakers are shown as one, or there are too many

- **Fix one place:** put the cursor where the speaker changes and press **Split here** (or Enter). The text splits there and the rest goes to another speaker. Click the name to choose someone else. Use Shift+Enter for a line break without splitting
- **Remove a break:** click the text and use **Join above** or **Join below**, or press Backspace at the very start. The joined text takes the speaker above
- **Redo the whole note:** choose **Speakers** and pick the number of people. **If you know the number, choosing it is more accurate** (in 8 recordings of 2–5 people made from public read speech, the time given to the right speaker rose from 94% to 99% on average). Automatic detection sometimes counts too many people. The transcription is not redone, and your text edits and speaker names are kept. This needs the audio to be still stored. People with similar voices may not be separated correctly even when you give the number

### When names or technical terms are wrong

1. Add the correct spelling to the **Glossary** under **Settings**
2. In the note, choose **Transcribe again** and tick the sections that are wrong. The same button appears when you click the text, and starts with that section ticked. They do not have to be next to each other
3. Check which glossary will be used: your saved one, a file for this time only, or none. You can also add words there
4. When it is done, the current text (struck through in red) and the new text (yellow) are shown together. Listen to the recording and use only the sections you want

Only the ticked sections are transcribed again from the recording. In 28 minutes of public read speech, 16 sections (5 min 43 s in total) took 43 seconds and a single section took 11 seconds (M5 Max). All 15 words added to the glossary were corrected. That was clear read speech, with exactly the misheard words added, so expect less in real meetings. Sections you edited by hand are not replaced unless you tick them. If redoing would drop a whole sentence, the current sentence is kept. This works only while the note still has its audio.

### When a note shows "Possible transcription error"

A cough, sneeze or other noise may have been transcribed as a short reply. Select the time at the top of the note, then **Listen** to play the recording from a few seconds earlier. Edit the text if necessary. **Mark as reviewed** clears only the mark and leaves the text unchanged.

This check runs on new Japanese transcripts with AI correction when all three recognizers and the review models are available. It skips existing notes and selected passages you transcribe again. It can flag real speech, especially quiet or short replies, and can miss errors.

When you create a document, a marked passage is given to the AI as a reply that could not be confirmed, so a cough heard as "yes" does not settle a contract or a promise. Passages you edited or marked as reviewed are treated as ordinary speech. The mark also appears in search results and saved Markdown files.

### When a note shows "Possibly missing"

The AI that merges the results sometimes drops a sentence that had been recognized. The text is therefore checked against what each recognizer heard.

- **Put back into the text:** sentences heard by two or more recognizers
- **Only marked:** sentences heard by a single recognizer. Recognizers sometimes write sentences from silence or noise, so listen to the recording and choose **Add to text** or **Ignore**

Speech that no recognizer caught cannot be found this way. No marks does not mean nothing is missing.

### When a note shows "Sounds left out of the text"

These are sounds that may not be speech and that each recognizer heard differently. Most are noise, but a quiet voice can be among them. Open the list at the top of the note; the most speech-like come first.

- Select the time to play only that sound
- **Add to text** makes it a new section at that time. You can edit its speaker and words right there
- **Ignore** removes it from the list

The list appears for recordings transcribed with this version or later. Sounds that no recognizer turned into words, and stretches judged to contain no voice, are not listed.


## Accuracy

Measured on a small sample. Figures are error rates (characters for Japanese, words for English), so lower is better.

| Merging AI | Japanese read speech | English read speech | Two real meetings, Japanese (rough guide) |
|---|---|---|---|
| `gemma4:31b-nvfp4` (default) | 4.3% | 7.1% | 33.2%, 18.7% |
| `qwen4:35b-a3b-nvfp4` | 5.9% | 8.7% | 35.0%, 18.8% |

We also compared other apps that run on a Mac, using the same read speech: 120 sentences per language that were never used for tuning, one sentence per file. The comparison was run by the author of this app.

| App | Japanese error rate (95% range) | English error rate (95% range) |
|---|---|---|
| **This app** | **3.0%** (2.1–4.0) | **4.3%** (3.2–5.4) |
| This app, without AI correction | 5.1% (4.0–6.2) | 5.9% (4.8–7.1) |
| TranscriptionSuite 1.3.10 (Whisper large-v3) | 5.1% (4.0–6.2) | 5.9% (4.8–7.1) |
| mojiroku (default) | 5.0% (4.0–6.1) | 5.8% (4.7–6.9) |

In the first table, read speech is 200 sentences per language from the public FLEURS dataset, so anyone can repeat it. The meeting figures compare against a draft made by another AI and not fully checked by a person. **Expect far more errors in meetings than in read speech.** See the [comparison with other models](accuracy.md#まとめる-ai-の比較) and the [limits of these tests](accuracy.md#限界) (in Japanese).

## What to expect from real recordings

Results for clear speech in a quiet room and for a real meeting can be very different. Errors, omissions and mixed-up speakers become more likely with:

- hoarse or quiet voices, fast speech, and trailing sentence endings
- people far from the microphone, echoing rooms, air conditioning and paper noise
- several people talking at once, and short interjections
- names of people, places and organizations, technical terms and abbreviations

Where speech cannot be made out, the AI may fill in plausible but wrong words. A sentence that reads well is not necessarily correct.

**Try it first on about five minutes recorded in your usual environment, and judge for yourself whether it is good enough.** Moving the microphone closer to the speakers and adding frequent names to the **Glossary** under **Settings** can help. There is one glossary on the Mac, and it is also used for recordings from your phone, automatic imports, and requests from AI agents. Nothing is added to it without you. Treat the result as a draft, and check numbers, names, negations and decisions against the recording.

## Sending from your phone

You can send recordings from a phone, tablet or another computer while you are out and have your Mac at home process them. The connection uses [Tailscale](https://tailscale.com/) and is not exposed to the internet. Progress and results appear on both the Mac and the phone. Only the iPhone is being tested on real hardware so far.

Tailscale must already be installed on both the Mac and the phone, using the same account. Ask your AI agent to "set it up so I can use it from my phone", or follow these steps:

1. On the Mac, in 「HereScribe」, choose **Settings** → **Phone and PC** → **Add device**. If Tailscale on the Mac is off, the app asks you to turn it on
2. If prompted, enable MagicDNS or Serve in the Tailscale admin console (first time only)
3. Once connected, a QR code appears. **Phone:** scan it with the camera. **Computer:** open the address shown with it, `http://<your Mac's Tailscale name>/`, in a browser. The Mac then shows a 4-digit number; type it on the phone or computer. If you are away from the Mac, scan the QR code on the computer with a registered phone and press **Allow**. After that, just open the address; a bookmark helps
4. The phone then shows **Add to Home Screen**. Keep that page open, tap the button the arrow points to, follow the steps shown, and open the new icon once

From then on, just tap the **HereScribe** icon; you never need to type the address. To see the steps again, open Settings on the phone and choose **Add to Home Screen**. Send a recording with **Choose audio or video**. Save recordings from Voice Memos or other recorder apps to Files first.

- If the page does not open, first check that Tailscale is turned on on that device. On the Mac, Tailscale must be on and 「HereScribe」 must be running If it still does not open, use the second address shown in **Add device** (the one with numbers).
- Keep the page open on the phone until the upload finishes. If it is interrupted, send the recording again. Once it is sent, you can close the page
- Keep the Mac plugged in and 「HereScribe」 running. The Mac does not go to sleep automatically while connected, but closing a laptop's lid stops it. Reopen the app after a restart
- Connected devices are listed under **Phone and PC** on the Mac, with their names and when they were last used. You can remove them one at a time
- If you lose your phone, press **Remove** next to it on the Mac, or **Remove all and turn off** if you are not sure which one it is, and remove it in the Tailscale admin console

The URL is `http://<your Mac's Tailscale name>/`. The browser may say "Not Secure": this means no certificate is used, while Tailscale encrypts the connection. No certificate is used because its name would stay in public logs permanently. **Keep Tailscale on on the phone while you use the app.**

## Automation

Set this up in **Settings → Automation → Transcribe recordings**, in order: source, transcription, documents, notification (**Save transcripts as files** has its own row in Settings). Later steps stay disabled until a source is chosen. It works only while HereScribe is running.

- **Voice recorder**: connect it by USB and register it once. After that, connecting it is enough to transcribe new recordings. Settings → Automation → Transcribe recordings → On the recorder shows which recordings were imported, and you can choose existing ones, or ones whose note you deleted, there. Registered recorders are listed on the first screen with their connection, import progress and free space. You can register as many as you like and connect several at once; they are imported one after another, and with two or more registered, notes show which recorder they came from. They are told apart by their volume ID, not by name, so several “NO NAME” devices are not mixed up; click a name in Settings to change how it is shown. By default, your recordings on the recorder are not changed. If you turn on deleting from the recorder, recordings imported automatically after that are removed once the transcript and audio are safely saved; ones you picked yourself stay. Setting the recorder's clock is on by default for models that take the time from `MRECSET.TXT`; only the date and time are written, once a minute while connected. How to apply the new time depends on the model. See the [instructions for the tested QZT recorder](recorder.md#この機種の録音日時を合わせるには) (in Japanese). The recorder must appear as a disk
- **Clear import history**. Open **On the recorder → Clear import history**, choose entries or use **Select all**, then check the count and confirm. The recorder stays registered, and your audio and notes stay in place. Clearing history is permanent. HereScribe keeps an identifier for each recording to prevent automatic reimport. Files still on the recorder appear as **Manual import** and can be imported individually.
- **New audio in a folder**: on a Mac, recordings that arrive in Downloads by AirDrop are transcribed (on by default). Other audio, such as music saved from a browser, is left alone. If you AirDrop a song (a file with artist and album tags), HereScribe asks first; if you say no, it stays in Downloads. Choose **All audio in the folder** to transcribe everything in a folder you pick. On Windows this is off until you choose a folder
- **Document templates**: summary, minutes, meeting notes, report, next actions, business digest, private digest and your own templates. The two digests sort the recording first, then use only that side to write an overview, review, to-do list, next actions and notes. One is made per recording, leaving out **Unclassified** remarks. **Add a template** takes a name and a description. Templates are stored on this Mac, so documents you create by hand and connected phones use the same ones
  - With the standard **Minutes** template, HereScribe also removes private and unrelated small talk when reviewing the draft. Editing the template turns off this final check
  - **Talks with people outside your organization**: **Meeting notes** is a better fit. **Minutes** may list how work will be done or files handed over as decisions
- **Notification**: when automatically imported recordings are finished, an email is sent through Gmail. It needs a Google app password. Choose a template and edit the subject and body; fields such as `{count}`, `{date}` and `{files}` are inserted with buttons. Audio and transcripts are never sent. Off by default
- **Save transcripts as files**: finished transcripts and documents are saved to a folder as text

**If you include Business/private split in Automation**, HereScribe uses **Full day**. Other automatic documents use only **Business**, even when you create them again. They leave out **Unclassified**. **Private digest** uses only **Private**.

## Using it from an AI agent (MCP)

Register it once, and you can say "Transcribe this recording and write the minutes" without touching the app. It asks you what to do in some cases, such as when the recording already has a note. Minutes and other documents need a local AI model. The app is started if it is not running.

For confidential recordings, use the app itself or an agent that runs on a local LLM. With Claude Code or Codex, what you type and the contents of any file the agent opens are sent to an outside AI.

**An agent on a local LLM:** in an app that supports MCP, such as LM Studio, add this to its MCP settings (often `mcp.json`). Replace `you` with your user name.

```json
{
  "mcpServers": {
    "herescribe": {
      "command": "/Users/you/Library/Application Support/HereScribe/program/scripts/mcp.sh"
    }
  }
}
```

On Windows, use this instead. Replace `you` with your user name.

```json
{
  "mcpServers": {
    "herescribe": {
      "command": "C:\\Users\\you\\AppData\\Local\\HereScribe\\venv\\Scripts\\python.exe",
      "args": ["-X", "utf8", "-IB", "C:\\Users\\you\\AppData\\Local\\HereScribe\\program\\app\\mcp.py"]
    }
  }
}
```

**Claude Code or Codex:** run one of these once.

```bash
claude mcp add --scope user herescribe -- "$HOME/Library/Application Support/HereScribe/program/scripts/mcp.sh"   # Claude Code
codex mcp add herescribe -- "$HOME/Library/Application Support/HereScribe/program/scripts/mcp.sh"                 # Codex
```

On Windows, run one of these in PowerShell.

```powershell
$h = "$env:LOCALAPPDATA\HereScribe"
claude mcp add --scope user herescribe -- "$h\venv\Scripts\python.exe" -X utf8 -IB "$h\program\app\mcp.py"   # Claude Code
codex mcp add herescribe -- "$h\venv\Scripts\python.exe" -X utf8 -IB "$h\program\app\mcp.py"                 # Codex
```

To ask local AI from an editor such as VS Code, choose a model with `list_local_models` and pass `model` and `query` to `ask_notes`. Optionally restrict the search with a note `id` or a recording `date` (YYYY-MM-DD). The default covers all notes.

Pass the returned `key` and the absolute path of an existing, non-synced local `folder` to `note_answer`. Repeat while the state is `running`. To stop, send the key to `cancel_note_question`. Read the answer and sources in the saved text file. An `unsupported` result saves related excerpts alone. An `empty` result means there were no matches. Unclaimed results expire ten minutes after completion. Saved files remain until you delete them.

For search without AI, call `search_notes` with a `query` (words or a citation ID) or `date`. It returns note IDs, versions (`version`), positions and citation IDs (`citation`). Include `folder` to save excerpts as well. To save a full Markdown transcript, call `save_markdown` with the note’s `id` and a destination `folder`. It returns only the file path. The MCP response omits answers and excerpts. Your editor may still send the question or any files it opens to a cloud AI.

To sort a note, call `create_document` with `kind` set to `split`. Choose `meeting` or `day` for `judge`, or omit it to use the same default as the app. Choose `day` to supply sorting rules in `instructions`.

`section_tags` lists counts and section numbers (starting at 1) by label. `manual` lists the sections you changed. `judge` shows the previous choice.

Use `edit_section` with `action` set to `set_tag`. Give `section` or `at_seconds` and set `tag` to `business`, `private` or `unsure`. Use `ai` to remove the manual label and restore the AI label. In `status`, `excluded_private` gives the number of private sections excluded from each document.

An agent can do almost everything you can do in the app.

| You can ask for | Tools |
|---|---|
| Searching conversations, asking local AI, saving answers and stopping questions | `search_notes`, `list_local_models`, `ask_notes`, `note_answer`, `cancel_note_question` |
| Transcribing audio and video, progress, stopping and restarting | `transcribe`, `status`, `control_work` |
| Attach files, list them and count corrections, add one later, or remove one | `transcribe` with `materials` (absolute paths), `meeting_materials` (give `path` to add a file), `remove_material` (give `number`, starting at 1) |
| Creating documents, and saving transcripts and documents (only the business part, for example) | `create_document`, `save` |
| Sorting, listing and changing labels, checking exclusion counts | `create_document`, `section_tags`, `edit_section`, `status` |
| Correcting a document, deleting a single document | `edit_document`, `delete_document` |
| Separating speakers again, renaming speakers and notes, replacing words, rewriting, splitting and joining sections | `separate_speakers`, `rename_speaker`, `rename_note`, `replace_text`, `edit_section` |
| Transcribing again and using the result, checking and adding speech that may be missing | `retranscribe`, `resolve_retranscription`, `possible_gaps` |
| Checking sounds left out of the text, adding one at a time or clearing them | `omitted_audio` |
| Checking times and reasons for possible transcription errors and clearing marks | `possible_misrecognitions` |
| Saving a transcript as Markdown with YAML front matter | `save_markdown` |
| Saving audio (clear voice, or the stored original, which may be MP3 for WAV files and videos), saving and importing a single note, with or without its audio | `save_audio`, `save_note_file`, `import_note_file` |
| Deleting notes, or only their audio | `delete_notes`, `delete_audio` |
| Registering and setting up recorders, listing and importing their recordings, documents created automatically | `automation`, `configure_automation`, `recorder_recordings`, `import_recordings`, `clear_import_history`, `answer_waiting_audio` (Mac only) |
| Creating, editing and deleting templates, adding and removing glossary terms, glossary files | `templates`, `save_template`, `delete_template`, `edit_glossary` |
| Viewing and changing settings, choosing the AI model, sending a test email | `settings`, `change_settings`, `ai_model`, `send_test_mail` |
| Backing up and restoring all notes (notes being processed and new transcriptions you have not chosen yet are left out; `settings` shows how many), saving, restoring and resetting settings | `backup`, `settings_file` |
| Turning phone and PC access on or off, unregistering devices | `phone_access` |
| Opening, updating and quitting the app | `app` |

- **Never given to the agent:** audio, the text of transcripts and documents, note titles, recording file names, speaker names, glossary terms, meeting material names and contents, extracted terms, words before and after correction, and email addresses. For meeting materials, `material_changes` gives only the number of corrections. Replacing words returns only the number of changes and a fixed hint. The agent does see the contents of your templates and the names of recorders, devices and folders, which a cloud agent sends out. If you let it open the saved files, their contents are sent to an external AI
- **Deleting:** removing meeting materials, deleting notes or audio, rewriting sections you edited by hand, changing or clearing manual labels, making a document again, replacing templates, and restoring or resetting settings are refused at first, with a note of what would be lost and a code. The agent asks you and repeats the request with the code, which stops working if the text, documents or pending new transcription of the notes to delete, or the settings replaced by a restore or reset, have changed in the meantime. Replacing one word with another is done without asking. The app cannot tell whether the agent really asked you, so keep a **Note backup** of important recordings
- **Only you can do:** entering the Gmail app password and approving a new phone or PC

The MCP server has no tool that returns audio, transcripts or documents, but it cannot stop an agent from opening files with its own tools. In Claude Code, add `"Read(~/Library/Application Support/HereScribe/**)"` (on Windows, `"Read(~/AppData/Local/HereScribe/**)"`) to `permissions.deny` in `~/.claude/settings.json`, along with your results and watched folders.

## Good to know

- English has been checked with read speech and a short synthetic conversation, not with real meetings
- Results are produced by AI and contain errors. Check names, numbers and decisions against the recording
- Audio, transcripts and documents stay until you delete them. Under **Settings** → **Automation** → **Delete audio and notes** you can have audio and notes deleted after 30 days, for example, and see how much space is used. **Delete audio only** on the same screen removes the recordings you select, or all of them, and keeps the transcripts and documents
- Saved data is not encrypted by the app. FileVault on your Mac can protect it
- The app is for one person on one Mac. It is not designed to be shared

HereScribe stores a copy of each file, the extracted text and the terms with the note. Deleting the note removes them. Deleting only the audio keeps them. The original file you selected stays where it was.

| Computer | Meeting materials folder |
|---|---|
| Mac | `~/Library/Application Support/HereScribe/jobs/<id>/materials/` |
| Windows | `%LOCALAPPDATA%\HereScribe\jobs\<id>\materials\` |

### Moving your settings to another computer, or resetting them

Open **Settings** → **Save or reset settings**.

1. On your current computer, choose **Save settings to a file**
2. Copy the file (`HereScribe-settings_2026-12-27.json`) to the other computer
3. In HereScribe on the other computer, choose **Choose a settings file**
4. If a list of remaining steps appears, click each one and finish it

- **Moved:** the glossary, document templates, automatic transcription and documents, email address and message, auto-delete, folders, your choice of AI, and startup and update settings. Works between Mac and Windows
- **Not moved:** the Gmail app password, registered phones and PCs, voice recorders, deleting recordings from the recorder, and the display language. Use **Note backup** below for notes and recordings
- **AI model:** if you chose one and the other computer doesn't have it, it is downloaded for you
- **Folders:** any that don't exist on the other computer are listed as remaining steps
- **Auto-delete:** if bringing it over would delete notes or audio right away, you see how many and decide
- **Inside the file:** it is not encrypted. Glossary words and your email address can be read

**Reset settings** puts only the settings back to how they started. Notes, recordings, the glossary, templates, registered devices and your Gmail account stay. Transcribed audio moves to the original folder.

### Backing up notes and moving to another computer

**Settings** → **Note backup** saves all your notes in one zip file. Restore from it on another computer or after reinstalling.

- **What's inside:** one folder per note, with the transcript and documents (.txt), the audio, and a record used to restore the note (`note.json`). The text and audio open without HereScribe. The file is not encrypted
- **Meeting materials** — Backups and single-note exports include file names, extracted text, terms and a record of the corrections. They exclude the original files. If space runs out, HereScribe keeps the transcript and documents and omits material text first, then terms, then names
- **Restoring:** brings back your corrections, speaker names, documents, dates and audio. Notes you already have are never overwritten, and audio is checked against the original before it is restored
- **Not included:** notes still being processed, new transcriptions you have not chosen yet (the note itself is included), the glossary and your settings (use **Save or reset settings** above). Restored notes cannot use **Redo** or speaker splitting
- **Auto-delete:** days are counted from the day you import
- **A single note:** use **Save as file** in the note to get a `.herescribe` file, and **Import note** (a box with a down arrow) above the list to bring it back. Older `.voicenote` files still work

## Settings, troubleshooting and development

## Uninstalling

On a Mac, open the dmg from the [release page](https://github.com/Higomon/HereScribe/releases/latest) and double-click the gray **Uninstall HereScribe**. On Windows, use Settings > Apps > Installed apps > HereScribe > Uninstall.

| | By default | If you tick the box |
|---|---|---|
| Program, speech models, icons, start at login, mail password | Removed | Removed |
| Notes and audio | **Kept** | Moved to the Trash; glossary and settings are removed |
| Ollama and its AI models (Mac) | **Kept** | Removed; other apps can no longer use them |

- Kept notes open again after you reinstall.
- On Windows, the Ollama that HereScribe installed goes with it. An Ollama you already had is not touched.
- Only known items are removed. Your own files in the same folders stay.

In Japanese: [Settings and storage](guide.md#設定と保存先) · [Troubleshooting](guide.md#うまくいかないとき) · [Development and tests](guide.md#開発)

## Going back to an earlier version

Download the earlier version from the [releases page](https://github.com/Higomon/HereScribe/releases), quit HereScribe, then open the file. Your notes and settings stay in place. Opening notes made in a newer version with an older one has not been tested, so create a backup first (**Settings → Note backup**).
