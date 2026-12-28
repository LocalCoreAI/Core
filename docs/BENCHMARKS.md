# Performance and validation

## Inside Core

![Time to complete each of two live trials per suite](images/lab.svg)

All eight live trials passed on the installed Swift server using an isolated test database. The first 4K retrieval test took 3.19 seconds and the repeat took 0.13 seconds. Cache reuse is a possible explanation. Two samples are insufficient to predict typical latency. [Trial timings](data/core-lab.csv)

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
