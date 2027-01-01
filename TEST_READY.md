# Offline end-to-end verification

On 2026-12-29 a clean Python 3.14.10 environment on Apple silicon passed all
117 cases with zero skips. The run used CMake 4.5.1, Ninja 1.13.2, Arm GNU
14.3.Rel1 and the pinned C542 packs.

| Tier | Passed |
| --- | ---: |
| Feature coverage | 56 |
| Boundary cases | 37 |
| Combinations | 15 |
| Workflows | 9 |

The runner's 12 isolation and reporting tests also passed. The F411, F446,
G474 and C542 images were cross-compiled. A separate [emulator check](docs/f4-bench.md)
tested the device ID guard on five F411 and ten F446 images. No board was
flashed or exercised.

Reproduce the check with the [setup and isolation guide](TEST_INFRA.md).

```sh
python -m unittest tests/test_e2e_runner.py
python tests/e2e/run_all.py --strict --json
```

Counts are a snapshot. Use the report from the current checkout for review.
The [hardware findings](docs/target-integration-blockers.md) remain open.
