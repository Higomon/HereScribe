# More about HereScribe

[Back to the README](../README.en.md) | [日本語](details.md)

## What you can do

- **Send recordings home from your phone.** [Tailscale](https://tailscale.com/) is an app that securely connects your phone to your computer at home or work. Send the audio and read the transcript on your phone.
- **Check who said what.** HereScribe estimates who spoke when. Use the play button beside a passage to hear it again.
- **Fix a name or technical term.** Add it to your glossary, then transcribe just the sections you select. HereScribe **highlights the changes** so you can choose which ones to keep.
- **Check spellings against [meeting materials](guide.en.md#meeting-materials).** Attach files with the recording or add them later. New files apply to the next document you create. To update an existing transcript, transcribe again. You can listen to each correction and undo it individually.
- **Draft summaries, minutes and reports.** Use a built-in template or create your own.
- **Automate the whole process.** Plug in a registered voice recorder. HereScribe can import new recordings, transcribe and correct them, draft minutes and **email you when it's done**.

The AI runs on your computer. You can use the default settings or [choose a different AI for corrections and documents](models.en.md#change-the-default-model).

## Will it run on my computer?

| Computer | What you need | Free disk space |
|---|---|---|
| **Mac** | Apple silicon (an M-series chip), at least 16 GB of memory and macOS 14 or later | About 37 GB on a Mac with 32 GB of memory or more, 27 GB otherwise |
| **Windows (experimental)** | Windows 10 (22H2) or later, at least 16 GB of memory and an NVIDIA graphics card with at least 8 GB of its own memory | About 32 GB |

We recommend a **Mac with 64 GB of memory** or a Windows PC like [the one we tested](windows.md) (in Japanese): Windows 11, NVIDIA RTX A5000 with 24 GB of video memory, 47 GB of system memory. Allow 50 GB of free disk space on either computer.

We haven't tested the minimum memory configurations. The Windows installer checks whether your PC meets the requirements. The [Windows guide](windows.md) (in Japanese) lists what we've tested.

## Install HereScribe

The download is 10 to 30 GB. Depending on your connection, installation can take a few minutes to a few hours.

### Mac

1. Download and open [HereScribe for Mac](https://github.com/Higomon/HereScribe/releases/download/v0.1.36/HereScribe-Mac-0.1.36.dmg), then double-click **Install HereScribe**.
2. If macOS displays a warning, click **Done**. Open **System Settings → Privacy & Security** and click **Open Anyway** near the bottom.
3. Click **Open Anyway** again. HereScribe opens when installation finishes.

The warning appears because the developer isn't enrolled in Apple's paid developer program.

<details><summary>Install from Terminal instead</summary>

1. Press `⌘`+Space, type “Terminal” and open it.
2. Paste the following command and press Enter. The installer displays messages in Japanese.

   ```bash
   curl -fsSL https://github.com/Higomon/HereScribe/releases/latest/download/install-mac.sh | bash
   ```

3. HereScribe opens automatically when installation finishes.

</details>

### Windows (experimental)

1. Download and open [HereScribe for Windows](https://github.com/Higomon/HereScribe/releases/download/v0.1.36/HereScribe-Windows-0.1.36.exe).
2. If you see a blue warning screen, click **More info** and then **Run anyway**.
3. Click **Install**. HereScribe opens when installation finishes.

Windows may show a warning because the installer lacks a paid code-signing certificate.

<details><summary>Install with Claude Code or Codex on Mac or Windows</summary>

Give Claude Code or Codex the URL of this page and ask it to install HereScribe. The agent follows [these instructions](../AGENTS.md) (in Japanese).

</details>

## Transcribe your first recording

1. Drag an audio or video file onto the HereScribe page and click **Start transcription**.
2. When the transcript is ready, play back any section to check names, numbers and decisions.
3. Click **Create with AI** for minutes and other documents. Each one opens in its own tab next to the transcript. Click any text to correct it, or a time to hear that part of the recording. The **×** on a tab deletes the document, and **Undo** brings it back for a few seconds.

To open HereScribe again, double-click **HereScribe** on your desktop. When a new version is available, click **Update** at the top of the page. Your notes and settings carry over.

![Transcript with speaker labels and audio playback controls](images/en-note.png)

| Review changes to selected sections | Read the meeting minutes |
|---|---|
| ![Red strikethrough marks the original wording and yellow highlights the new text](images/en-redo.png) | ![Meeting minutes generated from the transcript](images/en-minutes.png) |

The screenshots show a fictional meeting.

### Fix mistakes in selected sections

1. Under **Settings → Glossary**, add the correct spelling of a name or term.
2. Open the note and click **Transcribe again**. Select the sections you want to redo, then click **Transcribe again** to start.
3. Compare the original wording in **red strikethrough** with the new wording **highlighted in yellow**. Listen to the recording, select the sections you want to update and click **Use**.

### Import recordings automatically

Open **Settings → Automation → Transcribe recordings** and choose a source. Leave HereScribe running on your computer.

| Source | What starts transcription |
|---|---|
| Voice recorder | Register it the first time you connect it. After that, plug it in via USB to import new recordings. |
| iPhone | Send a recording to a nearby Mac using AirDrop, Apple's file sharing feature. |
| Folder | Save an audio file to the folder you selected. |

For automatic imports, you can also choose which documents to create and turn on email notifications. Both options are off by default.

Notifications go through Gmail and can include a link that opens the note on a registered device. The email never includes the recording, transcript or document contents. If you include titles, file names or document names in the message, Google receives those too.

### Connect your phone to your computer

See [Connect your phone to your computer](phone.en.md).

## How long does it take? How accurate is it?

These tests used recordings of people reading aloud. Lower error rates are better.

| Computer | Time per hour of audio | Japanese error rate | English error rate |
|---|---|---|---|
| Mac (M5 Max) | About 6 min | 3.0% | 4.3% |
| Mac (M3 Ultra) | About 12 min | Not measured | Not measured |
| Windows 11 | About 8 min (estimated) | 4.1% | 5.9% |

**Expect more errors in real meetings.** We compared HereScribe's transcripts of two Japanese meetings with drafts from another AI. The differences were 19% and 33%. No one checked the drafts in full, so these figures aren't comparable to the error rates above.

The Mac and Windows tests used different methods, so you can't compare the results directly. See [how we measured speed and accuracy](accuracy.md) (in Japanese).

## Good to know

- **Storage.** HereScribe saves audio and text without encrypting them. You can use your computer's disk encryption feature, FileVault on Mac or BitLocker on Windows.
- **Network access.** HereScribe uses the internet to install the app, check for and download updates, get AI models, connect your phone and send optional email notifications.
- **Personal use.** There are no shared workspaces or user accounts to manage.
- **Accuracy.** Treat transcripts and minutes as drafts and check important details against the recording.
- **Beta version.** We have tested the full process, but testing is still limited for long meetings and computers with less memory.

## When to use another app

| If you want to… | Try |
|---|---|
| Dictate directly into an app | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** |
| Follow a live transcript during a meeting | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** or [Meetily](https://github.com/Zackriya-Solutions/meetily) |
| Transcribe on Linux or a Windows PC without an NVIDIA graphics card | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** or [Vibe](https://github.com/thewh1teagle/vibe) |
| Share notes with a team | [Speakr](https://github.com/murtaza-nasir/speakr) |
| Transcribe languages other than English and Japanese | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** or [TranscriptionSuite](https://github.com/homelab-00/TranscriptionSuite) |

Some of these apps offer cloud AI as an option. Check their settings before using them for confidential recordings.

[Rimo](https://rimo.app/), a paid transcription service in Japan, inspired HereScribe. The goal was to offer a similar workflow without sending audio or text to a cloud AI service. HereScribe has no affiliation with Rimo, and we haven't compared their performance.

## Guides and technical details

| Guide | What it covers |
|---|---|
| [Technical details](technology.en.md) | Processing steps, how the models work together, speaker identification and architecture |
| [User guide](guide.en.md) | Importing recordings, editing transcripts, automation and backups. In Japanese: [troubleshooting](guide.md#うまくいかないとき) |
| [Windows setup](windows.md) (Japanese) | Hardware requirements, installation and what we've tested |
| [AI models](models.en.md) | Which models are installed, how much space they need and how to switch |
| [Accuracy and speed](accuracy.md) (Japanese) | Test recordings, hardware and how to interpret the error rates |
| [Security and privacy](SECURITY.md) (Japanese) | Where files are stored, when HereScribe connects to the internet and what to do if you lose a device |

