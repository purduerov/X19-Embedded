# X19 Embedded

Start with `python rov.py context <topic>` for the branch, local edits, source
locations and a suggested host check. Use `python rov.py memory search <topic>`
for past decisions. The guides are indexed in [docs/INDEX.md](docs/INDEX.md).

Treat the four 12 V outputs as potentially live at power-up. G474 is a development
board. Check [hardware blockers](docs/target-integration-blockers.md) before
planning hardware work. `rov.py run` can flash hardware. Use `build` to compile.

Keep HAL in the platform layer. After C or header edits, run
`python rov.py lint --format-check --compact`. Run `python rov.py test --compact`
for the host suite. Report `python rov.py test --target --compact` readiness
failures separately. Host checks cannot establish electrical readiness.
