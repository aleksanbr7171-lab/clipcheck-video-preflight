# ClipCheck — local video preflight

**Version 0.1.0.** ClipCheck is a small, originally written Python command-line tool that checks an edited video before an upload. It combines media metadata, full FFmpeg decode, audio silence and true-peak measurements, optional packet timing, and a source-to-export comparison in one readable report. It never publishes, uploads, edits, or transcodes the input files, and it has no telemetry, API keys, or network dependency. It only inspects local files and writes a JSON report if asked. A file can pass these checks and still be visually wrong, poorly edited, or unsuitable for publication.

## Requirements

- Python 3.9+ (standard library only; tested on Python 3.12.16 on Linux).
- FFmpeg and ffprobe on PATH, with decoders for your media and the `silencedetect` and `ebur128` filters. Tested on FFmpeg 7.1.6. Test fixture generation additionally needs `libx264` and `libx265` encoders.
- No installation, account, subscription, or internet access is necessary once the prerequisites are installed. Windows/macOS have not been tested; use the corresponding `python`/`python3` executable and installed FFmpeg binaries.

Clone or download the repository and run in its root directory. Generate the example fixtures locally first:

```sh
python clipcheck.py --help
python examples/make_fixtures.py examples/fixtures
python clipcheck.py examples/fixtures/short_sdr.mp4 --profile short --check-cfr
python clipcheck.py examples/fixtures/short_sdr.mp4 --profile short --json
python clipcheck.py examples/fixtures/horizontal_hlg.mp4 --expect-color hlg --check-cfr
```

For an actual render:

```sh
python clipcheck.py edited.mp4 --profile long --expect-codec hevc --expect-color hlg --check-cfr --source camera.mov --allow-aspect-change --json-out report.json
```

Example deliberately detects an HDR-to-SDR retag/conversion signal and changed framing:

```sh
python clipcheck.py examples/fixtures/short_sdr.mp4 --source examples/fixtures/horizontal_hlg.mp4 --strict
```

If the output's ratio or color signaling intentionally changes, use `--allow-aspect-change` or `--allow-color-change` to record that choice. They downgrade the relevant comparison to INFO; they do not prove the transformation correct. A source signaling Dolby Vision and an export lacking that signal remains a warning for review, even if an HLG base-layer master was intended. YouTube accepts appropriately signaled HLG/Rec.2020 HEVC 10-bit in MP4 and transcodes for SDR displays as needed; ClipCheck does not test the actual upload. [Official YouTube HDR requirements](https://support.google.com/youtube/answer/7126552?hl=en-GB).

## Checks and reporting

| Check | Behavior |
|---|---|
| Input | Existing local regular file only; FFmpeg/ffprobe process inputs with a file/pipe protocol whitelist and never execute shell commands. |
| Duration & orientation | Container duration (video-stream fallback); display orientation includes sample aspect ratio (1:1 assumed if unspecified) and 90/180/270-degree display rotation; arbitrary rotation is unknown. |
| Decode | Full FFmpeg decode of all mapped video/audio streams to a null sink with error escalation, no output media. No claim of successful target-device playback. |
| Video/audio information | Codecs, dimensions, average/nominal frame rate, audio tracks, sample rate, channels. Optional expected video codec. Attached cover art is excluded from selection of primary video. Multiple actual video streams warn; detailed video checks use the first. |
| Audio | All audio streams are analyzed with `silencedetect` and `ebur128`. Defaults: ≤ −40 dB for ≥ 1.5 s, and true-peak risk threshold ≥ −1 dBFS. These are configurable editorial heuristics, not universal defects. Silence detection is combined within each track, not a per-channel fault detector. A peak warning does **not** prove digital clipping or distortion; silence may be intentional. Silence and non-finite loudness/peak may be represented as JSON `null`. |
| HDR | Classifies explicit HLG (`arib-std-b67`), PQ (`smpte2084`), recognized SDR transfers, or UNKNOWN. Reports bit depth, color transfer, primaries, matrix, range and visible stream side-data types. Rec.2020 and 10-bit checks warn if inconsistent. PQ mastering display side data not visible at the stream level warns, not a proof of absence. Dolby Vision stream signaling is noted, not dynamic metadata validated. |
| Source-to-export | Source is metadata-only by design. Warns on HDR→SDR, other color signaling/bit-depth changes, loss of visible Dolby Vision signal, and >2% display ratio change. It cannot infer whether an image was actually stretched, cropped, padded, retagged, or incorrectly tone-mapped. A valid-looking tag does not establish correct pixel colors. |
| Packet timing (`--check-cfr`) | Inspects video packet PTS sorted into presentation order; compares positive intervals and packet durations against median, with one timestamp tick tolerance. Reports uneven timing/unknown metadata without calling intentional VFR invalid. Does not detect dropped motion frames when PTS happens to be regular. |
| Report | Human display by default; `--json` emits JSON to stdout; `--json-out new.json` creates an additional new local JSON file and refuses overwriting existing files or media inputs. Reports include file basenames, never copy arbitrary metadata tags or contain media bytes; keep them private if filenames are private. |

Profiles are **local workflow policies, not platform rules**: `generic` has no orientation or duration limits and warns if sound is missing; `short` expects vertical and ≤180 s, `long` expects horizontal and 420–720 s. Both short/long require audio unless `--allow-no-audio`. Override `--orientation`, `--min-seconds`, or `--max-seconds`; `--require-audio` also works for generic. Other switches include `--expect-color any|sdr|hlg|pq`, `--expect-codec h264|hevc|...`, `--silence-db`, `--silence-seconds`, `--peak-db`, `--timeout` (per subprocess, default 900 s), and `--metadata-only` (fast, explicitly incomplete). A metadata-only report warns that decode/audio checks were skipped.

| Status | Meaning | Exit code |
|---|---|---|
| PASS | No current policy errors/warnings; no subjective/visual sign-off implied. INFO may exist. | 0 |
| WARN | Technical risk or incomplete check; review intentionally changed attributes and audio. | 0 normally, 1 with `--strict` |
| FAIL | Broken/unreadable file, failed decode, required audio absent, explicit expected property mismatch, invalid policy/inputs, or report write failure. | 2 |

`ffmpeg`/`ffprobe` process untrusted media using their own libraries; use maintained builds and safe local files. Protocol restrictions prevent common direct remote fetches, but this is not a security sandbox; some local media containers/playlist formats can reference local files. Source/export checks are never cloud uploads. There is no auto-fix, batch mode, GUI, pixel-by-pixel comparison, loudness normalization, scene recognition, rights verification, or upload functionality in v0.1.0. Long files may take time to decode; use `--metadata-only` for an explicitly incomplete first look.

## Synthetic examples and tests

The tiny sample videos generated by the example script are produced from FFmpeg `testsrc2` and synthetic test tones or silence (no real footage, voices, or music). `horizontal_hlg.mp4` is a synthetic **metadata test**, not a color-graded HDR reference. Generate the examples by running `python examples/make_fixtures.py examples/fixtures`; the script refuses to overwrite an existing target. `python -m unittest discover -s tests -v` creates disposable additional fixtures in a temporary directory, tests the actual CLI subprocess, then removes those fixtures. See `QA.md` for measured test results.

## Prior art and practical niche

- [FFmpeg/ffprobe](https://ffmpeg.org/ffprobe.html) supply the underlying media inspection and decoding; ClipCheck intentionally builds on these established tools instead of asserting a novel codec analyzer.
- [MediaInfo](https://mediaarea.net/en/MediaInfo) offers an extensive media metadata view. ClipCheck is narrower: a single command with workflow thresholds, decode status, audio checks, and source/export comparison for a local editing handoff.
- [BAVC QCTools](https://bavc.org/programs/preservation/quality-control-tools-video-preservation/) provides advanced visual signal inspection and batch archival QC. ClipCheck does not replace or compete on that breadth; it is a lightweight pre-upload gate for short/long edit deliveries and HDR-source/export metadata mismatches.

The narrow contribution is convenience and reproducibility: combine familiar technical checks with explainable exit codes and a source-versus-export warning workflow, no software stack beyond Python/FFmpeg. It is not claimed to be the first or only utility implementing those ideas.

## License

Licensed under the [MIT License](LICENSE). FFmpeg is an external dependency, not included or relicensed here. Contributions and reproducible bug reports using synthetic or properly authorized non-sensitive fixtures are welcome.
