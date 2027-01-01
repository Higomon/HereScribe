# HereScribe

[日本語](README.md) | **English**

[![Latest version](https://img.shields.io/github/v/release/Higomon/HereScribe?label=version&color=ffe45c&labelColor=1d1d1f)](https://github.com/Higomon/HereScribe/releases/latest)

## Transcription for recordings you can’t share

<img src="docs/images/en-cloud-vs-home.png" width="828" alt="Cloud transcription sends your recording to a company's server. With HereScribe, the recorder, the computer and the transcript all stay inside your home">

**Your audio, transcripts and minutes stay on your own computer.** Made for confidential work.

- **No company gets your recordings.** The AI that transcribes and writes minutes runs on your computer.
- **No account.** Your recordings and transcripts never reach the developer.
- **Works offline.** Once installed, it transcribes and corrects text with the internet turned off.
- **Check it yourself.** All the code is public. See [how your data is protected](docs/SECURITY.md) (Japanese).

## Download

- [**Download for Mac**](https://github.com/Higomon/HereScribe/releases/download/v0.1.37/HereScribe-Mac-0.1.37.dmg) — M-series chip, 16 GB of memory or more (64 GB recommended)
- [**Download for Windows**](https://github.com/Higomon/HereScribe/releases/download/v0.1.37/HereScribe-Windows-0.1.37.exe) (experimental) — NVIDIA graphics card with 8 GB of its own memory or more

### Set it up

<details>
<summary><b>Install on a Mac</b></summary>

1. [**Download for Mac**](https://github.com/Higomon/HereScribe/releases/download/v0.1.37/HereScribe-Mac-0.1.37.dmg)
2. In your Downloads folder, double-click **HereScribe-Mac**.
3. Double-click **Install HereScribe** in the window that appears.
4. If you see a warning, click **Done**. Then open **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. Click it again if asked.
5. Wait. HereScribe opens when everything is installed.

</details>

<details>
<summary><b>Install on Windows (experimental)</b></summary>

1. [**Download for Windows**](https://github.com/Higomon/HereScribe/releases/download/v0.1.37/HereScribe-Windows-0.1.37.exe)
2. In your Downloads folder, double-click **HereScribe-Windows**.
3. If you see a blue warning, click **More info**, then **Run anyway**.
4. Click **Install** and wait. HereScribe opens when everything is installed.

</details>

Everything you need is installed for you. The download is 10 to 30 GB, so it can take from a few minutes to a few hours.

If something goes wrong: [Mac](docs/guide.md#うまくいかないとき) · [Windows](docs/windows.md#導入) (both in Japanese). [Other ways to install](docs/details.en.md#install-herescribe)

## How it works

Record with A or B. You can also use both.

<img src="docs/images/en-way-voice-recorder.png" width="838" alt="A. Voice recorder. Plug it in and it turns into text. 1 Record, 2 Plug it in, 3 Auto-transcribed, 4 Email when done">

[Register your recorder](docs/details.en.md#import-recordings-automatically) (once)

<img src="docs/images/en-way-phone.png" width="838" alt="B. Phone. Send it to your own computer from anywhere. 1 Record, 2 Send securely, 3 Arrives at home, 4 Get the text">

[Connect your phone to your computer](docs/phone.en.md) (once, with the [Tailscale](https://tailscale.com/) app on both)

The recording goes to your computer, not to a company's server. Only your phone and your computer can read it.

<br>

## Why HereScribe

<p>
<img src="docs/images/en-feature-2.png" width="408" alt="Plug in or send. Connect a recorder or use your phone. Get an email when it is done."> &nbsp;
<img src="docs/images/en-feature-3.png" width="408" alt="4 errors per 100 words. Measured on read speech. About a quarter fewer than Whisper alone.">
</p>

<p>
<img src="docs/images/en-feature-8.png" width="408" alt="Hear quiet voices clearly. Less background noise, louder speech. The original is one click away."> &nbsp;
<img src="docs/images/en-feature-4.png" width="408" alt="Redo only what is wrong. Add a word to your dictionary and redo that part. Changes are shown in color.">
</p>

If HereScribe gets a person’s name, company name or technical term wrong, add the correct spelling to the glossary. **[Transcribe just those sections again](docs/guide.en.md#when-names-or-technical-terms-are-wrong)**, compare the two versions and choose which changes to keep.

<p>
<img src="docs/images/en-feature-5.png" width="408" alt="Your own formats. Minutes, reports, clinic note drafts, or any template you write."> &nbsp;
<img src="docs/images/en-feature-6.png" width="408" alt="One-file backup. Save audio, transcript and documents together. Import them again anytime.">
</p>

<p>
<img src="docs/images/en-feature-7.png" width="828" alt="Free. No sign-up, no monthly fee, no limit on transcription minutes.">
</p>

## See it in action

<p>
<img src="docs/images/en-home.png" width="828" alt="The first screen: a yellow area to drop recordings, free space on your computer and recorder, and your notes">
</p>

<p>
<img src="docs/images/en-step1.png" width="408" alt="1. Add a recording and start the transcription"> &nbsp;
<img src="docs/images/en-step2.png" width="408" alt="2. Wait. Progress and the estimated finish time are shown">
</p>

<p>
<img src="docs/images/en-step3.png" width="408" alt="3. See who said what. A transcript separated by speaker"> &nbsp;
<img src="docs/images/en-step4.png" width="408" alt="4. Turn it into minutes with decisions and actions">
</p>

<p>
<img src="docs/images/en-card-redo.png" width="408" alt="Fix only the parts you choose. Red strikethrough marks the original wording and yellow highlights the new text"> &nbsp;
<img src="docs/images/en-card-format.png" width="408" alt="Create your own templates. Editing a template for a clinic note draft">
</p>

## Use it from an AI agent (MCP)

MCP lets you run HereScribe by asking an AI agent. Whichever agent you use, transcription, correction and minutes are done by **the AI on your own computer**.

What differs is where the agent that takes your instructions runs.

| How you use it | What leaves your computer when you ask | Confidential recordings |
|---|---|---|
| The HereScribe app | Nothing | ✓ |
| An agent running on a local LLM | Nothing, unless you connect it to outside services such as web search | ✓ |
| Claude Code, Codex and other cloud AI | What you type, HereScribe’s replies (counts, save locations and so on), and the contents of any file the agent opens | ✗ |

- **HereScribe does not return transcripts or documents.** The agent gets progress, counts and the folder where files were saved, but not the audio, transcripts, documents, note titles or recording file names. HereScribe cannot stop an agent from opening files by itself.
- **Destinations you set up yourself still apply.** Completion emails and files saved to a Dropbox or similar folder leave your computer as you configured them, however you use the app.
- **It can do almost everything the app can.** Edit notes, save voice-enhanced audio, import and save notes, and manage templates, your glossary, automation, settings and backups.
- **Deletions are refused at first.** Before deleting notes, discarding your own edits and the like, the agent is told what would be lost.

[How to set it up, and everything it can do](docs/guide.en.md#using-it-from-an-ai-agent-mcp)

## Learn more

- [More about HereScribe](docs/details.en.md) — How everything works, which computers can run it, and how long it takes
- [Technical details](docs/technology.en.md) — The processing steps, how the models work together, and the architecture. Includes our [test of GPT-OSS Swallow](docs/technology.en.md#10-models-we-tested-but-did-not-adopt), a Japanese-enhanced model
- [Meeting materials](docs/guide.en.md#meeting-materials) — Attach a PDF, Word, PowerPoint or Excel file so the local AI can check the spelling of names and technical terms. You can review and undo each correction.
- [User guide](docs/guide.en.md) — Transcription, automation, backups and [uninstalling](docs/guide.en.md#uninstalling)
- [AI models](docs/models.en.md) — The AI models and how to change them
- [Accuracy and speed](docs/accuracy.md) (Japanese) — How we measured accuracy and speed, including real meetings
- [Security and privacy](docs/SECURITY.md) (Japanese) — How your recordings are protected

Want to dictate and see your words as you speak? We recommend [OpenWhispr](https://github.com/OpenWhispr/openwhispr).

[Apache License 2.0](LICENSE) · [Third-party code and models (notes in Japanese)](NOTICE)
