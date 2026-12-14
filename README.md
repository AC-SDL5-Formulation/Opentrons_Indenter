# Automated Indenter

Lab dashboard for the Sainsmart 3018 mill and a Vernier Go Direct force sensor. It runs on the **Raspberry Pi** next to the indenter. Sample mixing is still done by generating an Opentrons protocol and uploading it in the Opentrons App — this site does not start the OT-2.

---

## How to run commands (please read once)

The black window is the **terminal**. You type a line, then press **Enter**.

- **One at a time** means: copy **only one** line, press Enter, wait until you see the prompt again (`$` or `ianng@…`). Then do the next line.
- **OK to paste as a group** means: you may copy the whole grey box, paste once, and press Enter. The lines run in order.
- **No text appearing is often success.** Many Linux commands stay silent when they work. An error is a red or long message, not a blank line.
- If you ever see `[bluetooth]#`, the Bluetooth tool is waiting. Type `quit` and press Enter. Do not paste more commands into that prompt.

You will need the word `sudo` for some lines. It may ask for the Pi password. Typing the password shows **no dots**. That is normal. Type it and press Enter.

---

## Start the website

On the Pi, open a terminal and go to this project folder. These two lines are **OK to paste as a group**:

```bash
pip install -r requirements.txt
python run_indenter.py
```

Open **http://localhost:8767** on the Pi, or `http://<pi-hostname>:8767` from another computer on the lab Wi‑Fi.

If that port is busy, run **this single line** instead of `python run_indenter.py`:

```bash
INDENTER_UI_PORT=8770 python run_indenter.py
```

The first visit asks **Low Object** or **High Object**. Choose **Low Object** on the Pi (no heavy glass effects). You can change it later with the switch in the header.

---

## Connect hardware (Connect tab)

Do this in order. Start stays grey until **CNC** and **Force** are green, or you turn on **Virtual mode** to practise without hardware.

### 1. CNC mill

1. Power the 3018 and plug in USB.
2. **Once only** — allow your account to use USB serial. Run **this single line** (no output is OK):

   ```bash
   sudo usermod -aG dialout $USER
   ```

   Then **log out of the Pi and log back in** (or reboot). Skip this step next time.
3. On the website click **Find ports**. On the Pi you usually want `/dev/ttyUSB0` or `/dev/ttyACM0`.
4. Click **Connect**. Green CNC pill = GRBL answered Idle.

### 2. Force sensor (Bluetooth)

This is **not** like pairing headphones on a phone. Do **not** pair the sensor in the Pi Bluetooth menu. Do **not** type `bluetoothctl pair`. If you already paired it that way, unpair/remove it there, then use only the website Scan / Connect buttons.

#### First time on this Pi (do these one at a time)

Run **one line, press Enter, wait**, then the next. Do **not** paste this whole list at once — `bluetoothctl` can steal the following lines and look frozen.

**Line 1** — start the Bluetooth service. No output is OK.

```bash
sudo systemctl start bluetooth
```

**Line 2** — turn the radio on. You may see `Changing power on succeeded`, or nothing. If you get a `[bluetooth]#` prompt, type `quit` and press Enter.

```bash
bluetoothctl --timeout 8 power on
```

**Line 3** — allow your account to use Bluetooth. No output is OK.

```bash
sudo usermod -aG bluetooth $USER
```

Then **log out and log back in** (or reboot). The group change does nothing until you do that.

#### Check that Bluetooth is really on (OK to paste as a group)

These lines **should print something**. Paste the box once:

```bash
systemctl is-active bluetooth
bluetoothctl --timeout 5 show
bluetoothctl --timeout 5 list
hciconfig -a
groups
```

What “good” looks like:

- `is-active` prints `active`
- `list` or `hciconfig` mentions `hci0` (the Pi’s Bluetooth radio)
- `groups` includes the word `bluetooth` (only after you logged out and back in)

If `list` / `hciconfig` show nothing: `sudo raspi-config` → Interface Options → Bluetooth → Enable, then reboot.

If that check already looks good (`active`, `Powered: yes`, `hci0`, `bluetooth` in `groups`) but the website still says **no devices found**, the Pi radio is fine. Next, check whether the **sensor** is advertising. That is Tests A and B below — they do **not** use the website, so you can tell if the problem is the sensor or the dashboard.

#### Is the sensor discoverable? (do this if website Scan finds nothing)

You already proved the Pi Bluetooth radio works. These two tests ask: “Can anything see the Go Direct?”

**Before you start**

1. On the website, if it is running, go back to the terminal and press **Ctrl+C** to stop it (so two programs are not fighting over Bluetooth).
2. Turn the Go Direct sensor **on**. The LED should blink. Stand it next to the Pi.
3. Close **Graphical Analysis** and disconnect the sensor from any laptop or phone.
4. Make sure the terminal shows `(.venv)` at the start of the line. If it does not, run **this single line** from the project folder:

```bash
source .venv/bin/activate
```

Do **not** type `pair` or `connect` in any of these tests.

---

**Test A — Pi scan only (not our code). One line.**

```bash
bluetoothctl --timeout 20 scan le
```

Wait the full ~20 seconds. Watch the text scroll.

- **Pass:** you see a line with `GDX-FOR` or `GDX-` and a long address.
- **Also useful:** new `Device …` lines that appear only when the sensor is on.
- If you get `[bluetooth]#`, type `quit` and press Enter.

Optional follow-up (**one line**) — lists devices the Pi already noticed:

```bash
bluetoothctl devices
```

If Test A has **no** `GDX-FOR`, the website cannot find it either. Power-cycle the sensor (off 5 seconds, on), come closer, and try Test A again.

---

**Test B — same Python library the website uses. One line.**

Stay in `(.venv)`. Copy this **entire single line**:

```bash
python -c "from godirect import GoDirect; g=GoDirect(use_ble=True, use_usb=False); d=g.list_devices(); print('count', len(d)); print(d); q=getattr(g,'quit',None); q() if q else None"
```

- **Pass:** it prints `count 1` (or more) and a device name like `GDX-FOR …`.
- **Fail:** `count 0`, or a red error. Write down that text.

---

**What the two tests mean**

| Test A (`bluetoothctl`) | Test B (`python`) | What to do |
|---|---|---|
| Sees `GDX-FOR` | Prints that device | Radio + library are OK. Start the website again and click Scan. |
| Sees `GDX-FOR` | `count 0` or an error | Not “Bluetooth off”. It is the Python/venv side. Keep the error text. |
| Sees nothing | `count 0` | Sensor is not advertising. Not the dashboard. Check battery, LED blink, other computers, and do not pair it in the Pi Bluetooth menu. |

If Test A passed and Test B failed, also try:

```bash
rfkill unblock bluetooth
```

(no output is OK), then run Test B again.

#### Every session (website only — no extra terminal)

1. Turn the Go Direct sensor on. Close **Graphical Analysis** if it is open (only one program can hold the sensor).
2. On the Connect tab click **Scan Bluetooth**.
3. Click the line that looks like `GDX-FOR …`.
4. Click **Connect**, then **Zero**.

Green Force pill + a Newton number (even `0.000`) means it worked. The site remembers the last sensor name.

### 3. Calibrate (Calibrate tab)

The 3018 has **no limit switches**, so it does not know where it is when it powers on. The dashboard remembers the last confirmed position in `web_ui/data/machine_state.json` (written after every move) and tells GRBL where it is (`G92`) each time you connect. **Disconnect** parks the head at home first.

**Start** stays locked (🔒 banner) until calibration is done. You only need to do this the first time, after a crash or power cut, or if someone moved the gantry by hand.

1. **Origin.** Jog until the probe is at your origin (Z fully up, the corner the mill starts from). Click **Set origin here**. That spot becomes X0 Y0 Z0. If the remembered position is wrong and a jog is refused, turn on *Ignore soft limits* while you find the origin.
2. **A1.** Set a check height (e.g. `-10`), click **Go to A1**, then jog X/Y until the probe is centred over the well. Click **Save A1 here**, or **A1 is centred, confirm** if the saved spot was already right. Only A1's X/Y are saved. Well spacing (13.08 mm) and Z still come from `location_status.yaml`.
3. **Spot-check (optional).** Click any well on the small plate to send the probe there.

Keyboard shortcuts on this tab: arrow keys = X/Y, Page Up/Down = Z. The step size is set by the chips (0.05 to 10 mm).

**Reset to YAML** forgets the saved A1 and uses `x_origin`/`y_origin` from `location_status.yaml` again.

### Virtual mode

Turn on **Virtual CNC + force** to click through an experiment without moving hardware (the calibration lock is bypassed). Turn it off before a real indent.

---

## Run an experiment (Experiment tab)

1. **Pick wells** on the 48-well plate: click, drag across wells, or click a row letter / column number to select a whole line. The small number on each well is the run order, which is the same order as `main`'s script (index 0, 1, 2… along X first).
   - Plate labels: letters A–F step along X, numbers 1–8 step along Y, with A1 at the calibrated origin. The CSV stores both `well_id` (e.g. `B2`) and `well_index` (e.g. `7`).
2. Name the experiment (used in the CSV file name).
3. The main fields are expected height (18 mm), force stop (5 N) and contact area (25.52 mm²). **Advanced** shows every other number from `main`'s `move_to_locations.py`: coarse/fine approach, indent step, crack detection, blank, height formula. Anything you change is highlighted with the `main` value next to it. **Reset all to main defaults** puts everything back.
4. Press **Start**. The live plot shows force vs distance, one line per well.
5. **Terminate** stops measuring, lifts Z, and goes home. Everything measured so far, including the well that was interrupted, is already in the CSV. **Download partial CSV** works during and after the run.

Calculations are unchanged from `main`:

- height = (z_value − 0.05·r) + 22, where r is the fine-approach step that found contact
- strain % = distance / height × 100
- stress = F / 25.52 mm² × 1000. This is the same number `main` wrote as `stress_mPa`, but the unit is really **kPa**, so the column is now `stress_kPa`.

### Force sign and step pacing

- **Pressing into a sample must read positive**, as in `main`. Quick check before a run: watch the Force pill and push the probe up with a finger. It should go positive. If it goes negative, turn on **Invert force sign** under Advanced.
- If the force goes clearly negative (below −0.2 N) during an approach or indent, the run stops, lifts and homes. A flipped sign would otherwise mean contact is never detected and the probe keeps descending.
- **Pause after each step: 1.0 s.** `main` reopened the serial port and slept 1 s before every move, so each step had a built-in pause. Hydrogels are viscoelastic, so a faster step rate gives different forces. Keep 1.0 s to compare with older data.

### Results tab

Lists every CSV in `results/` with a download link. Each CSV has a matching `.settings.json` with the exact settings and wells used. Rows are written to disk as they are measured, so a crash still leaves the data up to that point.

---

## Opentrons prep (Prep tab)

This site **does not** run the OT-2.

1. Toggle the recipe steps (dispense reagents, mix, transfer, UV-stand pickup).
2. Edit volumes if needed.
3. **Generate protocol**, then **Download protocol.py**.
4. Open the Opentrons App → import the file → calibrate → Run.

Custom labware names (`allen_8_wellplate_20000ul`, `testwell`) must already exist on that robot. The UV lamp serial line is not included.

---

## If something fails

| Symptom | What to try |
|---|---|
| Website “address already in use” | Use `INDENTER_UI_PORT=8770 python run_indenter.py` |
| CNC not in the port list | Cable, power, `dialout` group, Find ports again |
| Scan finds nothing | First confirm the radio check (`hci0`, `Powered: yes`). Then run **Test A** and **Test B** in “Is the sensor discoverable?”. That tells you sensor vs website. |
| Terminal looks frozen after Bluetooth commands | You may be inside `[bluetooth]#`. Type `quit` and Enter. Next time run those lines **one at a time**. |
| Force connected but no number | Wait a second, click Zero |
| Pi UI feels frozen | Stay on **Low Object** |
| Runs locked after a crash / CNC alarm | Calibrate tab → **Clear alarm** (if the CNC pill is red) → jog Z up to your origin with *Ignore soft limits* on → Set origin here → Go to A1 → confirm or save |
| Probe lands off-centre | Calibrate tab → Go to A1 → jog → Save A1 here |

Legacy scripts (`move_to_locations.py`, `elastic_relaxation.py`, `opentrons_newsetup.py`) still work if you need the old terminal flow. Day-to-day use is the dashboard.
