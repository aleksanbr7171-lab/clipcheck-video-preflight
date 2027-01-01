# QA summary — ClipCheck 0.1.0

Date: 1 January 2027. Environment: Linux, Python 3.12.16; FFmpeg/ffprobe 7.1.6. Standard library only, no network, no package install. Test command: `python -m unittest discover -s tests -v`. Initial test-first run failed because the CLI did not exist. During integration, synthetic fixtures were corrected to explicitly encode color VUI and display rotation (not merely supply output options); the suite then passed. Final suite: **19/19 integration tests passed**. Each uses actual subprocesses and generated local test media rather than mocked FFmpeg results.

## Automated coverage (19 tests)

- Valid horizontal/vertical/square or rotated video, explicit expected codec and profile orientation/duration checks.
- 10-bit HLG/PQ and tagged SDR, source/export HDR→SDR and ratio warning, intentional-change INFO acknowledgement; explicit HLG mismatch error.
- Silence (3 s synthetic silent track), true-peak clipping risk (synthetic constant signal), missing audio and explicitly allowed audio absence.
- Correct packet timing and synthetic variable-frame-timing warning; full decode; truncated and invalid containers.
- Human and JSON output; metadata-only incomplete warning; non-local input rejection; no existing report or input overwritten.

Generated examples were actually run with the documented commands: the 2 s SDR short and the 2 s synthetic HLG horizontal example both returned PASS and exit 0 (full decode and CFR timing pass, 25 fps, audio present). Synthetic fixtures are test-signal patterns, not color-graded HDR references; no protected music or private footage is included.

## Boundaries

These checks are a reproducible technical preflight, not a review of emotional impact, aesthetics, legal rights, face naturalness, actual color fidelity, compression quality, playback on a specific device, or transcoding after a platform upload. The checks are not a guarantee of valid media; FFmpeg can decode some damaged files despite flaws and metadata may be inaccurate. True-peak threshold is a risk heuristic. HLG/PQ tags are inspected, not visually verified. No frame-by-frame pixel comparison, dynamic metadata validation, multi-file batch mode, or automatic fixing. Windows and macOS not tested. No telemetry, account or payment is required. No claim is made about user counts or adoption.
