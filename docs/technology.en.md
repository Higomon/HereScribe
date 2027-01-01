# Technical details

[Back to the README](../README.en.md) | [日本語](technology.md)

How a recording becomes a transcript and minutes, with the actual values used in the code (latest version).

## Overview

```text
Audio or video
  |  ffmpeg: convert to 16 kHz mono 16-bit PCM
  v
Split      Silero VAD finds speech; cut at pauses into pieces of up to 28 s
  |
  +--> Whisper large-v3 ----+
  +--> Qwen3-ASR 1.7B ------+  each model transcribes the same pieces
  +--> Parakeet (Japanese) -+
  v
Correct    Gemma 4 (Ollama) compares the candidates and writes one text
  |
  v
Check      compare the text with the candidates; restore or flag lost speech
  |
  v
Speakers   match voices (pyannote + CAM++) to the text using word timings
  |
  v
Note ----> summary, minutes, or your own template
```

Everything runs on the same computer. Processing never sends recordings or text to an outside service.

## 1. Splitting the audio

Given a long recording as is, speech models tend to invent sentences during silence or cut sentences in half. HereScribe finds the speech first.

| Step | What happens |
|---|---|
| Find speech | Silero VAD (ONNX) with a low threshold of 0.1, so quiet voices are kept |
| Recheck quiet parts | Anything that looks silent for 4 s or more is checked again in 30 s blocks with the volume evened out |
| Skip long silence | For gaps of 4 s or longer, keep 0.8 s on each side of speech and skip the rest |
| Cut | Pauses are found at a threshold of 0.35. The cut goes in the middle of the longest pause 10–28 s in (preferring the later half), or at 28 s if there is none |

The 28 s limit keeps each piece inside Whisper's 30 s window.

Both initial transcription and retranscription use the original audio converted to 16 kHz mono. Voice enhancement is for playback. Only the targeted second pass described below raises the volume of a copy sent to the recognizers.

## 2. Transcribing with up to three models

Models with different designs make different mistakes, so one often catches words another misses.

| Model | Design | On Mac | On Windows |
|---|---|---|---|
| Whisper large-v3 | Encoder-decoder | mlx-whisper (GPU) | faster-whisper, float16 (GPU) |
| Qwen3-ASR 1.7B | LLM with audio input | mlx-audio, bf16 (GPU) | qwen-asr, bfloat16 (GPU) |
| Parakeet TDT-CTC 0.6B ja | Transducer / CTC, Japanese only | mlx-audio (GPU) | sherpa-onnx, int8 (CPU) |

- **Each model runs in its own process**, one after another, and frees its memory when done. On Windows, Parakeet uses the CPU and runs alongside the GPU models.
- **One failure does not stop the job.** A failed batch is retried piece by piece, and the text is made from whichever models succeeded.
- **Whisper loops:** text from one piece is never passed to the next (`condition_on_previous_text=False`). On Windows, a piece with a compression ratio above 2.4 is transcribed again with rising temperatures.
- **Batching on Windows:** depending on free GPU memory, Whisper takes 4 or 16 pieces at a time and Qwen3-ASR takes 8 or 24.
- Without a correction model, only Whisper is used.

## 3. Correcting with a local LLM

For each piece, Gemma 4 receives up to three candidates plus 180 characters of context on each side, and writes the most plausible single text. Temperature is 0 and the context length is 32,768 tokens.

If no speech lasts at least one second at the usual threshold (0.35), HereScribe checks again at a normalized volume. If it detects no speech at a threshold of 0.8 and at least two recognizers completed the piece, it keeps only candidates with similar wording from another recognizer. This check is skipped when only Whisper runs.

For Japanese, even a piece classified as speech gets a second check when all three recognizers ran successfully.

1. If Whisper returned only a stock phrase such as “Thanks for watching” and neither other recognizer heard it, compare the other two results.
2. If they disagree and the audio is quiet, raise the peak amplitude of that piece to 50% of full scale and run all three recognizers once more. Skip this retry for digital silence and peaks already at or above 50%.
3. Keep only candidates supported by at least two recognizers. If the retry fails, use the original results with the usual filters.

| Possible error | Safeguard |
|---|---|
| Phrases Whisper writes during silence, such as "Thanks for watching" | Removed when only Whisper produced them |
| Whisper repeating the same sentence over and over where there is almost no speech | Its result for that part is dropped unless another recognizer heard the same words |
| Endless repetition | Long runs of five or more repeats are cut to one |
| Invented text | An answer longer than 1.5 times the longest candidate plus 40 characters is rejected, and the first remaining candidate is used |
| Lost speech | The check described below |
| The LLM stops responding | After three failures in a row, correction stops and the remaining pieces keep the recognized text |

### Checking for lost speech

The corrected text is compared with each remaining candidate, character by character (`difflib.SequenceMatcher`). Gaps of at least 8 characters in Japanese or 12 in English count. Fillers and spelling variations do not.

- **Heard by two or more models:** correction is retried once with an instruction to keep the speech. If it is still missing, it is put back directly.
- **Heard by only one model:** it is left out of the text and marked "Possibly missing" for you to check against the recording, because it may have been invented from noise.

### Sounds left out of the text

Where it is unclear whether anyone is speaking and the recognizers disagree, the text is left empty. The time and the most plausible candidate are kept, so you can listen in the note and add it to the text. Stock phrases and loops removed from Whisper's output are not kept. Passages where two or more recognizers heard at least three characters come first.

Added words become their own section. The original text does not change, so citation IDs and positions for transcribing again stay correct.

### Effect

Error rates on 120 read sentences per language from the public FLEURS dataset, with the same sentences and scoring.

| | Japanese | English |
|---|---|---|
| Whisper large-v3 alone | 5.1% | 5.9% |
| Several models plus correction | **3.0%** | **4.3%** |

In Japanese: [conditions and confidence intervals](accuracy.md#ほかのソフトとの比較) · [reference results from real meetings](accuracy.md#まとめる-ai-の比較)

## 4. Dictionary

Your dictionary is **not given to the speech models**. When it was, they sometimes wrote dictionary words that nobody had said.

1. The LLM is told to use a registered spelling only to fix a word that sounds the same or nearly the same.
2. "Wrong → right" pairs are then replaced mechanically, longest first, once only, so replacements never chain.

HereScribe caches terms from meeting materials per note and reuses them when you transcribe again. For each section the local AI receives terms that occur in the files and sound close to the speech models’ candidates. A second check uses pronunciation and agreement between models to limit mistaken substitutions and expansions of abbreviations. Glossary entries take priority.

Redoing a section transcribes only the pieces that contain it, compares the result with the current text and shows the differences. Nothing changes until you accept.

## 5. Identifying speakers

1. **Segmentation** — pyannote segmentation 3.0 finds who-is-speaking turns.
2. **Voice features** — 3D-Speaker CAM++ turns each voice into a vector.
3. **Clustering** — similar voices are grouped. The threshold goes from 0.6 (up to 15 minutes) to 0.7 (60 minutes or more).
4. **Merging** — groups with a cosine similarity of 0.7 or more are merged and kept within the speaker limit. If you give the number of speakers, that is used.
5. **Matching to text** — word timings come from Whisper's cross-attention. The text is split where a change of voice coincides with the end of a sentence.

- Uncertain parts are labelled "Unknown speaker".
- Recordings of roughly 3 hours or more are analyzed in 2-hour parts and matching voices are joined, because memory use grows with the square of the length.
- Voice features are used only during processing and are not saved in the note.
- If speaker identification fails, the text is still saved.

## 6. Summaries, minutes and your own templates

HereScribe uses the standard minutes workflow only when you choose **Minutes** and the template matches the default for the selected language exactly. With readable materials, even a short recording goes through a separate note-taking step.

| Document | Without materials | With materials |
|---|---|---|
| Standard minutes | One request if the transcript is at most 11,000 characters and fits alongside the template and answer. Otherwise, take notes on each segment and draft the sections separately. | Check spellings, take notes, then draft the sections separately. |
| Edited minutes templates, custom templates, summaries and other documents | One request for up to 11,000 characters. For longer transcripts, take notes on each segment and use the combined notes to fill in the entire template. | Check spellings, take notes, then fill in the entire template. |

Segments contain up to 11,000 characters and end between utterances where possible. For standard minutes and any document with materials, HereScribe shortens segments as needed to leave room in the context window (`num_ctx`) for instructions, excerpts and the answer. For other documents without materials, it condenses the notes again if they exceed `num_ctx` minus 8,500, with that threshold bounded between 11,000 and 22,000 characters.

### Why draft sections separately?

When the model writes the entire document at once, small requests and updates can disappear even if they made it into the notes. HereScribe asks for up to 4,000 characters of notes per segment, including timestamps, owners and deadlines. It then uses those notes in two ways.

- **Overview, decisions, action items, open issues and next meeting** draw on the combined notes so that later corrections and withdrawals can inform earlier points. HereScribe condenses these notes only if they won’t fit.
- **Topics** draws on the original notes in groups of up to 4,500 characters. The model writes each group separately. HereScribe merges duplicate topics and points, puts all sections in the standard order and fills empty sections with “None”.

### The final check

Standard minutes get one more pass from the model. It answers only with row numbers and short quotes, and the program makes the changes.

- **Off-topic talk.** Private conversation and small talk unrelated to the meeting are left out of **Topics**. Rows with notices, requests or deadlines stay, as do rows that share a timestamp with a decision or action item. If more than half of the rows are flagged, HereScribe distrusts the answer and leaves everything in.
- **Repeated points.** Notes that were lost while drafting go under **Additional points**. If the same matter already appears elsewhere, HereScribe removes the repeat and moves any missing detail, such as an owner or destination, to the original row as “(additional detail: …)”. Both rows stay if their figures, dates, owners or negations conflict.
- **Decisions that are really tasks.** A row leaves **Decisions** only when the same task is listed under **Action items**.

If the answer is cut off or malformed, HereScribe keeps the document as it was before the check. Edited minutes templates and other documents skip this step.

### How meeting materials are used

1. **Find relevant passages.** HereScribe compares passages of about 240 characters with 500-character stretches of speech. It scores each passage by its best match anywhere in the segment, using cosine similarity on TF-IDF vectors of adjacent character pairs. It gives priority to the agenda and next meeting details, or takes the opening passage if neither is found. Selected passages go back into their original order. For **Business digest** and **Private digest**, an initial filter keeps only passages that share terms with speech in that category.
2. **Check possible mishearings.** The model sees up to 9,000 characters of material and suggests pairs of spellings. The original must occur in the segment and be absent from all the note’s materials. The replacement must occur in the relevant materials. HereScribe compares Japanese readings or English spellings using 1 minus the edit distance divided by the length of the longer string. A replacement needs a unique best score of at least 0.6 and must match at word boundaries. Dates, quantities, speaker labels and recording timestamps are excluded. The saved transcript stays unchanged.
3. **Take notes.** The model gets the corrected speech and up to 4,500 characters of material. It is asked to keep both dates if they conflict for the same event. It gets no materials when condensing notes or drafting the document.
4. **Label details from materials.** HereScribe checks the document against the speech before those replacements and the materials. It adds “(from materials)” to dates, times and figures found only in the materials. Under **NEXT MEETING**, it checks dates, times and places again against a narrower selection of speech. See [what the label covers](guide.en.md#meeting-materials).

If a “Possible transcription error” mark covers most of a reply, the model is told that the reply could not be confirmed. For standard minutes, if a timestamp in the extracted notes falls within an utterance, HereScribe moves it to the start of that utterance only when the text matches. HereScribe checks recording timestamps cited in the document against the transcript and removes unmatched citations.

## 7. Speed and memory

- Recordings are processed one at a time; the rest wait in a queue.
- Speaker identification (CPU) runs alongside transcription (GPU) when at least 4 CPU cores and enough memory are free: 32 GB on a Mac with correction, 12 GB on Windows or without correction.
- Otherwise the steps run one after another, using the same method.

| One hour of audio (M5 Max, 64 GB) | Time |
|---|---|
| Speakers on one core, after transcription | 8 min 57 s |
| Speakers on several cores, during transcription | **6 min 23 s** |

## 8. Architecture

```text
Browser --> server.py --> jobs.py --> worker.py (one process per job)
            127.0.0.1     storage,    |-- asr_engine.py (one process per model)
                          queue       |-- speakers.py   (separate process)
                                      +-- Ollama        (127.0.0.1)
```

| Part | Details |
|---|---|
| Server | Python 3.12 standard library, no web framework (segno is used only to draw QR codes) |
| Interface | HTML, CSS and JavaScript, with nothing loaded from a CDN |
| Storage | No database. One folder per note. The original transcript is kept separately from your edits |
| Mac and Windows | Differences are confined to `engines_*.py` (models), `system_*.py` (OS features) and `ollama_*.py` |
| Dependencies | Versions pinned in `uv.lock` |
| Speech models | Revision and SHA-256 pinned; a file that does not match is not used. Models for AI correction are downloaded and checked by Ollama |
| Updates | Ed25519 signature and SHA-256 verified; if the new version does not start, the previous one is restored |

### Network protection

- The server listens only on `127.0.0.1`, never on your local network.
- Phone connections are encrypted and relayed by Tailscale, and accepted only from the owner's registered devices.
- Ollama is also reached only at `127.0.0.1`. Proxy settings are ignored and cloud models are refused.
- Browser requests are checked by Host, Origin, Sec-Fetch-Site and a custom header. A CSP blocks the page from contacting other sites.

See [security](SECURITY.md) (Japanese) for the threats considered and what is not protected.

## 9. Clear voice, for listening

A second version of the recording, made only for playback. Transcription does not use it, and the recording itself is never changed.

1. The audio is converted to 16 kHz mono and split into 60-second pieces. Each piece also gets the 3 seconds before it and the 0.2 seconds after it, so the joins do not change the sound.
2. A speech enhancement model, [DPDFNet-8](https://huggingface.co/Ceva-IP/DPDFNet) (about 15 MB, runs on the CPU), reduces the background by up to 20 dB. Removing all of it would also cut into the voices.
3. Rumble below 70 Hz is removed, the loudness of voices is evened out, and clipping is prevented.
4. The result is saved as an m4a file of the same length, about 20 MB per hour.

It is made in the background at low priority after transcription, or when you open an older note. One hour of audio takes about 2 minutes on an M5 Max.

We measured it by mixing synthetic Japanese speech with real noise from the [DEMAND](https://zenodo.org/records/1227121) recordings, with the noise 5 dB louder than the voice.

| Noise | Voice level | Voice above background | Intelligibility (STOI) |
|---|---|---|---|
| Car | −44 → −21 dB | 2 → 28 dB | 0.98 → 0.97 |
| Bus | −44 → −21 dB | 1 → 30 dB | 0.97 → 0.97 |
| Café | −44 → −24 dB | 2 → 14 dB | 0.71 → 0.79 |

In recordings that are already quiet and clear, and where two people talk at once, STOI drops slightly because processing alters the voice a little; you can switch to the original sound. We have not run a listening test with people.

## 10. Models we tested but did not adopt

We tested [GPT-OSS Swallow](https://swallow-llm.github.io/gptoss-swallow.ja.html), a Japanese-enhanced model from Institute of Science Tokyo and AIST, for correction and document writing.

| Model | Errors, meeting C | Errors, meeting D | Time per section |
|---|---|---|---|
| **Gemma 4 31B (adopted)** | **29.5%** | **20.5%** | 3.4 s |
| GPT-OSS Swallow 120B | 34.7% | 24.5% | 29–35 s |
| GPT-OSS Swallow 20B | Stopped: no answers returned | Not measured | 72 s |

- **120B:** Its minutes were about as accurate as Gemma 4's. Its corrections had 4 to 5 points more errors and took 8 to 10 times as long.
- **20B:** It often kept reasoning until it hit the output limit and returned no answer.
- These results are for this task and these settings, not a ranking of the models. We used unofficial GGUF conversions, so the official setup may give different results.

See the [test conditions and full results](accuracy.md#gpt-oss-swallow-を試した結果) (Japanese).

## Limits

- Overlapping speech, distant microphones and noise increase errors in both the text and the speaker labels.
- If several models mishear something the same way, correction cannot fix it and it is not flagged.
- There is no live transcription, because the whole recording is examined before it is split.

## Source code

| Topic | File |
|---|---|
| Splitting, running the models, correction | [app/asr.py](../app/asr.py) |
| Model back ends | [app/engines_mac.py](../app/engines_mac.py), [app/engines_windows.py](../app/engines_windows.py) |
| Lost-speech check | [app/dropped.py](../app/dropped.py) |
| Speakers and matching to text | [app/diarize.py](../app/diarize.py), [app/speakers.py](../app/speakers.py), [app/align.py](../app/align.py) |
| Reading and passing on a note’s materials | [app/material_store.py](../app/material_store.py), [app/worker.py](../app/worker.py) |
| Document generation and assembly of standard minutes | [app/reports.py](../app/reports.py), [app/minutes.py](../app/minutes.py), [app/minute_review.py](../app/minute_review.py), [app/minute_details.py](../app/minute_details.py) |
| Passage selection, spelling checks and source labels | [app/report_materials.py](../app/report_materials.py), [app/report_pairs.py](../app/report_pairs.py), [app/report_numbers.py](../app/report_numbers.py) |
| Clear voice | [app/clear_voice.py](../app/clear_voice.py), [app/listening.py](../app/listening.py) |
| Phone connection | [app/remote.py](../app/remote.py) |
