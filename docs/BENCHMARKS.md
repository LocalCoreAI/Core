# Performance and validation

## Inside Core

![Time to complete each of two live trials per suite](images/lab.svg)

All eight live trials passed on the installed Swift server using an isolated test database. The first 4K retrieval test took 3.19 seconds and the repeat took 0.13 seconds. Cache reuse is a possible explanation. Two samples are insufficient to predict typical latency. [Trial timings](data/core-lab.csv)

## Core as an agent

`benchmarks/core_agent.py` compares two versions of Core on fifteen tasks: building, extending and refactoring projects, finding bugs, a security review, implementing a documented interface, recovering from a broken setup, long context, exact instructions and a simple question. Three tasks were kept out of the development of the prompts. Hidden checks are written to disk only after the agent has stopped. `validate` proves without a model that each set of checks passes a good solution and fails a flawed one.

The first version of the Core space against the runtime that keeps a record of its work, on eight tasks with four repeats each. Same model, engine and PC, December 29, 2026. Two of the eight were kept out of development.

| 32 runs each | First version | With the record |
| --- | ---: | ---: |
| Hidden checks passed | 471 of 512 | 472 of 512 |
| of these, tasks kept out of development | 126 of 140 | 125 of 140 |
| Runs with every check passed | 11 | 10 |
| Median time | 64 s | 117 s |
| Total time | 2,978 s | 4,083 s |
| Generated tokens | 257,181 | 347,979 |
| Requests to the model | 339 | 577 |

- **It does not solve more, and it was slower.** Generation speed was the same, about 85 tokens per second. The time went into more and smaller steps. One of the 32 runs ended without a reply.
- The thinking limit for each step had been halved. In a comparison that was stopped after five tasks, the old limit took 288 s instead of 393 s, with 61 and 62 of 64 checks passed. The old limit is back. That is a small sample, and the full comparison was not repeated with the final code.
- The second reading once ran on all larger work. Graded right before and right after it in the same 32 runs, it repaired five checks and broke two (480 and then 483 of 512), for 39% more tokens and about 50 seconds per run. It now runs only on request.
- An earlier version passed every check in 14 of 18 runs, and nearly the same code passed 8 of 18 later. Differences of that size are noise here.

### Large builds, January 1, 2027

Seven tasks that set 17 to 28 rules each, such as a folder backup, a job queue or a template engine. Since this version Core thinks such work through before the first code. Qwen 4 (`qwen4-35b-a3b-ud-iq4_xs-256k`) on PolyStrata poly.19, Radeon with 16 GB.

| | Hidden checks passed | Time for the seven | Generated tokens |
| --- | ---: | ---: | ---: |
| Before, effort High | 143 of 153 | 33 min | 134,000 |
| Now, effort High | 143 of 153 | 49 min | 214,000 |
| Now, effort Extra high | 149 of 153 | 74 min | 353,000 |

- This is one run of each task, so it shows little by itself. Over all runs of that day at High, including versions in between, 94% of 580 checks passed, and 91% of 345 before. That is a small gain for about half as much time again.
- The clear gain is at Extra high. The version before was not measured at that effort, so part of it may come from the effort alone.
- Three of the tasks were used for tuning. The other four were not, but two of them were looked at when something went wrong.
- Small tasks did not change: 102 of 107 checks, and 101 on average before.
- Trying the finished program against every rule once more was measured and left out. With the long plan it repaired 4 of 19 remaining mistakes in 20 runs, and none of 4 at Extra high, for about 40% more time.

## Answers before and after the harness overhaul

27 tasks, three repeats each, on the same model, engine, settings and PC. Only Core changed. The questions and the automatic grading (`benchmarks/assistant_cases.py`) were fixed before the first change. A run passes only if every check passes.

| | Before | After |
| --- | ---: | ---: |
| Runs passed | 66 of 81 | 77 of 81 |
| Seconds per passed run | 14.2 | 12.2 |
| Thinking tokens per passed run | 918 | 442 |
| Output tokens per passed run, thinking included | 1,321 | 812 |
| Input tokens per passed run | 5,083 | 6,840 |
| of which not reused from the prompt cache | 3,459 | 3,516 |
| Median time to the first answer text | 3.4 s | 4.2 s |
| Failed tool calls | 5 | 6 |

- Eight of the eleven additional passes are the three memory tasks, 0 of 9 before and 8 of 9 after. Core had no memory between chats before. Without them the result is 66 of 72 before and 69 of 72 after.
- One of the four failures is a crash in the benchmark runner after a correct answer. Another is a correct answer that also mentioned the old value. They still count as failures.
- **Slower than before:** looking up the Python and Rust versions (4.9 to 10.9 s and 4.1 to 7.2 s, now with a page opened for the date), short documents (4.1 to 5.9 s) and one probability question (4.5 to 9.4 s).
- **Still weak:** a long research question with calculations passed 0 of 3 before and 1 of 3 after. Its numbers and sources are mostly right. It tends to fail on one sentence, such as calling the second slowest option the slowest. Six more runs of that question followed. The first three all failed, and one of them exposed a bug: Core had stopped circling thoughts before the first search and then answered without searching. With that fixed and stricter ranking checks, the last three passed 1 of 3.
- After these runs, Core learned to stop answers that repeat a line, and replies with Web on got more tool calls. One more pass through all 27 tasks with that final code passed 26.
- An earlier full run of nearly the same code passed 76 of 81.

These are small samples of a sampled model. Grading looks for facts and contradictions and does not judge style. Reproduce it with `benchmarks/assistant.py`.

## Dictation

Three recognisers ran on this processor with six threads. The general set is 40 clips (634 words) of LibriSpeech test-clean. The technical set is 16 phrases (176 words, 24 special terms) spoken by synthetic voices, so expect real speech to do worse there. "With word list" is Core's own vocabulary and correction step.

| | Parakeet TDT 0.6B v2 (used) | Parakeet Unified English | Whisper Turbo |
| --- | ---: | ---: | ---: |
| Word errors, general | 2.5% | 2.2% | 3.6% |
| Word errors, technical, plain → with word list | 9.7% → 5.1% | 10.8% → 2.8% | 10.2% → 6.3% |
| Special terms right, plain → with word list | 10 → 22 of 24 | 10 → 23 of 24 | 8 → 15 of 24 |
| Median time per phrase | 0.13 s | about the same | 0.85 s |
| Processing time / audio time | 0.028 | 0.024 | 0.16 |
| Peak memory | 949 MB | 1,027 MB | 1,752 MB |

The two Parakeet models are too close to separate with sets this small. Core uses v2 for its licence, steady punctuation and lower memory. Core runs it with four threads: with constant dictation next to it, a reply ran at 102.3 tokens/s against 99.0 alone (three pairs, a difference within noise). Six threads cost about 16% (83.5 against 99.2, four pairs).

One end-to-end run played three technical sentences into a virtual audio cable and recorded them through Core's microphone code. All 31 words were right, the first text appeared after 0.9 s, and the final text 0.2 s after stopping. Reproduce the comparison with `benchmarks/speech.py`.

## Inference engine

![Short chat, agent and prompt processing benchmarks](images/throughput.svg)

| Median | Historical selection | Swift with matched settings | Everyday Swift |
| --- | ---: | ---: | ---: |
| Chat tokens/s | 82.7 | 81.4 | 100.8 |
| Agent follow-up tokens/s | 83.3 | 93.6 | 109.8 |
| 4K input tokens/s | 1,593.3 | 1,691.8 | 2,018.0 |
| 16K input tokens/s | 1,750.5 | 2,738.8 | 3,033.9 |
| First chat token | 345 ms | 507 ms | 225 ms |
| First agent token | 2,523 ms | 2,646 ms | 1,763 ms |

[All configurations and medians](data/engine.csv) · [Historical PolyStrata issue #649](https://github.com/simplexai-labs/PolyStrata/issues/649)

The new sweep ran on Windows 11, an RX 9070 XT 16 GB, Core Ultra 7 270K Plus and 32 GB DDR5. The archive uses base Qwen4 UD-IQ4_XS with poly.13. The new series uses Swift IQ4_XS with poly.18. The engine, model, driver, cache state and available memory changed. This measures whole setups and does not establish model accuracy or isolate a benefit from the desktop.

The archived legacy runner used a 32K context, temperature zero, thinking disabled and document fingerprint `7787e1a9c0f9`. Each repeat included three short chats, two fresh inputs of 4,020 and 16,058 tokens, and six agent requests. Agent medians use the five follow-ups. Runs 1–15 used three repeats. Run 16 and the everyday profile each used five. All 605 new measured requests completed. Warm-up and model loading were excluded.

Run 16 used 12 threads, draft screening, external Q8 MTP and 768 MiB each for reserve and WDDM margin. The everyday profile used 12 threads, embedded MTP, a 1,024 MiB reserve, 768 MiB margin and all remaining experts mapped. It ran first on a warm server. The 16 branches each started a new engine.

## Alpha checks

The native suite passed 24 tests including offscreen rendering. The backend suite passed 197 with seven skipped. A separate live pass succeeded for the Lab, retrieval and scheduling. The full suite skipped Docker-only tests, optional live cases, a legacy profile snapshot and a port-binding case because the external provider was running. The Windows installer passed install, self-check, uninstall, reinstall and a second self-check on the development PC.
