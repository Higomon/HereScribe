# HereScribe

[日本語](README.md) | **English**

**From recording to transcript to meeting minutes, all on your own computer.**

![A recording travels from a phone over an encrypted connection to a computer at home, then becomes a transcript and minutes](docs/images/en-flow-phone.png)

![A voice recorder is plugged into a computer, the recording is transcribed automatically, and an email arrives when it is done](docs/images/en-flow-recorder.png)

## Why HereScribe

- 🔒 **Private.** Your audio and text are never sent to a cloud AI, so it suits confidential work.
- 👆 **Easy.** Send a recording from your phone or plug in your voice recorder. You can get an email when it's done.
- 🎯 **Accurate.** In our tests with English read aloud, about 4 words in 100 were wrong. That's about a quarter fewer mistakes than Whisper, a widely used speech recognition AI, made on its own.
- ✏️ **Simple to fix.** Add a word to your glossary and redo only the parts you choose. Changes are shown in color.
- 📝 **Your own templates.** Draft minutes, reports, clinic notes or anything else in the format you need.
- 💾 **Easy to back up.** Save the audio, transcript and documents of a note in one file, and import it again whenever you need it.
- 🎁 **Free.** No sign-up and no monthly fee.

## See it in action

| 1. Add a recording | 2. Wait (it shows the time left) |
|---|---|
| ![Choosing a recording and starting the transcription](docs/images/en-step1.png) | ![Progress and estimated finish time](docs/images/en-step2.png) |
| **3. See who said what** | **4. Turn it into minutes** |
| ![Transcript separated by speaker](docs/images/en-step3.png) | ![Example of meeting minutes](docs/images/en-step4.png) |

| Fix only the parts you choose | Create your own templates |
|---|---|
| ![Red strikethrough marks the original wording and yellow highlights the new text](docs/images/en-redo.png) | ![Editing a template for a clinic note draft](docs/images/en-format.png) |

## Get started

| Mac | Windows (experimental) |
|---|---|
| **[Download](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe.dmg)** | **[Download](https://github.com/Higomon/HereScribe/releases/latest/download/HereScribe-Setup.exe)** |
| M-series chip and at least 16 GB of memory (64 GB recommended) | NVIDIA graphics card with at least 8 GB of its own memory |

Open the file and wait while everything is installed. If you see a warning, follow the [installation steps](docs/details.en.md#install-herescribe).

## Learn more

| Topic | Guide |
|---|---|
| How everything works, which computers can run it, and what to know before you start | [More about HereScribe](docs/details.en.md) |
| **Under the hood** — the processing steps, how the models work together, and the architecture | [Technical details](docs/technology.en.md) |
| Settings, troubleshooting and uninstalling | [User guide](docs/guide.en.md) |
| The AI models and how to change them | [AI models](docs/models.en.md) |
| How we measured accuracy and speed, including real meetings | [Accuracy and speed](docs/accuracy.md) (Japanese) |
| How your recordings are protected | [Security and privacy](docs/SECURITY.md) (Japanese) |

Want to dictate and see your words as you speak? We recommend [OpenWhispr](https://github.com/OpenWhispr/openwhispr).

[Apache License 2.0](LICENSE) · [Third-party code and models](NOTICE)
