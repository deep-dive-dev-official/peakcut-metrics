**English** · [Русский](README.ru.md)

# What PeakCut costs a laptop

[PeakCut](https://github.com/haziqahmedqasmi/PeakCut) watches live streams, asks an AI where the good moments are and
cuts them into short vertical clips. I ran it on an ordinary laptop in December 2026 and wrote down the load every 10
seconds. This repository has the raw data, the code that collected it and the script that turns it into every number
and chart below.

**Short answer:** one stream takes about 11% of an i5-1235U and 2 GB of memory. The AI costs about $0.03 per hour of
stream. No graphics card is needed.

![Processor load](charts/cpu.en.svg)

![Memory](charts/memory.en.svg)

![Tokens](charts/tokens.en.svg)

| Streams at once | Hours of data | Processor, whole laptop | Processor, PeakCut | Memory, PeakCut | CPU temperature |
|---|---|---|---|---|---|
| 0 | 224.7 | 7.5% | 0.2% | 1.3 GB | 46 °C |
| 1 | 128.8 | 18.3% | 11.3% | 2.0 GB | 53 °C |
| 2 | 29.6 | 27.6% | 22.1% | 2.1 GB | 58 °C |
| 3 | 4.8 | 43.8% | 36.0% | 4.1 GB | 63 °C |

- **Peak memory:** 7.6 GB, while working on a long uploaded video, not a live stream.
- **Speech to text:** 202 hours of live speech, recognised 16 times faster than real time on the processor.
- **Clips:** 135 renders, 13 seconds on average for a 30-second clip.
- **AI:** 8,659 calls, 29.8 million tokens read. 89% of them went on checking live speech for moments.
- **Gemini, 3 to 25 December:** $4.58 at list price. This is worked out from tokens, it is not a bill.

## Setup

| | |
|---|---|
| Processor | Intel Core i5-1235U, 10 cores, 12 threads |
| Memory | 16 GB, swap turned on from day 7 |
| Graphics card | RTX 2050, **not used** (no driver installed) |
| System | Linux, a laptop also used for other work |
| PeakCut | [Modified copy](https://github.com/deep-dive-dev-official/PeakCut/tree/custom) with Russian speech; the code changed during the month |
| Speech to text | On the laptop: GigaAM v3 for Russian, Parakeet TDT 0.6b v2 for English |
| AI until 25 December | Gemini 3.5 Flash-Lite, through the API |
| AI from 25 December | GPT-6 Luna and GPT-6.3 Astra, through Codex with a ChatGPT subscription |
| Work | Live streams recorded at up to 720p, almost all in Russian; clips of 15 to 60 seconds |
| AI checks | Every 3 minutes and on spikes in sound or chat; at most 4 clips an hour per streamer |

## Check it yourself

Python 3.10 or newer, nothing to install:

```sh
git clone https://github.com/deep-dive-dev-official/peakcut-metrics
cd peakcut-metrics
python analyze.py --check   # do the published results match the data?
python analyze.py           # work everything out again
```

Results are in [`results/`](results), including a [day-by-day table](results/days.csv).

## How it was measured

- [`collector/metrics.py`](collector/metrics.py) ran inside PeakCut and used `psutil`. PeakCut's load includes the
  programs it starts, such as ffmpeg.
- Processor load was worked out in two ways: from the load at each moment, and from the total processor time used. They
  differ by 0.2 points at most.
- **Streams are counted by speech, not by PeakCut's own counter.** The counter was wrong: on day 16 it said 2 recordings
  for 13 hours with no speech and almost no network traffic. Speech in each 5 minutes, divided by 5 minutes and
  rounded, gives the number of streams.
- **Memory is averaged only while swap was nearly empty** (up to 500 MB). When Linux moves part of a program to swap,
  its memory looks smaller than it is.
- Time when the laptop slept, and one speech piece that "took" 50 minutes because of it, are left out.

## What this does not prove

- It is one laptop. Yours will give other numbers.
- Three streams have under 5 hours of data, mostly from the first days. Treat that row as rough.
- A stream where nobody talks counts as no stream. That makes the "0 streams" row slightly high.
- The Gemini and Codex periods had different streams. Codex also adds its own instructions to every question.
- Power was recorded for only about 5 hours, so there is no conclusion about it. The first watt reading after a start
  is garbage.
- Network and disk traffic are for the whole laptop.
- Clip quality and views were not measured here.

## Data

`data/*.csv.gz`. `t` is seconds from the start and joins `machine` with `procs`; `day` is a 24-hour piece from the
start, and day 1 began on 3 December 2026.

| File | One row is | What is in it |
|---|---|---|
| `machine` | 10 seconds | processor (%), memory and swap (MB), network and disk since the last row (MB), temperature, power (W), PeakCut's total processor time (s), PeakCut's counter of recordings |
| `procs` | 10 seconds and one kind of program | how many are running, processor (% of the whole laptop), memory (MB) |
| `ai_calls` | one AI call | model, purpose, seconds, tokens by kind |
| `work` | one piece of speech or one clip | seconds it took (`seconds`), its own length (`media_s`) |
| `disk` | 5 minutes and one folder | size (GB) |

Before publishing I replaced streamers' names with numbers and clock time with `t`. I left out stream titles, raw AI
answers, battery level and free disk space. [`tools/export.py`](tools/export.py) shows exactly how. Bad rows were kept.

## Licence

Code: [MIT](LICENSE). Data, results and charts: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), credit
DeepDiveDev. This is an independent test, not an official PeakCut project.
