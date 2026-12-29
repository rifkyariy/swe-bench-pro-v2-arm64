# SWE-Bench Pro V2 on ARM64 (unofficial)

Run [SWE-Bench Pro V2](https://github.com/scaleapi/SWE-bench_Pro-os/tree/main/v2) tasks natively on ARM64 Linux, without emulation and without downloading about 1.1 TB of images first. Tested on an NVIDIA DGX Spark (GB10).

> [!IMPORTANT]
> **Unofficial, independent community project.** It is not made, endorsed, reviewed or supported by Scale AI, and has no connection to the company or to the authors of SWE-Bench Pro.
>
> - It uses only publicly available material: the public V2 release and public community ARM64 images.
> - Results from this setup are **not** official SWE-Bench Pro V2 scores. Do not submit or present them as such.
> - "SWE-Bench Pro" is named only to say which benchmark this works with. For the official benchmark, go to [scaleapi/SWE-bench_Pro-os](https://github.com/scaleapi/SWE-bench_Pro-os).
> - Please report problems with these scripts here, not to Scale AI.

No images are hosted here, only scripts and validation results.

## Status

**All 11 tasks tested so far are valid, one of them only after we corrected a flaw in its test**, with at least one valid task in each of 10 projects (2026-12-29, DGX Spark). This is a first check, not the full 642.

| Project | Task | Verdict | With the reference fix | With no change | Real fix was in the image's git history | Mean test time |
|---|---|---|---|---|---|---|
| NodeBB__NodeBB | `445b70de` | valid | 3 of 3 pass | 3 of 3 fail | yes | 7 s |
| ansible__ansible | `bec27fb4` | valid | 3 of 3 pass | 3 of 3 fail | yes | 29 s |
| element-hq__element-web | `4fec4368` | unstable | 2 of 3 pass | 3 of 3 fail | yes | 20 s |
| flipt-io__flipt | `84806a17` | valid | 3 of 3 pass | 3 of 3 fail | yes | 69 s |
| future-architect__vuls | `e6c0da61` | valid | 3 of 3 pass | 3 of 3 fail | yes | 305 s |
| gravitational__teleport | `288c5519` | valid | 3 of 3 pass | 3 of 3 fail | yes | 136 s |
| internetarchive__openlibrary | `fad4a40a` | valid | 3 of 3 pass | 3 of 3 fail | yes | 2 s |
| navidrome__navidrome | `bf2bcb12` | valid | 3 of 3 pass | 3 of 3 fail | yes | 23 s |
| protonmail__webclients | `5e815cfa` | valid | 3 of 3 pass | 3 of 3 fail | no | 91 s |
| qutebrowser__qutebrowser | `e15d2663` | valid | 3 of 3 pass | 3 of 3 fail | yes | 7 s |
| element-hq__element-web | `4fec4368` | **valid (test fixed)** | 6 of 6 pass | 6 of 6 fail | yes | 20 s |
| element-hq__element-web | `a692fe21` | valid | 3 of 3 pass | 3 of 3 fail | yes | 33 s |

- The first ten were picked at random, one per project. The second element-web task replaces the unstable one.
- The unstable task had a flaw in its own test, not an ARM problem. It is corrected here, see [Corrected tests](#corrected-tests).
- In 10 of 11 images the real fix could be found in the git history before cleaning, so do not use the V1 images for an agent without cleaning them.
- Full data: [results/2026-12-29.json](results/2026-12-29.json). Valid task names: [results/valid.txt](results/valid.txt).

## What comes from where

| Part | Source |
|---|---|
| Task text, tests, reference fixes, limits | Official V2 ([corrected tests](#corrected-tests) are marked), commit [`66f9276`](https://github.com/scaleapi/SWE-bench_Pro-os/tree/66f92766bba642462d4bbe5479e83f91f9211862/v2) |
| ARM64 images | [`bdqnghi/sweap-images`](https://hub.docker.com/r/bdqnghi/sweap-images), built for **V1** by [bdqnghi/swe_benchmark_arm](https://github.com/bdqnghi/swe_benchmark_arm), commit [`b2834f1`](https://github.com/bdqnghi/swe_benchmark_arm/tree/b2834f1b0cf94294f409e93c7dccc398b0a2699b) |
| History cleaning, sealed sandbox, validation, partial download | This repository |

## How this relates to V1

The images we start from were made for V1. What their authors [report](https://github.com/bdqnghi/swe_benchmark_arm):

- all 731 V1 instance images and 69 base images built natively for ARM64, also on a DGX Spark
- 731 of 731 V1 reference fixes pass with the official V1 harness
- toolchains and packages pinned to the versions in the official images; the listed exception for SWE-bench Pro is PyQt5 for qutebrowser, which comes from source or the distribution

V2 is not the same benchmark. According to its [release notes](https://github.com/scaleapi/SWE-bench_Pro-os/blob/66f92766bba642462d4bbe5479e83f91f9211862/v2/README.md):

| | V1 | V2 |
|---|---|---|
| Tasks | 731 | 642 (89 dropped after review) |
| Base commits | - | same as V1, which is why V1 images can be reused |
| Problem statements | original | 529 rewritten |
| Test patches / reference fixes | original | 214 / 38 revised |
| Official images | `jefzda/sweap-images` | new images, x86-64 only; **211 got dependency fixes** |
| Git history in the image | ARM64 V1 images: real fix found in 10 of 11 we checked | cleaned |

So a V1 image may not work for a V2 task, mainly because of those 211 dependency fixes. That is why every task is validated here before use, and why V1's "731 of 731" does not carry over.

## How a task is validated

1. Pull the ARM64 image and check that it starts from V2's base commit.
2. Remove every commit that is not part of that starting point, then check that the real fix can no longer be found. Changed files that the V1 build left behind go back to the base commit, as in the official V2 image we compared with: V2's fixes do not apply otherwise (seen with `go.work.sum` in flipt).
3. Run V2's own tests in fresh containers: with the reference fix (must pass) and with no change (must fail), 3 times each.

Only a task that gives the right answer all six times is `valid`. The repeats matter, but three are not always enough: in the first run an element-web task failed 1 of 3 times with the reference fix, and in a second run the same task passed 3 of 3. Tasks caught like this are either corrected (see below) or listed in [known_unstable.txt](known_unstable.txt), which `--valid` skips. Raise `--repeats` to catch more.

## Corrected tests

A few lines in a test can make a right solution fail at random. Where the cause is clear, [test_fixes/](test_fixes) holds a corrected version of that part of V2's test patch. Rules: the correction may only remove the randomness, never change what is checked, and it must be proven.

| Task | Flaw | Correction | Proof |
|---|---|---|---|
| element-web `4fec4368` | Two devices should have the same age, but the test reads the clock separately for each. If a millisecond passes in between, their order flips and 3 tests fail | One line: the second device reuses the first one's time | With a clock forced to tick on every read, the original fails 3 of 3 runs and the correction passes 3 of 3. With the normal clock, all 12 validation runs are right |

Corrections are on by default and marked `(test fixed)` in the report. Use `--official-tests` to run V2's files unchanged. **Say so when you report scores with corrected tests.**

## Downloading only what you need

All 642 images add up to about 1.1 TB (estimated from the Docker Hub sizes of 100 tasks, 10 per project). You rarely need all of them:

| Mode | Command | On disk |
|---|---|---|
| Look first | `python3 validate.py --dry-run` | no images |
| Download, test, delete | `python3 validate.py --per-project 3 --rolling` | only the tasks being tested |
| Keep the first 100 | `python3 validate.py --valid 10` | 100 valid tasks: at most 174 GB download, roughly 400 GB unpacked |
| Add the next batch | `python3 validate.py --valid 20` | the first 100 stay, new ones are added |

How `--valid N` works:

- Each project has one fixed random order (`--seed`). Tasks are tested in that order until N are valid.
- Valid images stay cached, so many models can run on the same tasks without downloading again. Rejected images are deleted.
- The order never changes, so a larger N continues where the last run stopped. Finished tasks are not tested again.
- The chosen tasks are written to `work/valid.txt`.
- Cleaning happens in a container that is then saved, not with `docker build`, because the build cache would keep the space of deleted images in use.

Good to know: Docker Hub limits how many images you can pull without logging in, so use `docker login` for larger batches. `protonmail__webclients` images are by far the largest, about 6 GB each to download. `tutanota` is skipped because V2 has only 4 of its tasks.

## Making it faster

Measured on the DGX Spark, so the design follows where the time really goes:

| Where time or space goes | What helps | Measured |
|---|---|---|
| Go projects recompile everything in every fresh container | `--warm`: compile the untouched project once and save it in the image | flipt: all six validation tests 413 s to 21 s plus 109 s to compile, same verdicts. vuls: 305 s to 11 s per test after a one-time 374 s (single run) |
| Images of one project repeat the same layers | Docker downloads shared layers once; keep a project's images together | 4 images each of element-web, flipt, teleport and protonmail: 47.8 GB listed, 31.1 GB actually distinct |
| Restarts | Finished tests and tasks are kept | - |

- **Is a warm cache fair?** It is built from the project before any change, and the hidden tests are not in the container at that point, so an agent can learn nothing from it. It needs 0.7 to 1.7 GB more disk per task in the two projects measured.
- **Why not Redis?** It speeds up many small lookups. Here the time goes into multi-gigabyte image layers and running tests, and the task list is a small local file.
- **Several machines?** A local registry mirror would let them share one download. Not tested here.

## The sealed sandbox

Tests run on a Docker network with no way out. `sandbox.sh` creates it and proves it before every run:

| Can a container reach | Normal Docker | Sandbox |
|---|---|---|
| The internet, by address or by name | yes | no |
| Services on the host | yes | no |
| Another container | yes | no |
| Itself (localhost) | yes | yes |

The same probes run on normal Docker as a control, so a broken probe cannot look like a sealed network. The only way in is `docker exec` from the host. It is a network seal, not a virtual machine: containers share the host's kernel.

This is stricter than official V2, whose grading step keeps internet access because a few Go tasks download modules while testing. Such a task gets the verdict `needs internet` here and is not used: 2 of the first 5 flipt tasks do.

## Run it

You need ARM64 Linux, Docker 28 or newer, git, Python 3.8 or newer, and 100 GB free. The sandbox check also needs an SSH server on port 22 of the host, as something it must be able to reach from normal Docker and not from the sandbox.

```bash
python3 validate.py --self-test
```

```bash
python3 validate.py --valid 1
```

Results go to `work/report.md` and `work/results.json`, logs to `work/runs/`. If it stops, run the same command again. A validated task is the local image `swebench-pro-v2-arm64:<dockerhub_tag>`.

| Option | Default | Meaning |
|---|---|---|
| `--workers` | 2 | Tasks tested at the same time (1 CPU and 4 GB each) |
| `--repeats` | 3 | Times each test is repeated |
| `--per-project` | 1 | Tasks per project, without `--valid` |
| `--warm` | off | Go projects: compile once before the tests |
| `--rolling` | off | Delete each task's images after its tests |
| `--valid N` | off | Per project, test until N tasks are valid and keep those |
| `--official-tests` | off | Do not apply the corrections in `test_fixes/` |
| `--seed` | 2026 | Changes the order of the tasks |
| `--work` | `work` | Folder for the results |

## Limits

- Tested on 11 tasks so far. The `--valid` mode has not yet been run on a large batch.
- Scores from these images are not official V2 scores. Report the task list and this setup with them.
- `valid` means the reference fix passes and an empty change fails. It does not prove the image is identical to the official one.
- The V2 tests themselves have [known open issues](https://github.com/scaleapi/SWE-bench_Pro-os/issues/133), including ways a solution could fake a pass.

## Credits

- [SWE-Bench Pro](https://arxiv.org/abs/2509.16941) and [V2](https://arxiv.org/abs/2610.24206) by Scale AI, [MIT licence](https://github.com/scaleapi/SWE-bench_Pro-os/blob/main/LICENSE)
- ARM64 images and build scripts by [bdqnghi](https://github.com/bdqnghi/swe_benchmark_arm), [MIT licence](https://github.com/bdqnghi/swe_benchmark_arm/blob/main/LICENSE)

The projects inside the images keep their own licences.
