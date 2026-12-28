# Development tools

Windows setup and workflow-analysis tools for this fork.

| Script | What it does |
|---|---|
| `setup-dev.ps1` | Installs Git, uv and FFmpeg with winget, then Python 3.14 (the version the official CI uses) and all dependencies into `%LOCALAPPDATA%\artisan-dev\.venv`. The environment is kept outside OneDrive so packages aren't synced. Safe to re-run. |
| `run-dev.ps1` | Runs Artisan from source with its own settings (`Artisan-Dev`) and the interaction log on; `-Record` also records the screen for as long as Artisan is open. Use `-CopySettings` on the first run to start from a copy of the installed Artisan's settings (a registry backup is made first). Close the installed Artisan before starting it. |
| `record-session.ps1` | Records the screen (and the mic, for narration) to `~/artisan-sessions` with a clock burned into the corner. Press `q` to stop. Use `-NoAudio` for screen only. Started automatically by the **Artisan FZ94** shortcut (`run-dev.ps1 -Record`). |
| `backup-original.ps1` | Preserves the installed Artisan in full (program folder, its registry settings, app data, roast folder) to `~/artisan-backups/original-<stamp>` with a SHA-256 manifest, and verifies every file. |
| `restore-original.ps1` | Restores that backup. Defaults to a dry run; use `-Apply` to restore, and `-Program` (elevated) to also restore the program folder. Never deletes roast files. |
| `fz94_sim.py` | A simulated FZ94: a Modbus TCP server with the roaster's real slave IDs and registers, playing the median logged roast curve. Drives ramp to their setpoints and the heat limit caps ET. |
| `e2e-test.ps1` | End-to-end test of the whole capture pipeline against the simulator, using an isolated `Artisan-E2E` profile (it refuses to start unless Modbus points at the simulator). `e2e_driver.py` operates the app through a full roast (it checks for itself that the settings it loaded are the `E2E` profile and point Modbus at the simulator, and leaves without a tap otherwise) (including the heating elements, and the roast level with a target and its alerts); `e2e_verify.py` cross-checks driver ground truth, the interaction log, the Modbus trace, the saved `.alog` and the video, and writes `e2e-report.md`. The test refuses to start while Windows reports the screen locked (`-AllowLocked` runs it anyway: every check but the two video checks still holds; `update.ps1` never passes it) and keeps the display on during the run; the video must show Artisan (not a blank or lock screen) and change as the roast goes on. |
| `update.ps1` | Safe update of the roaster build. It builds a release from a commit outside OneDrive (`%LOCALAPPDATA%\artisan-fork\r\<commit>`, with its own environment) and runs the E2E tests on it (normal and with faults). Only if every check passes does it become what the **Artisan FZ94** desktop shortcut starts. `-Pull` releases the newest pushed commit, `-Rollback` goes back to the previous release, and `-Status` shows both. |
| `launch.ps1` | What the **Artisan FZ94** shortcuts start: says when a newer build has been pushed and offers to install it (the question goes away by itself after 30 seconds), then runs the roaster build. `-CheckOnly` only looks. |
| `install-shortcuts.ps1` | Writes the launcher and the **Artisan FZ94** shortcuts (desktop, Start Menu, taskbar pin); run by `update.ps1` after every update. `-HideStock` also moves the installed Artisan's shortcuts out of the way, so it isn't started by mistake. |
| `setup-roast-archive.ps1` | Creates the private roast archive: a git repository (default `~\roast-archive`; a re-run keeps the archive already set up) holding every roast and the tasting log, pushed to a private GitHub repository. It also points the dev and roaster builds at it. |
| `fix-settings.ps1` | Fixes the settings the original install had wrong: quantifier maximums to match the sliders (fan 120, drum 50), 2 s sampling, and Modbus read retries 1; in the dev profile it also keeps the sliders visible in every state. It defaults to the `Artisan` and `Artisan-Dev` profiles; pass `-Profiles Artisan-FZ94` for the roaster build. |
| `mcp_probe.py` | Checks the MCP server an agent connects to: lists its tools, shows the live state and calls the read tools; `--note` and `--tasting` also try the write tools. |
| `mypy_baseline.py` | Runs mypy (for Linux, as CI does) and fails only on errors not in `mypy-baseline.txt`: upstream Artisan isn't mypy-clean, so this is how new errors in our code show. `--update` rewrites the baseline after an upstream merge. |
| `fake_claude_api.py` | A stand-in for the Claude API, used by the E2E test of the agent panel's Anthropic connection (no key, no cost). |
| `session_frames.py` | Turns a recording into contact sheets, plus frames at every tap, mark or slider move. Events come from the interaction log and/or the roast's `.alog` file, so it works with the installed 3.1.0 too. |

## Recording a roast for analysis

The **Artisan FZ94** shortcut (settings profile `Artisan-FZ94`) captures everything by itself: the interaction log, the Modbus trace and the screen recording (with the microphone, for narration) start with Artisan and stop when it's closed. Artisan's message line says so at startup, with the build it's running, e.g. "Build 1a2b3c4d of 2026-11-24 20:10, interaction log and MODBUS trace on, screen recording on". If the recording can't start, a warning pops up and Artisan starts without it.

By hand (the dev build, or the installed Artisan):

```powershell
.\dev\record-session.ps1                       # start before the roast, press q after
& "$env:LOCALAPPDATA\artisan-dev\.venv\Scripts\python.exe" dev\session_frames.py `
    "$HOME\artisan-sessions\session-<stamp>.json" --alog "<roast folder>\<roast>.alog"
```

Tip: turn on Windows' touch indicator (Settings > Accessibility > Mouse pointer and touch > Touch indicator) so taps are visible in the recording.

## Interaction log

`ARTISAN_INTERACTION_LOG=1` (set by `run-dev.ps1`) makes the app write `~/artisan-sessions/interactions-<stamp>.jsonl`. It records:
- every tap, click, key press, slider value, dialog open/close and roast mark
- the widget hit and its on-screen size, to judge touch targets
- whether the input came from touch or a mouse

Text typed into input fields is never recorded, only the fact that typing happened. Main panels (button rows, sliders, readouts) are recorded as they appear, disappear or move, along with the window geometry.

## Modbus trace

`ARTISAN_MODBUS_TRACE=1` (set by `run-dev.ps1` and `e2e-test.ps1`) writes every frame sent to and received from the machine to `~/artisan-sessions/modbus-<stamp>.jsonl`. Each record has a timestamp, the raw hex, the response latency, and a decode (slave, function, register, count or value, the register values, CRC validity, exceptions). Serial RTU and TCP are decoded; ASCII is logged raw. With the variable unset, nothing changes.

## Touch control panel

View → **Touch Controls**. It's for the sliders actually used while roasting (by default fan and drum):
- **−/+ buttons and presets:** large −/+ buttons in fixed steps, one-tap presets, and run/stop. The actual drive speed is shown next to the setpoint. Every change goes through the slider, so the Modbus command and the event record are the same as moving the slider by hand.
- **In the panel too:** the element buttons, one large button for the next roast mark (in place of Artisan's row of mark buttons under the graph), and across its top the readings (Artisan's LCD column, laid out sideways and enlarged).
- **Left-handed:** View → **Touch Controls on the Left (left-handed)** puts the panel left of the graph and mirrors its columns, so that fan and drum are at the screen's left edge.
- **Layout defaults:** on first start the panel hides the sliders (the −/+ buttons replace them) and offers View → **Roast Screen Display Preset** (the panel's colours for the window and the graph, line widths, axis ranges, slider step). It also keeps the bottom of the window clear of an auto-hidden taskbar.
- **Settings:** QSettings group `TouchControls` (enabled, step, bottomSafeMargin, presetVersion, layoutVersion, leftHanded).

### The look

One set of colours, one typeface and one way to draw a button, in `artisanlib/touch_theme.py`, for the panel, the top row, what the fork draws on the graph and the fork's dialogs. The screen is read at arm's length and further, for a quarter of an hour at a time: warm near-black surfaces that recede, cream text, and colour only where it says something.

- **Colour:** a line's colour is also its reading's (the number and its caption; an extra reading such as the exhaust temperature too, when its curve is on the graph), and for fan and drum their control's. Amber is *now* (an alert, AUTO armed, the button that finishes a dialog), red is heat and what ends something, and each stage of the roast has one colour, on the graph and on the button that starts it (`STAGE_COLORS`).
- **Dark and light:** worked out from the window's colour, so the panel also fits Artisan's own themes (Config > Themes). The display preset gives the window and the graph their part of it (`GRAPH_PALETTE`), dark if the window was dark; any theme of Config > Themes brings another look back.
- **Type:** Barlow, and Barlow Condensed for numbers and names, which are larger in the same width. The files in `src/includes` have figures of one width built in and another name for it (`Barlow Touch`), so that they are not taken for the original; their licence is beside them (`BarlowTouch-OFL.txt`). The readings and the timer are numbers in that typeface, not seven segments, with the decimals smaller; the number itself is still Artisan's (`MyQLCDNumber.set_numerals`).
- **The graph:** no box and no tick marks, hairlines for the grid, the bean and air curves glowing a little, a dot where BT, ET and the rate of rise are now, dots ahead of them for where they are heading, and a breath of each stage's colour behind it once it is over (`artisanlib/graph_look.py`, `stage_marks.py`). With another theme than the preset's the graph is Artisan's own.

### What the screen tells apart

- **Legend:** the top row names every line on the graph, in the room between the toolbar and the phase times: a sample of the line as it is drawn (thick, thin, dashed, stepped, a bar) in its colour, then its name. Three rows: this roast's curves, the background roast's (dashed, named after the roast: `#160 BT`, `#160 ΔBT`), and the fan, the drum and the elements.
- **Line colours:** the display preset (View → Roast Screen Display Preset, offered once after an update that changes it) gives BT, ET, the rate of rise, the first extra curve, the fan and the drum six colours that can be told apart pairwise, also with a red or green colour vision deficiency (`LINE_COLORS` in `touch_controls.py` says how they were checked; one set for a dark graph, one for a light one). A line has the same colour wherever it shows: its curve, the background roast's curve of the same kind, its LCD, and for fan and drum the steps on the graph and their section of the panel.
- **What can be pressed looks raised** (a light edge above, a dark one below, pressed in while held): presets, −/+, Run/Stop, the mark button, the element buttons, the tiles and the dialogs' buttons. What only shows a value is flat: the guide, the value set, the readings. A tile carries a `›` in its corner, as it both shows a value and opens a dialog.
- **Said once:** the value a drive reads back is shown under the value set only while the two differ (ramping, or not following) or a write failed; Artisan's own legend over the graph is off.

## Environment variables

| Variable | Effect |
|---|---|
| `ARTISAN_SETTINGS_PROFILE` | Separate settings, logs and single-instance group: `FZ94` uses the registry key `Artisan-FZ94`. Set by `run-dev.ps1 -SettingsProfile`. |
| `ARTISAN_INTERACTION_LOG` | `1` writes the interaction log. |
| `ARTISAN_MODBUS_TRACE` | `1` writes the Modbus trace. |
| `ARTISAN_SESSION_DIR` | Where the logs and traces go (default `~/artisan-sessions`). |
| `ARTISAN_MCP` | `1` starts the MCP server for an agent. |
| `ARTISAN_ROAST_ARCHIVE` | The roast archive repository (overrides QSettings `RoastArchive/repo`). |
| `ARTISAN_BUILD_INFO` | The build named in the message line at startup (set by `update.ps1`). |

## Roast assistant (touch panel)

**Where things are.** Every button of the roast is in the panel right of the graph, in two columns. Left: the guide (with the time into the phase large), what comes after its next action, the mark button, the element buttons, the tiles and Charge / Tasting log / Ask agent. Right: AUTO, then fan and drum. Across the top of both columns: the readings (ET, BT, the rate of rise, the extra channels), about one and a half times the size Artisan has them. The legend is in the top row, where Artisan's timer is enlarged. Nothing has a row of its own over the graph, and the panel's columns are filled to the bottom: the buttons are 12.5 mm tall, the presets fill their rows (six in two rows of three, four in one row), and the guide takes the height its column has left.

**What is to do is a list of bullets under the guide, not a sentence.** One move a row, always in the same three places: who makes it (`●` you, a blue `A` where AUTO will), its name, and at the right edge when; small titles over the list say so (WHO, WHAT, WHEN). The list has room for a few rows: a tap on it opens all of them in a window (while something is asked for, the tap dismisses that instead). No window is larger than the screen or partly off it (`window_fit.py`): one that would be is made to fit and moved inside, and long plan texts scroll inside their dialogs, so a dialog's buttons are always in reach.
- **Names:** a move has one name wherever it is shown: `LEFT OFF`, `CENTER OFF`, `RIGHT OFF` (`ALL OFF` for all three, `… ON` likewise), `FAN 120`, `DRUM 40`, `DROP`. An action of the plan that is none of these keeps its own words. "Center element off, fan 120" is two rows.
- **When:** `NOW` (the row is orange), a countdown (`~0:30`, orange in its last half minute), else what it waits for, short: `BT 175`, `FC`, `FC+2:30`, `DRY`, `8:30`.
- The next action is in full colour, what comes after it grey; five rows, then `+ 3 more`. Before the beans go in the list is the whole roast to come. The plan's dialog (tap the guide) lists the actions the same way.

**Choosing the bean (BEAN dialog).** The six beans last roasted (a bean with a plan and no roast yet first) are buttons right under the bean field: one tap, no list to open. Typing in the field narrows them to the beans with those letters in their name; a name that is none of them is a new bean. Nothing completes the line while typing. The field's arrow still opens the whole list.

**The save at the end is said.** Artisan saves the roast by itself some seconds after OFF. The moment it has, there is a sound of its own (two tones, low then high), the guide blinks and leads with a large green `✓ SAVED`, the file's name and where it is; `NOT SAVED YET` in orange if it is not. A recording that ended without a DROP is saved too, and the guide says that. The roast just saved is at once among the roasts to follow in the BEAN dialog: the roast folder is read again with each save and each time the dialog opens (before, only when the app started, so a roast could not be followed by the next one of the same evening without a restart).

**DROP sets the roaster for it.** A tap on the mark button at DROP marks the drop and sets the fan to 120 and the drum to 25 (QSettings `RoastAssist/dropFan`, `dropDrum`); the button says so (`DROP` / `fan 120 · drum 25`). Only the tap does: a DROP that Artisan detects itself is a mark and nothing more.
- **Charge and Drop, side by side** under the BEAN tile, alike: `Charge / fan 120 / drum 50` and `Drop / fan 120 / drum 25`, each in the colour its mark has on the mark button. Drop does what the mark button's DROP does once first crack is marked (the mark, and the two speeds); before that it only sets the speeds, as Charge does, so a tap by mistake early in a roast marks nothing.

**2ND CRACK** has a button of its own over the mark button, always in the same place: it takes a tap from first crack to DROP and marks second crack (once: a second tap does not take it back).

**The graph says what its axes are**, while a roast is recorded too (Artisan names a unit alone, and nothing while recording). Written inside the graph's frame, so the curves keep their room: `TEMPERATURE (°C) · BT, ET` along the left edge, `RATE OF RISE (°C/min) · ΔBT` along the right, `TIME SINCE CHARGE (min)` at the bottom, and at the left of the fan and drum steps a scale of their own (`0`, `60`, `120 Hz · FAN, DRUM`).

**Nothing is lost to a slip of the finger.** From a review of the screen as it is used at the roaster (2026-12-09):

- **Undo**, beside 2ND CRACK, takes back the last mark made (`Undo · DROP`). It has to be held for 0.7 s; a tap only says so. After a DROP that was tapped, the fan and the drum go back to what they were. A CHARGE or DROP taken back is not marked automatically again in that recording: the large button marks it.
- **Stop (fan, drum) has to be held while beans are in the drum** (between CHARGE and DROP), and says so: `Stop (hold)`. Before and after, it is a tap.
- **OFF asks before it ends a roast.** With beans in the drum the first tap turns it into `OFF? again` for 4 seconds; a second tap ends the recording. For the first two readings after START it takes no tap at all: OFF appears where START was, and the second tap of a double tap landed on it.
- **Charge takes a tap only without beans in the drum, Drop only with them.** The other one is greyed.
- **The countdown beside the timer says what it counts to** (`to DROP`, `past DROP`).
- **Artisan's own small notes at the marks** (`DE 1:28`, `153.0`, `TP 1:10`) are off for the roast under way: the flags say it once. The background roast keeps its notes.
- **The message line under the graph is twice as large**: it is where the app answers a tap (`Hold Stop to stop the fan during a roast`).

**CHARGE and DROP are not marked for a door opened.** Artisan marks them by itself at a break in BT, and with an empty hot drum BT also falls 10 to 30 °C when the door is opened or the fan is set to 120 (on 2026-12-09 that was saved as a roast of 52 seconds). Now a break is a candidate: CHARGE is marked once BT has fallen 45 °C below where it broke, DROP once it has fallen 25 °C, within 30 seconds, and not if BT turns back up. The mark is still placed at the break, so the roast's times are what they were; it appears 10 to 18 seconds after the beans went in or out instead of 6. The figures are from 43 saved roasts (`break_confirm.py`): every CHARGE above 130 °C had fallen 49 °C or more after 20 s. A charge into a drum under about 120 °C does not fall that far: tap CHARGE.

**A recording without a roast in it does not count.** One that ends with no DROP and no roasted weight is saved in `not roasts` in the roast folder: it is not offered to follow, not in the medians, and not sent to the roast archive.

**The stages stand out on the graph.** Each of DRY END, first crack, second crack and DROP has a line over the whole height of the graph and a tab at its top with its name, its time and the bean temperature, in the colour of the stage that starts there. While recording, a strip under the element lanes names the stages (DRYING green, MAILLARD yellow, DEVELOPMENT brown), the one under way growing with the roast. Artisan's own small marks on the curve are still there.

**Times that count up have the time left beside them, in brackets.** `(−2:25)` is two minutes twenty-five to go; `(+0:20)`, in orange, is twenty seconds past.
- **The guide's first line:** `Drying 3:20 (−2:25)` to the DRY END aimed at; `Maillard 1:40 (−2:35)` to first crack by the plan's clock (the line under it goes by the rate of rise, so the two together say whether the roast is ahead or behind); `Development 0:45 (−1:45)` to the development aimed at, else to the start of the drop window. The targets are the plan's, else the background roast's, else those of the roasts of this batch size.
- **Beside Artisan's timer:** the time left to the DROP the roast is aimed at: the development aimed at after first crack (as marked, before that as aimed at), else when the background roast was dropped.
- **Preheat** has no time that counts up, so it has the countdown alone: `Preheat (−4:10)`, the time until ET is at the charge temperature at the rate it has risen over the last minute and a half (a line through those readings, so a heater that cycles does not throw it), with `rising 11 °C/min` under it. `not rising` when it is not; `Ready to charge` when it is there.

**What has to be done by hand is heard as well as shown** (QSettings `RoastAssist/sounds` = false for silence). Each kind of sound has a shape of its own:
- **The cooling fan** (a switch on the roaster) is asked for a minute before the DROP the roast is aimed at, in every roast, as `COOLING FAN ON` in the list: it should be running when the beans come out. The app cannot see that fan: a tap on the list says it is on. A plan with a `Cooling fan on` action of its own decides the moment instead.
- **Three rising tones:** something to do now: switch an element, `Drop now`, and with AUTO off the fan and the drum changes too.
- **It is asked for until it is done or dismissed, and harder the longer it waits.** Done is what the app sees: the element switched, the fan or the drum at the value, the DROP marked. For the first 20 seconds the three tones every 15 seconds; then four higher tones every 8 seconds and the guide blinking without a pause; from 45 seconds a fast two-tone alarm every 4 seconds. The row stays orange `NOW` in the list all the while, and the list says `asked until done · tap this list to dismiss`. A tap on the list dismisses what is asked for (the roast's notes then say `[cue] dismissed, not done: …`). A fan or drum you set to another value yourself counts as yours and is not asked for again (`[cue] set otherwise: …`).
- **The DROP** is asked for the same way when the countdown beside the timer reaches zero, whether or not the plan has a `Drop now` of its own, and the mark button keeps a white frame until the beans are out. (The roast level's alert is separate: it says the colour is reached.)
- **Two rising tones:** ready to charge, once per preheat.
- **One short tone:** AUTO is about to make a change. **Two falling tones:** AUTO stopped itself.
- **Shown:** the element button to press, or the mark button for `Drop now`, has a white frame while it is due (a dashed blue one while it is coming). The roast level's own alert (Roast > Roast Level) has its sound as before.

**The background roast's fan, drum and elements are on the graph**, to see when they were changed and not only be cued: its fan and drum steps as dashed lines in the fan's and the drum's colours (dashed is the background roast, whatever the line), and along the bottom of each element's lane a pale strip while that element was on in the background roast, under this roast's bar. The legend names them (`#163 Fan`, `#163 Drum`, `#163 element`). Config > Background > Events turns them off.

**Repeating a roast: cues.** What was done with the fan, the drum and the elements in the background roast is cued in this one (`artisanlib/roast_cues.py`):
- **When a past move is due:** not at its time on the clock, as this roast runs a little faster or slower. After first crack: as long after first crack. From two minutes after CHARGE: at the bean temperature it was made at. Before that: at its time. The charge settings (the first 15 s) and what was done after DROP are not cued; moves within ten seconds of each other are one cue (`Fan 120, drum 50`).
- **The plan comes first:** where the bean's plan has an action for the fan, the drum or the elements, the background's moves of that control are not cued from that action's moment on.
- **Where it shows:**
  - the guide's `Next:` / `NOW:` line (the plan's actions and the cues are one list);
  - `THEN`, the short list under the guide of what comes after;
  - the control itself: the preset or element button to tap is outlined (dashed while it is coming, solid orange when it is due), and the line under the fan's or drum's value says `next: 50 · ~0:12`;
  - a tap on the guide (`plan ›`) opens the whole plan, with everything there is to do in this roast in order.
- **Doing something else:** a cue goes away once the control is at that value (and does not come back if you change the control later), when you dismiss it with a tap on the list, or when you set that control to another value yourself. One still asked for at the DROP is noted with the roast (`[cue] not done: Drum 50 (#162, BT 140)`).
- QSettings `RoastAssist/backgroundCues` = false turns the background's cues off (the plan's actions stay).

**AUTO: the app makes the fan and drum changes.** Off until tapped, and off again with every roast.
- **Arming:** tap AUTO (above fan and drum) once the roast is recording (after START). It turns orange and says `AUTO ARMED · tap to stop`, with the next change it will make, and a dashed border runs around it for as long as it is armed: something that moves says it is running. Hovering over the button says what AUTO does and how it is stopped.
- **What it does:** when an action or cue that sets the fan or the drum is due, it is announced for 5 seconds on the AUTO button (`AUTO: Drum 50 in 3 s`), then sent like a tap on the preset (confirmed write, event in the roast, `[auto] Drum 50 (#162, BT 140)` in the notes).
- **Stopping:** a tap on AUTO disarms it and drops what was announced; a second tap within 2 seconds (a double tap) does not arm it again. A tap on a fan or drum button while a change to that control is announced leaves that control to you. It disarms itself at DROP, at OFF and when a recording starts, and also, saying why on the button (`AUTO STOPPED`) with a beep: when a command to a drive is not confirmed, when the plan or the background roast changes during the roast, and on an error of its own.
- **Guards:** it makes only what becomes due while it is armed (what was already due at arming stays a cue), only values within the control's presets (a background move to fan 0 is noted as `[auto] left to you`), and nothing while a dialog is open or the panel is hidden. While a change is announced the button is white with a beep, so that `about to act` does not look like `armed`; after a change it says `just set: Drum 50` for a while.
- **What it never does:** it does not start or stop the drives, does nothing before CHARGE or after DROP, and does not touch the elements (they are switched by hand; their cues stay cues).


- **Guide** (top of the panel's left column, with a blue edge and a caption that says what its targets are from: `GUIDE · plan`, `GUIDE · plan · times moved from 1200 g`, `GUIDE · vs #160`, `GUIDE · 45 roasts of this size`), updated every half second. It doesn't repeat what the screen shows elsewhere (the rate of rise is on the ΔBT reading, the roast time on the timer):
  - preheat readiness against the charge ET (default 180 °C, with your median for this batch size)
  - phase times against the background roast
  - first-crack ETA from BT and rate of rise
  - what the bean's plan says to do next, with a countdown, and `NOW:` in orange when its moment has come (see Roast plans)
  - live development time and ratio against the drop window (20–25 %)
  - after DROP: the cool-down to ET 100 °C and a reminder to weigh out
- **Elements Left / Center / Right** (in the panel, under the mark button): tap when you switch an element on or off. There's no intensity, only on/off.
  - All three start **on** with every roast, since the roaster is never started otherwise: pressing ON resets them, and so does every START (also a second roast without OFF and ON in between).
  - Before the beans go in, the guide says so in orange if a button shows an element off.
  - The state is logged with the first reading of the recording ("at start: elements L+C+R on"), and every switch is logged as an event (event type "Elements": value 10 × elements on, description names which).
  - Each button shows how long the element has been on or off.
  - The graph shows one lane per element (L, C, R): a faint track across the graph with a red bar while the element is on, so a gap in the bar reads as off. The bars start with the recording, before CHARGE, and the open bar grows with the roast.
  - While recording the lanes run along the top of the graph. Afterwards Artisan writes the phase statistics there, so the lanes sit right below them, lined up with the phases bar. The bars are drawn behind the curves.
  - The Elements events aren't also drawn the way Artisan draws events (a step line of the number of elements on): the lanes say the same.
  - The agent sees each element's on periods and total on time (`heating_elements` in get_live_roast and get_roast).
- **BEAN / IN / OUT tiles:** always show the bean (and the background roast it's compared with), the green weight, and the roasted weight with the loss %. A tile with an orange border needs filling in (no bean or green weight, or not yet weighed after DROP).
- **Charge:** one tap starts fan and drum and sets them to 120 and 50.
- **Where roasts are saved:** Artisan saves a roast by itself into Documents until a folder is set. With the panel, a roast is saved into the roast folder (the profile folder, where the history and the backgrounds are read from) unless Config → Autosave names another.
- **Roast setup** (tap BEAN or IN): name, bean, green weight, the roast level to drop at, and the background roast. The best match (same bean, ±10 % batch size, newest) is listed first; it comes from an index of the roast folder.
- **Roast plans** (`bean-plans.json` in the roast folder): what to aim for with a bean before there's a roast of it to compare with.
  - A bean with a plan and no roast yet is listed first in the roast setup. Choosing it shows the plan, takes its roast level and (with no weight set) its batch size, and offers the plan's reference roast as the background.
  - The guide then uses the plan's charge ET, DRY END and first-crack times, first-crack BT, development time and drop window, shows the plan on a line before CHARGE, and shows the plan's cue for drying.
  - The plan comes before the background roast, also once a roast of the same bean is the background: the plan says what to aim for, the roast what happened last time (the guide still shows BT against the background). Change the plan after a roast, or remove it, to roast against the last roast instead.
  - **Other batch sizes:** a plan is written for one batch size (`weight_g`). For a batch more than 10 % off it, the DRY END and first-crack times are moved by what your roast history says of the two sizes (the ratio of their median times; with fewer than five roasts of either size, by the weight ratio to the power 0.55). The development time is kept, the plan's own drop window is dropped, and the guide's caption and the roast setup say the times were moved.
  - The agent sees the plan as `bean_plan` in get_live_roast.
  - The format, with every field but `bean` optional (times as `m:ss` or seconds, `level` one of Half City, City, City+, Full City):

    ```json
    {"plans": [{
      "bean": "Honduras Pacavita Washed",
      "about": "Washed, 1400-1700 m, 11.6 % moisture.",
      "weight_g": 1200,
      "reference": "160 India Natural 26-10-24_2055 1028",
      "charge_et": 195,
      "dry_time": "5:45", "fcs_time": "8:45", "fcs_bt": 188, "dev_time": "2:15",
      "dtr_min": 20, "dtr_max": 25,
      "level": "City",
      "cues": {"preheat": "...", "drying": "...", "maillard": "...", "development": "..."}
    }]}
    ```
  - The file is read when Artisan starts and each time the roast setup opens. A cue is cut at 70 characters (two lines of the guide).
  - **Actions** make a plan something to act on during the roast: `"actions": [{"at": "BT 175", "do": "Right element off"}, {"at": "first crack", "do": "Center element off, fan 120"}]`. `at` is `BT 175`, `ET 160`, a time after CHARGE (`8:30`), `DRY END` or `first crack`, the last two also `+ 0:30`. The guide names the next one under its first line (`Next: Right element off at BT 175 · in ~0:45`), and for 45 seconds from its moment says `NOW: Right element off` in orange, blinks, and repeats it in Artisan's message line. A BT or ET action counts from two minutes after CHARGE; `do` is cut at 34 characters.
  - **What is kept where:**
    - *What to aim for next time* is the plan: its targets and its cues (when to switch an element off, when to raise the fan).
    - *Why* is the plan's `lessons`: what earlier roasts of the bean showed, newest last (`{"date": ..., "roast": "#162", "text": ...}`). The roast setup shows the last one; the agent sees all.
    - *What came of a roast* is added to the lessons by the app itself, once the roast is weighed (or the roaster goes OFF unweighed): its marks and loss next to what the plan had (`DRY END 5:44 (plan 5:45) · first crack 10:12 at BT 188 (plan 10:15) · ...`, `"source": "app"`).
    - *What to do about it* is a lesson too: the agent's Debrief ends with one (`add_lesson`, `"source": "agent"`), or write it by hand. Neither the app nor the agent changes a plan's targets or actions: that stays with whoever edits the file.
    - *What a roast was aimed at* is kept with that roast: at DROP the plan it was roasted to goes into the roast's notes as a `[plan]` line, so it is still there after the plan was changed.
    - *Every version of a plan* is kept by the roast archive, which commits `bean-plans.json` with the roasts.
    - *A longer review of a roast* is a Markdown file in `reviews/` of the roast folder, named after the roast (`162 Honduras Pacavita Washed 2026-12-03.md`). The agent reads them (`list_reviews`, `get_review`), and the roast archive commits them.
- **Weigh out** (tap OUT): type the scale reading on the keypad; the stored cooling-container weight (default 1,246 g) is subtracted, and the loss % is checked.
- Settings: QSettings group `RoastAssist` (chargeET, chargeFan, chargeDrum, dtrMin, dtrMax, safeET, tare, historyFolder, beanPlans).

## Roast level and countdown

Names the roast level reached so far (Half City, City, City+, Full City) and counts down to the next one. On by default; Config → Phases → **Roast Level**.

- **Where:** a line in the guide ("City · City+ at 204 °C in ~0:22"), and a coloured badge right of the phase LCDs with the countdown above it ("»City+ 0:22"). The badge is left out when the top row has no room for it. The countdown turns orange in the last 30 s, and isn't shown while more than 5 minutes off.
- **Target level** (roast setup, "Drop at"; also Config → Phases): the countdown then runs to that level, not just to the next one.
  - Up to it the guide reads "City → City+ at 204 °C in ~0:22", within it "City+: DROP · Full City at 209 °C in ~0:25", beyond it "Full City: past the target City+".
  - **Alerts:** 30 s ahead of the target (two tones) and when it's reached (three higher tones). Each time the guide and the badge blink orange for a few seconds and Artisan's message line says what to do. Each alert is given once per roast.
  - The sound needs the PC's speakers on; untick *Sound* in Config → Phases to silence it. The target stays set for the next roast until changed.
- **Level:** taken from the highest BT since its lowest point after CHARGE, so it never goes back.
- **Limits (BT, °C):** Half City 195, City 200, City+ 204, Full City 209–212. They're this roaster's own: the chart temperatures (Sweet Maria's pictorial guide) placed between where the logged roasts marked first crack (median 188.5 °C, 126 roasts) and second crack (212 °C, 29 roasts). Above 212 the badge says "Past Full City": second crack is about to start.
- **How sure:** the levels are 4–5 °C apart and the first-crack marks alone spread over 12 °C (middle half), so read the level as right to about one level. By weight loss the order holds: roasts dropped below Half City lost a median 13.3 %, City+ 15.5 %, past Full City 17.3 %.
- **Countdown:** a straight line through the last 30 s of BT (up to 90 s while BT rose by less than 3 °C), extended to the next limit. Replayed over the 154 logged roasts: 30 s ahead it was off by 5 s in the median and by more than 15 s one time in ten; 60 s ahead by 11 s and 32 s. A fan or drum change moves it.
- **How fast:** BT rose at a median 11 °C/min when it crossed these limits, so a level lasts about 25 s.
- **Other settings:** an **Offset** added to BT, and a share of ET or of one extra channel (e.g. the exhaust) blended in. Both are air temperatures and read above the beans, so they're best left at 0 %. *Restore Defaults* brings back the limits above.

## Agent access (MCP server)

`run-dev.ps1` starts an MCP server on `http://127.0.0.1:8765/mcp` (`ARTISAN_MCP=1`, or View → Agent access (MCP server); switching it off there takes effect at the next start and then holds, whatever the launcher sets; port: QSettings `Assistant/mcpPort`). It's **read-only towards the roaster**: Claude can follow the live roast, look up past roasts, compare against matched ones, and add notes to the roast, but it can't change fan, drum, heat or marks.

- **Claude Code** (including this app's Code tab, opened on this repo): `.mcp.json` registers `artisan-roaster`; approve it when asked. Then ask, for example, "how is the roast going?" while roasting.
- **Claude desktop chat:** add to `claude_desktop_config.json`:
  `"artisan-roaster": {"command": "npx", "args": ["mcp-remote", "http://127.0.0.1:8765/mcp"]}`
- **Check it's up:** `& "$env:LOCALAPPDATA\artisan-dev\.venv\Scripts\python.exe" dev\mcp_probe.py` lists the tools and shows the live state.

## Tasting and grind log

**Tasting log** on the touch panel records how a roast tasted and how it was brewed:
- what to record:
  - the roast
  - brew method
  - grinder and grind setting (with ±0.5 / ±1 steps)
  - dose, yield, time and water temperature
  - a 1–5 score
  - the development verdict (under / right / over)
  - taste descriptors and notes
- **Start from last:** fills in the last brew of the same bean and method, so you only change what you changed.
- **Header:** shows the roast's first crack, drop, development and loss next to earlier tastings. This lets the cup be checked against the roast decisions.

- **Numbers are numbers:** dose, yield, time and water temperature are numbers or left empty. Anything else (`.`, `18g`) is not saved: the dialog says which field and stays open. A grind setting may be any text (`2.3.1`, `A5`).
- **A saved tasting can be put right or taken out:** the tastings of the chosen roast are shown one at a time under the roast (*Older* steps through them). *Correct* fills the form with the one shown, and *Save correction* puts what the form then holds in its place. *Remove* has to be held; a tap only says so.
- **Nothing in the file is rewritten:** a correction is a new line that names the tasting it replaces (`"replaces": "<id>"`, with `corrected` beside the original `recorded`), a removal a line `{"removes": "<id>"}`. The earlier lines stay, so the roast archive has every version. A build older than this one reads such a file too, but lists a corrected tasting twice and a removed one still.
- **A damaged file is read as far as it can be, and never made worse:** a last line without a line end (an editor may save it so) gets one before anything is added; a half-written line, bytes that are not UTF-8 and a file saved in another encoding are skipped where they cannot be read, and stay as they are. After a correction or a removal the file is read back: if it is not what it was but for that one tasting, the dialog says to check the file and does not say *Removed*. A correction that is in the file as read back counts as made, also if another computer's line came in beside it. Two lines with one id (a line copied by hand) are shown, and neither can be corrected or removed.
- **A log that cannot be read just now is not an empty one:** while another program holds the file, the synced drive is away, or a file that was there is missing for a moment (a sync may delete the old one before it puts the new one there), the tastings last read stay listed. *Remove* and *Save* say so and write nothing; *Correct* does too when the file has changed since it was last read. What is typed stays. The file is tried again after a second, not once for every roast listed; if it is still missing then, it is gone, and the next tasting starts a new one. The first tasting ever is saved at once. If a correction or a removal was written and only the check after it could not be made, that is said with it.
- **While a tasting is corrected** it stays the one shown: *Older* is back once the correction is saved or given up. If it was taken out or corrected elsewhere meanwhile, the dialog says so and that *Save* now logs a new tasting; for a second after that *Save*, *Correct* and *Remove* do nothing, so a quick second tap makes no copy.

Entries are appended to `tasting-log.jsonl` in the roast folder, so they travel with the roasts. The agent reads them (`list_tastings`) and can log a tasting you tell it (`add_tasting`).

## Agent panel (in the app)

**Ask agent** on the touch panel (or View → Agent panel) opens a chat window that stays above the chart. The agent is whichever model you plug in under **Agent settings**.
- **Quick prompts:** *How's it going?*, *What next?*, *Debrief* and *Dial in*, plus a text field.
- **Tools:** it uses the same tools as the MCP server. It can read the roast, history, tastings, bean plans and reviews, and add notes, tastings and lessons, but it can't change the roaster or a plan's targets and actions.
- **Replies are text only:** a link in a reply does nothing when tapped and no image is loaded, because a reply is written from roast files and notes that anyone could have written. The assistant is told to treat what the tools return as data, not instructions.
- **Limits on what it writes:** a note is at most 500 characters and a roast holds about 20,000 characters of notes; a tasting's descriptors are the dialog's own words; a lesson is at most 400 characters and a plan keeps its newest 30.
- **Agent settings:** the kind of connection, its address, its model and its API key.
  - **Anthropic:** Claude, with a key from console.anthropic.com. It always talks to `https://api.anthropic.com` (`ANTHROPIC_BASE_URL` is ignored, except by the end-to-end test, which has no real key); `ANTHROPIC_API_KEY` overrides the stored key. The model is Claude Opus 5.5 unless you name another.
  - **OpenAI-compatible:** any service or local server that speaks the OpenAI chat completions API with tool calling. Give its base address (as a rule ending in `/v1`) and a model it serves, for example `http://localhost:11434/v1` for a model running on this computer, which may need no key.
  - **Where a key goes:** it's stored in the Windows Credential Manager under the address it was entered for, not in Artisan's settings, and is only ever sent to that address. The address must be `https://` (`http://` only for this computer), and a redirect to another address is refused rather than followed.
  - Changing the agent starts a new conversation.
- **With Claude:** adaptive thinking.
  - Effort: `medium` for questions during a roast, `high` for *Debrief* and *Dial in*. Change the default with QSettings `Assistant/effort`.
  - Server-side refusal fallbacks are on (`fallbacks: "default"`).
- **Cost:** each question costs API usage on your account.

## Roast archive

Run `setup-roast-archive.ps1` once. After that, every save and tasting copies new or changed roasts and the tasting log into the archive, commits them, and pushes:
- The push runs in the background. If it fails (for example, when offline), the commit is kept and pushed after the next save.
- The roast folder (Google Drive) stays where roasts are saved and shared.
- The archive keeps every version and never deletes.
- View → *Sync roast archive now* syncs on demand.
- Configured with QSettings `RoastArchive/repo`, or `ARTISAN_ROAST_ARCHIVE`.

## Warm-up is not roast time

A roast's times are counted from CHARGE: the marks, the development, the plan's targets. The time between START and CHARGE is the drum warming up.
- **On screen:** until CHARGE the timer (which counts since START and starts again at CHARGE) has `WARM-UP · not roast time` beside it.
- **In the file:** of the readings before CHARGE the last 2 minutes are written (`warmup.py`, as the profile is saved); a line in the roast's notes says how long the warm-up was and what ET and BT were at CHARGE (`[warm-up] 58:10 before CHARGE, not roast time (the last 2:00 are kept) · at CHARGE: ET 195, BT 246`). What happened before that (the elements switched on at the start) is kept at the first reading.
- A recording with no CHARGE, or with less warm-up than that, is written as it is.

## Updating the roaster build

```powershell
.\dev\update.ps1 -Pull      # newest pushed commit: build, test (about 10 min, takes over the screen), switch
.\dev\update.ps1 -Rollback  # back to the previous release
```

- **From the desktop:** the **Update Artisan FZ94** shortcut runs `update.ps1 -Pull`, waits for Enter before the tests take over the screen, and leaves the window open to show how it went. `-Yes` skips the wait.
- **Other switches:** `-Quick` runs only the normal test (no fault run), `-Ref <commit>` releases a given commit, `-Status` shows the current and previous release.
- **The scripts update with the checkout:** `update.ps1` runs from this checkout, so `git pull` here first when the update script itself changed (the release it builds always uses its own `run-dev.ps1`).
- **Locked dependencies:** the release is installed from `dev\requirements-lock.txt`, which names every package (the indirect ones too) at an exact version with its hashes; a package that doesn't match isn't installed. After changing `src\requirements.txt`, regenerate it and commit both: `uv pip compile src\requirements.txt --generate-hashes --python-version 3.14 --python-platform windows --no-header -o dev\requirements-lock.txt`. The update stops if the two don't agree.
- **Only pushed commits are released:** the default is the pushed tip of this branch (`origin/<branch>`), so work that is not committed and pushed never reaches the roaster, unless `-Ref` names it.
- **Which build:** the **Artisan FZ94** shortcuts (desktop, Start Menu, taskbar pin) always start the last release that passed the tests, and Artisan's message line names it at startup.
- **Told when there's a newer one:** the shortcuts start `launch.ps1`, which looks whether a newer build has been pushed and asks. Yes runs the update (built, tested, about 10 minutes) and then starts Artisan. No, or no answer for 30 seconds, starts the build you have, and the message line says a newer one is waiting. Offline, nothing is asked. `.\dev\launch.ps1 -CheckOnly` only looks.
- **Shortcuts:** every update rewrites the launcher and the shortcuts with the release's own `install-shortcuts.ps1`. Windows lets no program pin to the taskbar, so pin once by hand: Start, type "Artisan", right-click **Artisan FZ94**, *Pin to taskbar*. The pin then follows every update.
- **On a PC with the original Artisan installed:** `.\dev\install-shortcuts.ps1 -HideStock` moves its desktop shortcut and Start Menu folder to `~\artisan-backups\stock-shortcuts` and turns its taskbar pin into **Artisan FZ94**, so the roaster build is the only Artisan there is to start by mistake. The installed Artisan itself stays (`C:\Program Files\Artisan\artisan.exe`).
- **Settings:** the roaster build uses the settings profile `Artisan-FZ94`, created from `Artisan-Dev` on the first update. The tests run with a copy of it, pointed at the simulator.
- **Failed tests:** the roaster build stays as it was. The tested release stays on disk until a later update cleans it up.
- **Development:** carries on in this checkout with `run-dev.ps1`, unaffected.

## Communication robustness (this fork)

- **One lost reply only affects its own channel.** A request that gets no valid reply (after retries) no longer cancels the rest of the read pass. Only that device's readings are lost, and the error message names it, e.g. "(device 25 register 1000)".
- **Writes are confirmed.** Every single-register write is checked: a timeout, an exception reply or a wrong echo puts "Modbus write not confirmed: device … register … value …" in the message line and error log. The touch panel shows "sending…" until the drive confirms, and turns red if it doesn't ("not confirmed" on a failed write, "no confirmation" after 3 s without an answer); re-tapping resends.
- **Serial trace.** On serial (RTU) lines, each reply is logged once, complete, with the number of pieces it arrived in; bytes from the wrong device are marked `noise`.
- **Settings.** `fix-settings.ps1` also sets read retries to 1.
- **Fault test.** `e2e-test.ps1 -Faults` makes the simulator drop BT replies in bursts of three (beating one retry) and reject the drum-25 command. It also leaves every 4th fan command unanswered once. It verifies that:
  - only BT loses readings
  - the panel flags the rejected command
  - the unanswered fan commands get through on the automatic repeat (pymodbus resends any unanswered request once; the serial read-retries setting applies to writes too)

  Every run also checks that every Modbus write is confirmed (except the rejected one) and that fan and drum events are labelled in Hz as the drive shows them (the drives take 0.1 Hz steps, so slider 120 sends 1200 = 120 Hz).

## Notes learned from testing

- Modbus input 1 (slave 25) is **BT**, and input 2 (slave 21) is **ET**. Slave 21 also holds the Drum Heat Limit setpoint (register 50).
- Auto-CHARGE back-dates CHARGE to the actual charge (within about 1 s), but detects it about 4 s later.
- Auto-DROP only works 7 minutes or more into a roast, so a time-compressed test (`-Speed` > 1) always ends with a manual DROP.
- `.alog` event times sit on the sampling grid and its start time is truncated to whole seconds, so they are 0–3 s earlier than the actual tap. The interaction log is accurate to about 0.25 s.
- Each slider release or button tap costs Artisan about 160–200 ms on the UI thread.
- With the original quantifier settings (max 100, against slider maxes of 120 and 50), quantifier events logged fan ×1.2 and drum ×0.5 and **moved the sliders to those wrong values**. `fix-settings.ps1` sets the maximums to the slider maximums, and every E2E run checks that the readbacks settle at the slider value.
