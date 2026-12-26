# HereScribe

[日本語](README.md) | **English**

**Private transcription for one.** From recording to meeting minutes, all on your own Mac or PC.

![HereScribe showing a transcript with speakers](docs/en-note.png)

## Features

- **Your audio and text stay with you.** No cloud AI. Made for work that must stay private, such as health care, law and counseling
- **Send audio home safely from anywhere.** Your phone sends recordings to your Mac or PC at home or work over encrypted [Tailscale](https://tailscale.com/). All processing happens there
- **Made for one person.** Just your own computer and your own phone. No sharing and no user accounts to manage
- **Accurate.** An AI model compares up to three speech recognizers and corrects the text
- **Speakers and synced playback.** See who said what, and listen again to any part
- **Summaries, minutes and reports.** You can add your own formats
- **Automatic import.** From AirDrop, voice recorders, or a folder you choose
- **Free.** No sign-up and no monthly fee
- **English and Japanese.** For both recordings and the screen

| Notes | Minutes |
|---|---|
| ![List of notes](docs/en-home.png) | ![Minutes](docs/en-minutes.png) |

The meeting in these pictures is made up.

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

The warning appears because the file has no paid signature. More in [WINDOWS.md](WINDOWS.md) (Japanese).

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

Methods and limits: [evaluation/RESULTS.md](evaluation/RESULTS.md) (Japanese).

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

## More

- [Guide: how to use it, settings, troubleshooting](docs/guide.en.md)
- [Security](SECURITY.md) (Japanese)

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for the code and models it builds on.
