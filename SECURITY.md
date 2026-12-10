# Security

## Intended deployment

The QCM is a lab instrument, built to sit on an isolated bench network with
the PC that controls it. It is not designed to be reachable from the internet
or from an untrusted network:

- The web UI and its HTTP and WebSocket API have no login. Anyone who can
  reach the board can start and stop measurements, change settings and
  calibrations, and drive the Peltier controller.
- The service runs as root, because it memory-maps `/dev/mem` and loads the
  FPGA bitstream.
- A stock Red Pitaya OS ships with SSH login `root` / `root`. Change that
  password on every box.

Keep the instrument behind a dedicated switch or a direct cable to its control
PC, or behind a firewall that only lets that PC in.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately
through GitHub's
[private vulnerability reporting](https://github.com/Flint2082/QCM_red_pitaya/security/advisories/new)
instead. Describe the problem and how to reproduce it, and say which version
you found it in (see [CONTRIBUTING.md](CONTRIBUTING.md#reporting-a-problem-or-asking-a-question)).

This is a research project, so there is no fixed response time.
