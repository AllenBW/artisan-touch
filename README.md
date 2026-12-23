Artisan Touch
=============

[![Checks](https://github.com/AllenBW/artisan-touch/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/AllenBW/artisan-touch/actions/workflows/checks.yml)

A touch-first fork of [Artisan](https://github.com/artisan-roaster-scope/artisan), the open-source software for recording, analysing and controlling coffee roasts.

Artisan Touch adds:
- a roast screen made for a touch screen at the roaster;
- a guide that reads the roast as it happens;
- a record of what changed during the roast and how the coffee tasted;
- An agent (Claude, or any model you plug in) that can read every roast but can't touch the roaster.

No change reaches the roaster until it has passed an end-to-end test against a simulated roaster, including a run where the simulator fails on purpose.

It was built for, and is used with, a Coffee-Tech FZ94 EVO, run from a Windows touch screen over Modbus. Most of it works with any roaster Artisan can talk to; [the parts that are specific to that machine](#using-it-with-another-roaster) are listed below.

![Artisan Touch during a simulated roast: the graph with the stages in their colours on the left; on the right the readings with BT the largest, the guide with the drop window, the list of what to do, the large DROP button, the heating elements, and the fan and drum controls](doc/artisan-touch/roast-screen.png)

*Late in development, during a simulated roast. Along the top: the names of the lines, the roast level (City) with the countdown to City+, and the time. Right: the readings, the guide with the drop window, what to do next, the next roast mark as one large button, the heating elements, and the fan and drum controls.*

> **Not an Artisan release.** There are no builds yet: you run it from source, and it's only tested on Windows. For Artisan itself, use the [official downloads](https://artisan.tools/download/).


What it adds
------------

### At the roaster

- **Touch roast screen:**
  - −/+ buttons and one-tap presets for the controls used while roasting (fan and drum by default);
  - buttons that stay put, and one large button for the next roast mark;
  - BEAN / IN / OUT tiles that are always visible;
  - a charge preset;
  - a roast setup that picks a matched background roast from past roasts;
  - a weigh-out keypad that subtracts the container and checks the weight loss.
- **Guide.** Follows a per-bean roast plan: prompts what to do next and when ("NOW: Right element off"), and after the roast keeps what came of it with the plan. Shows preheat readiness, phase times against the background roast, a first-crack ETA, live development time and ratio, and the cool-down after DROP.
- **Heating elements.** On/off buttons, logged as events and drawn as lanes on the graph.
- **Roast level countdown.** Names the level reached (Half City to Full City) and counts down to the next one, or to a target level with alerts.
- **Tasting and grind log.** Brew method, grind, dose, yield, time, a score and a development verdict, with *Start from last*.

### An agent, read-only

- **MCP server** (`http://127.0.0.1:8765/mcp`) and an in-app **agent panel**. The agent can:
  - follow the live roast;
  - look up and compare past roasts and tastings;
  - add notes and tastings.

  It has no tool that changes fan, drum, heat or roast marks.
- The panel talks to the model you choose with your own API key: Claude through the Anthropic API, or any OpenAI-compatible endpoint (a hosted service or a model running on your own computer). A key is stored in the Windows Credential Manager and only ever sent to the address it was entered for.

### Reliability

- **Modbus.**
  - A lost reply costs only that channel's reading, not the whole read pass.
  - Every write is confirmed: the panel shows *sending…* until the drive answers, and flags the command if it doesn't.
- **Roast archive.** Every roast and the tasting log are committed to a git repository and pushed after each save.

### Testing and updates

- **Simulated roaster** ([`dev/fz94_sim.py`](dev/fz94_sim.py)). A Modbus TCP server that replays a typical logged roast.
- **End-to-end test** ([`dev/e2e-test.ps1`](dev/e2e-test.ps1)).
  - Operates the app through a full roast by touch.
  - Checks the result against the interaction log, the Modbus trace, the saved `.alog` and the screen recording: about 250 checks.
  - `-Faults` makes the simulator drop readings, reject a command and leave writes unanswered.
- **Safe updates** ([`dev/update.ps1`](dev/update.ps1)).
  - Builds a pushed commit outside the working copy and runs both test runs on it.
  - Only then does the roaster's desktop shortcut switch to the new build. `-Rollback` goes back.
- **Capture for review.** Interaction log, Modbus trace and screen recording, all started with the roaster build.


Getting started
---------------

Windows only. Every script and setting is described in [dev/README.md](dev/README.md).

```powershell
.\dev\setup-dev.ps1        # Git, uv, FFmpeg, Python 3.14 and the dependencies
.\dev\run-dev.ps1          # Artisan Touch from source, with its own settings
.\dev\e2e-test.ps1         # a full roast against the simulator (-Faults for the fault run)
.\dev\update.ps1 -Pull     # release the newest pushed commit to the roaster if the tests pass
```

`run-dev.ps1 -CopySettings` starts from a copy of your installed Artisan's settings (machine setup, devices, buttons), so your roaster is configured the way it already was.

The end-to-end test takes over the screen for about five minutes per run. Run it on AC power; it refuses to start while the screen is locked.


Using it with another roaster
-----------------------------

**Works with any roaster Artisan supports.** The touch screen, the guide, the tasting log, the agent, the roast archive, the Modbus robustness and the capture tools all build on Artisan's own device setup.

**Tuned to the FZ94 EVO.** These parts need adapting for another machine:
- **Simulator and end-to-end test:** the simulator speaks the FZ94's Modbus map (slave IDs and registers), and the test expects it.
- **Heating elements:** three on/off elements (left, center, right).
- **Charge preset and touch presets:** fan 120 and drum 50, in the drives' units.
- **Roast level limits:** set from this roaster's logged first and second cracks. They're editable in Config → Phases.
- **`fix-settings.ps1`:** fixes settings of the FZ94's original Artisan setup.

If you try it on another machine, [open an issue](https://github.com/AllenBW/artisan-touch/issues) with what worked and what didn't.


Upstream
--------

Artisan Touch is a modified version of Artisan. Artisan is developed by Rafael Cobo, Marko Luther and Dave Baxter, with many contributors.
- [artisan.tools](https://artisan.tools)
- [documentation](https://docs.artisan.tools/)
- [source](https://github.com/artisan-roaster-scope/artisan)
- [release history](wiki/ReleaseHistory.md)

Artisan Touch is based on Artisan 5.0.1 (upstream as of 30 November 2026, commit `773747b6d`), merged in from upstream as it moves on. Problems with Artisan Touch go to [this repository's issues](https://github.com/AllenBW/artisan-touch/issues); questions about Artisan itself belong [upstream](https://github.com/artisan-roaster-scope/artisan/discussions).


License
-------

Distributed under the same [GNU Affero General Public License v3](LICENSE) as Artisan. The changes are by [AllenBW](https://github.com/AllenBW), starting 23 October 2026. `git log --first-parent 9f214d02d..` lists every one (upstream merges show as one entry each).

The roast screen's typeface is [Barlow](https://github.com/jpt/barlow) by The Barlow Project Authors, under the [SIL Open Font License 1.1](src/includes/BarlowTouch-OFL.txt).
