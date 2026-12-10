# Contributing

Thanks for your interest in the QCM. Bug reports, questions about the design,
measurements from your own crystals and code changes are all welcome.

## Reporting a problem or asking a question

Open an [issue](https://github.com/Flint2082/QCM_red_pitaya/issues/new/choose).
The bug report form asks for the details that are usually needed:

- **The version the box runs.** It is shown next to "RED PITAYA · ZYNQ 7010"
  in the header of the web UI, and returned by `GET /version`
  (`http://<pitaya-ip>:8000/version`). It names both the software commit and
  the bitstream.
- **The hardware:** which analog board (V1, or V2 with or without the LTC2986
  temperature front end), and which crystal (cut and profile name).
- **The service log** around the time of the problem, from the Pitaya:
  `journalctl -u qcm --since "1 hour ago"`.

For a security problem, see [SECURITY.md](SECURITY.md) instead.

## How the project is laid out

| part | where | language / tool | documentation |
|---|---|---|---|
| FPGA design | [`model_composer/`](model_composer) | Simulink with the CASPER toolflow, Vivado / Model Composer 2021.1 | [below](#changing-the-fpga-design) |
| Control software on the Red Pitaya | [`src/`](src) | Python (FastAPI) | [src/README.md](src/README.md) |
| Web UI | [`src/static/index.html`](src/static/index.html) | plain HTML + JavaScript, no build step | [src/README.md](src/README.md) |
| PC client and analysis tools | [`tools/`](tools) | Python | [tools/README.md](tools/README.md) |
| Electronics | [`Hardware/`](Hardware) | Altium Designer | [Hardware/README.md](Hardware/README.md) |

## Development setup

The control software runs on the Red Pitaya and talks to the FPGA through
memory-mapped registers, so trying a change to `src/` needs a Red Pitaya with
the bitstream loaded. There is no simulation mode yet.

1. Install the software on the board as described in
   [src/README.md](src/README.md#setup).
2. Develop on a PC, commit, push, and pull on the board:

   ```bash
   cd /root/QCM_red_pitaya && git pull && systemctl restart qcm
   ```

   A change that only touches `src/static/` needs no restart: reload the page.
3. Follow the service log while you test: `journalctl -u qcm -f`.

The PC tools in `tools/` run without hardware on the example data in
[`data/`](data/README.md). Install their dependencies with
`pip install -r requirements-plot.txt` (or offline from `vendor/wheels/`, see
[tools/README.md](tools/README.md)).

## Constraints to keep in mind

- **Everything runs offline.** The instrument and its control PC are often on
  an isolated lab network. The web UI must not load anything from the
  internet: put scripts, styles and fonts in
  [`src/static/vendor/`](src/static/vendor), and the Python wheels the PC
  needs in [`vendor/wheels/`](vendor/wheels).
- **The web UI must run on old browsers.** Some lab PCs run Chromium 72–79.
  Keep the JavaScript at ES2019: no optional chaining (`?.`), no nullish
  coalescing (`??`), no `structuredClone`, no CSS `inset`.
- **Keep the Pitaya's CPU quiet during a measurement.** CPU load shifts the
  board's reference clock, and that reads as mass. New background work on the
  board should be light and infrequent.
- **Formats other people rely on are an API.** The REST and WebSocket API (used
  by [`tools/qcm_client.py`](tools/qcm_client.py)), the run CSV columns and the
  crystal profile format change only in a major release. Add rather than
  rename.

## Changing the FPGA design

The models in [`model_composer/`](model_composer) are built with the CASPER
toolflow on Vivado / Model Composer 2021.1 under Linux. After implementation,
[`tools/generate_and_push.sh`](tools/generate_and_push.sh) converts the
bitstream to `bitstream/top.bit.bin` and commits it together with the `.fpg`
register map and the `.slx` models it was built from. Always commit those three
together: the server loads the newest `.fpg` as the register map for the
bitstream next to it.

## Commits and pull requests

- Write commit messages as `type(scope): what changed`, with `feat`, `fix`,
  `docs`, `chore` or `refactor` as the type, for example
  `fix(zero): a changed T start source restarts the temperature at ZERO`.
  Put the *why* in the body: the diff already shows the what.
- Keep a pull request to one change, and say in the description how you tested
  it: on which board, with which crystal, and what you measured.
- Changes that users will notice go in [CHANGELOG.md](CHANGELOG.md) under
  *Unreleased*.

Releases follow [semantic versioning](https://semver.org/) as described in
[src/README.md](src/README.md#versions): a `fix` bumps the patch number, a
`feat` the minor number, and a breaking change the major number.
