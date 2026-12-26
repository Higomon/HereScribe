# HereScribe

[日本語](README.md) | **English**

**Private transcription for one.** From recording to meeting minutes, all on your own Mac or PC.

HereScribe was inspired by [Rimo](https://rimo.app/), a paid transcription service in Japan. The goal is to do the same kind of work entirely on your own computer. This project is not connected with Rimo, and we have not compared their performance.

**This is a beta (0.1.0).** Everything from transcription to documents works, but it needs more testing with long real meetings and on computers with less memory.

![HereScribe showing a transcript with speakers](docs/images/en-note.png)

## Features

- **Your audio and text stay with you.** Nothing is sent to a cloud AI. HereScribe is made for work that must stay private, such as health care, law and counseling.
- **Send audio home safely from anywhere.** Your phone sends recordings to your Mac or PC at home or work over encrypted [Tailscale](https://tailscale.com/). All processing happens there.
- **Accurate.** Up to three speech recognizers listen to the same audio. An AI model then compares their results and corrects the text.
- **Fix only the parts that are wrong.** Add names and special terms to your glossary, choose the parts with mistakes, and transcribe just those parts again. **Every change is shown in color**, and you choose which ones to keep.
- **Speakers and synced playback.** See who said what, and click any part to hear it again.
- **Summaries, minutes and reports.** Use the built-in formats or write your own.
- **Automatic import.** Connect a voice recorder, use AirDrop, or put files in a folder you choose.
- **Email when it is done.** For recordings that were imported automatically, HereScribe can send you a message through Gmail, with a link to the note if you like. It never includes the audio or the text.
- **Choose your own AI model.** Correction and documents use [Ollama](https://ollama.com/), and you can change the model in Settings.
- **Made for one person.** It is just your own computer and your own devices. There is no sharing, and there are no user accounts to manage.
- **Free.** No sign-up and no monthly fee.
- **English and Japanese.** For both recordings and the screen.

## Screens

| Transcribe only the chosen parts again | Minutes |
|---|---|
| ![Changes shown in color](docs/images/en-redo.png) | ![Minutes](docs/images/en-minutes.png) |

The meeting in these pictures is made up.

## How it works

| Where you are | What you do | What happens next |
|---|---|---|
| **Away from home** | Choose a recording on your phone and send it | It goes to your Mac at home over Tailscale, is transcribed and corrected, and you read the result on your phone |
| **With a voice recorder** | Plug it into your Mac | New recordings are imported and transcribed, minutes are written, and **you get an email** |
| **With your iPhone nearby** | Send the recording with AirDrop | It is transcribed, minutes are written, and **you get an email** |
| **At your Mac** | Drop an audio or video file on the page | It is transcribed and corrected, and you check it on the screen |

Automatic documents and email are off until you turn them on in Settings, under Automation. You register a voice recorder once, the first time you connect it.

What happens to each recording:

- **Transcription:** up to three speech recognizers → AI compares and corrects → speakers are identified → summary and minutes
- **Fixing mistakes:** add terms to the glossary → choose the parts → only those parts are transcribed again → review the changes and keep the ones you want

## Install

The download is 10 to 30 GB. It takes from a few minutes to a few hours.

### Mac

1. Open Terminal (press `⌘`+Space and type "Terminal")
2. Paste this line and press Enter

   ```bash
   curl -fsSL https://github.com/Higomon/HereScribe/releases/latest/download/install-mac.sh | bash
   ```

3. HereScribe opens when it is done. Next time, open HereScribe on your desktop

Messages in Terminal are in Japanese.

<details><summary>Without Terminal (dmg)</summary>

1. Download and open [HereScribe.dmg](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe.dmg), then double-click "Install HereScribe"
2. If a warning appears, click "Done". Open System Settings, then Privacy & Security, and click "Open Anyway" near the bottom
3. Click "Open Anyway" again. HereScribe opens when it is done

The warning appears because this app is not registered with Apple's paid developer program.

</details>

### Windows (experimental)

1. Download and open [HereScribe-Setup.exe](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe-Setup.exe)
2. If a blue warning appears, click "More info", then "Run anyway"
3. Click "Install". HereScribe opens when it is done

The warning appears because the file has no paid signature. More in [docs/windows.md](docs/windows.md) (Japanese).

### Let an AI agent do it

Give the URL of this page to Claude Code or Codex and say "Install this". The steps are in [AGENTS.md](AGENTS.md).

### Updates

When a new version is out, a message appears at the top of the screen. Just click "Update". Your notes and settings stay as they are.

## Recommended computers

| | Recommended | Minimum |
|---|---|---|
| **Mac** | Apple silicon, 64 GB memory | Apple silicon, 16 GB memory, macOS 14 |
| **Windows** | NVIDIA GPU with 24 GB | NVIDIA GPU with 8 GB, 16 GB memory, Windows 10 (22H2) |
| **Free space** | 50 GB | About 30 GB on Mac, 32 GB on Windows |

- "Recommended" was tested. "Minimum" is an estimate and was not tested on a real machine
- With less memory, a smaller AI model is used and there are more errors

## Models

Every model runs on your own computer.

| Job | Default | Can you change it? |
|---|---|---|
| Speech recognition 1 | Whisper large-v3 | No |
| Speech recognition 2 | Qwen3-ASR 1.7B | No |
| Speech recognition 3 (Japanese only) | Parakeet TDT-CTC 0.6B ja | No |
| Telling speakers apart | pyannote segmentation 3.0 and 3D-Speaker CAM++ | No |
| **Correction, summaries and minutes** | **Gemma 4 in Ollama** (see below) | **Yes** |

The installer picks a Gemma 4 model that fits your computer:

| Memory | Model | Size |
|---|---|---|
| Mac with 32 GB or more | `gemma4:31b-nvfp4` | About 20 GB |
| Mac with 16 to 24 GB | `gemma4:e4b-nvfp4` | About 10 GB |
| Windows GPU with 12 GB or more | `gemma4:12b` | About 8 GB |
| Windows GPU with 8 GB | `gemma4:e4b` | About 7 GB |

To use another model, open Settings and choose the AI for text. Models on the list download by themselves when you select them, and you can add any other local Ollama model by name. You can also pick a different model for a single recording or document. Ollama's cloud models are blocked, because they would send your text outside.

Error rates and speed for each model are in [docs/accuracy.md](docs/accuracy.md) (Japanese).

## Measured performance

| Tested on | Time for 1 hour of audio | Error rate (Japanese) | Error rate (English) |
|---|---|---|---|
| Mac Studio M5 Max, 64 GB memory | **About 6 min** | **3.0%** | **4.3%** |
| Mac Studio M3 Ultra, 256 GB memory | About 12 min | Not measured (same AI as M5 Max) | Not measured (same) |
| Windows 11, RTX A5000 (24 GB), 47 GB memory | About 8 min (estimated from 28 min of audio) | 4.1% | 5.9% |

- Lower is better. 4.3% means about 4 wrong words in 100
- Public read speech (FLEURS): 120 sentences in Japanese. English: 120 on Mac, 40 on Windows. The method and the AI model differ between Mac and Windows, so do not compare them directly
- **Real meetings have more errors.** For reference, two Japanese meetings had 19% and 33%
- Whisper large-v3 alone on the same audio: 5.1% in Japanese and 5.9% in English

Methods and limits: [docs/accuracy.md](docs/accuracy.md) (Japanese).

## Use it away from home

1. Install [Tailscale](https://tailscale.com/download) on your computer and your phone, and sign in with the same account
2. In HereScribe, open Settings, then "Phone and PC", and add a device to show a QR code
3. Scan it with your phone and type the 4-digit number shown on the computer

- Data is encrypted between your devices. Only devices that you register, on your own account, can connect
- Nothing is open to the internet, and your router needs no changes

## Before you use it

- **There will be mistakes.** Check important parts against the recording
- **Saved data is not encrypted.** FileVault (Mac) or BitLocker (Windows) can protect it
- **Confidential work.** Check that recording and this app fit your workplace rules, and that people agree
- **When it uses the network.** Installing, checking for updates, getting AI models, connecting your phone, and email notices if you turn them on

## When another app fits better

| What you want | Try |
|---|---|
| Dictate into any app as you speak | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** |
| See the text live during a meeting | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** or [Meetily](https://github.com/Zackriya-Solutions/meetily) |
| Use Linux, or Windows without an NVIDIA GPU | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** or [Vibe](https://github.com/thewh1teagle/vibe) |
| Work with several people and share notes | [Speakr](https://github.com/murtaza-nasir/speakr) |
| Transcribe other languages | **[OpenWhispr](https://github.com/OpenWhispr/openwhispr)** or [TranscriptionSuite](https://github.com/homelab-00/TranscriptionSuite) |

Some of these can also use cloud AI, so check their settings before you use them for private recordings.

## More

- [Guide: how to use it, settings, troubleshooting](docs/guide.en.md)
- [Security](docs/SECURITY.md) (Japanese)

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for the code and models it builds on.
