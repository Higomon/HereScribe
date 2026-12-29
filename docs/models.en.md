# AI models in HereScribe

[Back to the English README](../README.en.md) | [日本語](models.md)

You can start with the defaults. All the AI models run on your computer, from the ones that recognize speech to the one that drafts your minutes.

## Which models can I change?

You can change the AI that corrects transcripts and writes documents. The models that listen to the recording and tell speakers apart are fixed.

| Task | Default model | Can I change it? |
|---|---|---|
| **Transcript corrections, summaries and minutes** | **Gemma 4** | **Yes** |
| Speech recognition 1 | Whisper large-v3 | No |
| Speech recognition 2 | Qwen3-ASR 1.7B | No |
| Speech recognition 3 (Japanese only) | Parakeet TDT-CTC 0.6B ja | No |
| Identifying when each person speaks | pyannote segmentation 3.0 and 3D-Speaker CAM++ | No |
| Making the “Clear voice” sound for listening | DPDFNet-8 | No |

With correction enabled, the AI compares transcripts from up to three speech recognition models. If you turn correction off, HereScribe uses Whisper large-v3 alone.

## What does the installer download?

HereScribe uses [Ollama](https://ollama.com/), an app that runs AI models on your computer, to correct transcripts and write documents. If HereScribe finds a suitable default model already installed, it uses that model. Otherwise, the installer chooses a version of Gemma 4 based on your computer's memory.

| Computer | Memory | Ollama model name | Approximate size |
|---|---|---|---|
| Mac | 32 GB or more | `gemma4:31b-nvfp4` | 20 GB |
| Mac | 16 to 24 GB | `gemma4:e4b-nvfp4` | 10 GB |
| Windows | 12 GB or more of video memory | `gemma4:12b` | 8 GB |
| Windows | 8 GB of video memory | `gemma4:e4b` | 7 GB |

- **On a Mac**, check the computer's memory. HereScribe hasn't been tested on Macs with 32 GB or less.
- **On Windows**, check the dedicated memory on your graphics card (GPU). We recommend 24 GB. The test PC ran Windows 11 with an NVIDIA RTX A5000 (24 GB) and 47 GB of system memory. The figures for 12 GB and 8 GB are estimates. See the [Windows requirements](windows.md#必要なもの) (in Japanese).
- **Size** covers only the model that corrects transcripts and writes documents. The speech recognition models need additional disk space.
- **GPT-OSS Swallow** (20B and 120B) was tested and not adopted. On two real Japanese meetings the 120B model made 4 to 5 points more errors than Gemma 4 and took 8 to 10 times as long. The 20B model often returned no answer. See the [results](accuracy.md#gpt-oss-swallow-を試した結果) (in Japanese).
- Smaller models can leave more mistakes in the transcript. See [small and large models compared](accuracy.md#メモリの少ない-mac-向けの-ai) and [other models](accuracy.md#まとめる-ai-の比較) (in Japanese).

## Change the default model

On the computer that processes your recordings, open **Settings → AI for text**.

| If the model you want is… | What to do |
|---|---|
| Already installed | Click **Use** next to its name. |
| Listed but not installed | Click **Get**. HereScribe switches to the model when the download finishes. |
| Missing from the list | Click **Edit list**, enter the Ollama model name and click **Add**. Return to the list and click **Get**. |

You can also choose a model for a particular task.

- **For one recording**, choose a model under **Merging AI** before you start transcription.
- **For one document**, click **Create with AI** and choose a model under **AI**.

HereScribe blocks Ollama cloud models to keep your recordings and text on your computer.
