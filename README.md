# Tree Lights

Control Christmas tree lights from your phone. A Raspberry Pi Zero learns the lights' infrared remote, replays it through two IR LEDs, and serves a web app with presets, schedules, timers, vacation mode, seven themes and optional Google Home voice control.

![The demo: the app on the left, a pretend tree in a side panel on the right](docs/demo.png)

## Try the demo

**[Open the live demo](https://treelights-mjrinker.vercel.app)**. No Raspberry Pi or lights needed.

Or run it yourself, which only needs Python 3:

```
git clone https://github.com/mjrinker/treelights.git
cd treelights
python3 demo/serve.py
```

Then open http://localhost:8800. Either way, it is the real app talking to a pretend tree. Tap **Tree** on the right edge to slide the tree out (it starts open on a wide screen), then press buttons and watch it change.

The pretend backend runs in your browser: nothing is sent anywhere, and your changes stay in that browser until you press **Reset the demo**. Vacation mode's random evening and the Pi power schedules can be set up but don't do anything in the demo.

## Build guide

Everything needed to build one: wiring, Pi setup, recording the remote, installing the app, using it, and troubleshooting.

- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Part 0: Parts and tools](#part-0-parts-and-tools)
- [Part 1: Hardware](#part-1-hardware)
- [Part 2: Raspberry Pi setup](#part-2-raspberry-pi-setup)
- [Part 3: Install the app](#part-3-install-the-app)
- [Part 4: Using the app](#part-4-using-the-app)
- [Part 5: Tuning](#part-5-tuning)
- [Part 6: Troubleshooting](#part-6-troubleshooting)
- [Part 7: File reference](#part-7-file-reference)
- [Part 8: Google Home (optional)](#part-8-google-home-optional)

### How it works

- An IR receiver on the Pi records each remote button as a raw pulse file.
- To press a button, the Pi replays that file through two IR LEDs aimed at the tree's receiver.
- A Flask web app on the Pi (port 8000) serves the phone UI. A scheduler inside the same app runs timed button sequences.
- The lights give no feedback, so the app cannot know the current mode or brightness. Start every schedule with On.

### Quick start

1. Gather the parts (Part 0).
2. Solder the circuit on perfboard (Part 1).
3. Flash Raspberry Pi OS Lite with Wi-Fi and SSH set up (Part 2).
4. Install packages, set the time zone, enable the two IR drivers, reboot.
5. Verify the IR devices and test the receiver.
6. Copy this repository to the Pi (Part 3).
7. Run ./record\_codes.sh and tap each remote button.
8. Test a send with ir-ctl.
9. Run python3 app.py and open it from your phone.
10. Run ./install\_service.sh so it starts on boot.
11. Reserve the Pi's IP in your router and Add to Home Screen.
12. Create schedules (Part 4).

### Part 0: Parts and tools

| Item | Qty | Notes |
| --- | --- | --- |
| Raspberry Pi Zero WH | 1 | Header already soldered. 2.4 GHz Wi-Fi only |
| 5V micro-USB power supply, 2.5A | 1 | A weak supply causes random failures |
| microSD card, 8 GB or larger (4 GB works) | 1 |  |
| CHANZON IR kit | 1 | Use 2 of the 940nm emitters and 1 VS1838B receiver. The 940nm receiver photodiodes in the kit are not used |
| 2N3904 NPN transistor | 1 |  |
| 1 kΩ resistor | 1 |  |
| 100 Ω resistor | 4 | Measure them before use |
| 47 Ω resistor | 1 | With the 100 Ω resistors it makes the two 150 Ω LED resistors (see 1.5) |
| Perfboard, about 5 x 7 cm | 1 | Use it with the long side vertical |
| 5-pin 2.54 mm male header | 1 | Break it off a longer strip |
| Female-to-female jumper wires | 5 | Perfboard header to Pi header |
| Hookup wire in 2 colors | about 2 m | For the LED leads (red for anode, black for cathode) |
| Heat-shrink tubing, small | a few cm | Slide it on before soldering |
| Soldering iron, solder, wire cutters |  |  |
| Multimeter | 1 | Strongly recommended, also for checking the resistor values |
| Clips, tape, or zip ties |  | For aiming the LEDs |

### Part 1: Hardware

#### 1.1 Pins you will use

Hold the Pi Zero with the microSD slot on the left and the 40-pin header along the top edge. Pin 1 is at the left end of the header in the bottom row (it has a square pad on the underside). Odd pins are in the bottom row, even pins in the top row.

| Column from the left | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- |
| Top row | 2 = 5V | 4 = 5V | 6 = GND | 8 | 10 | 12 = GPIO18 |
| Bottom row | 1 = 3.3V | 3 | 5 | 7 | 9 | 11 = GPIO17 |

Confirm this against a pinout diagram (search for Raspberry Pi pinout) before powering up. Pins 1 and 2 are neighbors, and feeding 5V where 3.3V belongs can damage the Pi.

Left to right, the five header holes on the perfboard connect to these Pi pins:

| Perfboard label | Wire color | Pi pin | Purpose |
| --- | --- | --- | --- |
| GND | Green | 6 | Common ground |
| TX | Purple | 12 (GPIO18) | IR transmit signal, made by the Pi's hardware PWM |
| 5V | Orange | 2 | LED power |
| 3V3 | Yellow | 1 | Receiver power |
| RX | Light gray | 11 (GPIO17) | IR receive signal |

#### 1.2 The circuit

```
 5V --[R2 150ohm]--->|--+   (LED1)
                         +-- COLL --- Collector
 5V --[R3 150ohm]--->|--+   (LED2)        2N3904 (Q1)

 TX --[R1 1k]--------------------- Base
                                     Emitter --- GND

 3V3 --- VS1838B VCC
 GND --- VS1838B GND
 RX  --- VS1838B OUT
```

In the drawing, R2 and R3 are 150 Ω each. This build makes them from smaller values: R2 is a 100 Ω and a 47 Ω in series (147 Ω), and R3 is a 100 Ω in series with two 100 Ω in parallel (150 Ω). Section 1.5 shows where each one goes.

Why it is built this way:

- A Pi pin cannot safely power IR LEDs hard enough for good range. The transistor switches 5V current through the LEDs while the GPIO only drives its base.
- Each LED has its own 150 Ω resistor, so both get the same current: about (5V - 1.3V LED - 0.2V transistor) / 150 Ω, which is roughly 23 mA each, 46 mA total. A 2N3904 handles 200 mA.
- The base resistor passes about (3.3V - 0.7V) / 1 kΩ, which is 2.6 mA. That is enough to turn the transistor fully on.
- GPIO high turns the LEDs on, so no invert setting is needed in the driver.
- The receiver runs on 3.3V so its output pin never exceeds what the GPIO tolerates.

The transmit pad connects to GPIO18 so that the 38 kHz carrier comes from the Pi's hardware PWM. The software-generated carrier (the gpio-ir-tx driver on GPIO17) lit the LEDs but did not work in testing on a Pi Zero.

#### 1.3 Identify the legs before soldering

- LED: the longer leg is the anode (+). The shorter leg, and the flat edge on the rim, mark the cathode (-).
- 2N3904 in a TO-92 package: with the flat face toward you and the legs pointing down, the order on most parts is E, B, C from left to right. Check the datasheet for your exact part. You can confirm with a multimeter in diode mode: red probe on the base and black on the emitter or collector reads about 0.6 to 0.7 V.
- VS1838B: with the dome toward you and the legs pointing down, the order on most parts is OUT, GND, VCC from left to right. Check the datasheet or markings for your part. A reversed receiver can be destroyed. The HX1838 and TL1838 variants in the kit are usually the same layout, but verify.

#### 1.4 Connection list

| Part | Leg | Connects to |
| --- | --- | --- |
| R1 1 kΩ | one end | TX |
| R1 1 kΩ | other end | Q1 base (node BASE) |
| Q1 2N3904 | emitter | GND |
| Q1 2N3904 | collector | node COLL |
| R2 150 Ω | one end | 5V |
| R2 150 Ω | other end | red wire A1 |
| R3 150 Ω | one end | 5V |
| R3 150 Ω | other end | red wire A2 |
| LED1 | anode | wire A1 |
| LED1 | cathode | black wire K1, which goes to COLL |
| LED2 | anode | wire A2 |
| LED2 | cathode | black wire K2, which goes to COLL |
| VS1838B | VCC | 3V3 |
| VS1838B | GND | GND |
| VS1838B | OUT | RX |

In this table, R2 and R3 each stand for a small resistor network (see 1.5). The LED's anode wire connects to the far end of its network.

#### 1.5 Build steps

Positions are given for a top view. Holes are written as (column, row): column 1 is the leftmost hole column and row 1 is the top row, so (3,4) is the third hole from the left and the fourth from the top. The layout uses 14 columns by 18 rows, which fits on a 5 x 7 cm board held with the long side vertical. The traces run on the underside, so when you flip the board to solder, you see them mirrored left to right.

These instructions use these wire colors: GND green, TX purple, 5V orange, 3V3 yellow, RX light gray. The collector trace is blue, and the short ties that join R3b and R3c are a dark wire.

Part positions:

| Part | Position |
| --- | --- |
| Header, 5 pins | Row 1, columns 2 to 6: GND (2,1), TX (3,1), 5V (4,1), 3V3 (5,1), RX (6,1) |
| R1 1 kΩ | Stands in column 3, leads at (3,4) and (3,8) |
| Q1 2N3904 | Row 9, flat face toward the bottom edge: E (2,9), B (3,9), C (4,9) |
| R2a 100 Ω | Stands in column 6, leads at (6,6) and (6,10) |
| R2b 47 Ω | Stands in column 6, leads at (6,10) and (6,14). R2a and R2b are in series: 147 Ω |
| R3a 100 Ω | Stands in column 9, leads at (9,6) and (9,10) |
| R3b 100 Ω | Stands in column 9, leads at (9,10) and (9,14) |
| R3c 100 Ω | Stands in column 10, leads at (10,10) and (10,14). R3b and R3c are in parallel (50 Ω), and together are in series with R3a: 150 Ω |
| Receiver VS1838B | Row 8, dome toward the top edge: VCC (11,8), GND (12,8), OUT (13,8) |
| LED wire pads | A1 (6,14) is R2b's bottom lead. A2 (10,14) is R3c's bottom lead. K1 (6,16) and K2 (9,16) are holes on the collector trace |

Underside traces, one per net:

| Net | Route |
| --- | --- |
| Ground (green) | From (2,1) straight down column 2 to row 18, right along row 18 to column 12, then up column 12 to the receiver's GND pin (12,8). Q1's emitter (2,9) sits on this run |
| TX (purple) | From (3,1) down to R1's top lead (3,4). Then R1's bottom lead (3,8) to Q1's base (3,9) |
| 5V (orange) | From (4,1) down to row 6, then right along row 6 to column 9. R2a's top lead (6,6) and R3a's top lead (9,6) sit on this run |
| 3V3 (yellow) | From (5,1) down to row 4, right along row 4 to column 11, then down to the receiver's VCC pin (11,8) |
| RX (light gray) | From (6,1) down to row 2, right along row 2 to column 13, then down to the receiver's OUT pin (13,8) |
| R3 parallel ties (dark wire) | Bridge (9,10) to (10,10) and bridge (9,14) to (10,14) with solder or a short bare wire. This puts R3b and R3c in parallel |
| Collector (blue) | From Q1's collector (4,9) down column 4 to row 16, then right along row 16 to column 9. K1 and K2 sit on this run |

Steps:

1. Solder the 5-pin male header at (2,1) through (6,1) with the long pins facing up. Label the pins GND, TX, 5V, 3V3, RX from left to right.
2. Measure each resistor with a multimeter. The 100 Ω resistors should read close to 100 Ω, and the 47 Ω close to 47 Ω. If one of the 100 Ω resistors reads well off, use it as R3b or R3c, where its error counts for only a quarter as much.
3. Solder R1 standing in column 3, with its leads at (3,4) and (3,8).
4. Solder Q1 in row 9 with E at (2,9), B at (3,9), C at (4,9) and the flat face toward the bottom edge. Check the pin order first (section 1.3).
5. Build the R2 network in column 6. Solder R2a (100 Ω) from (6,6) to (6,10) and R2b (47 Ω) from (6,10) to (6,14). R2a's bottom lead and R2b's top lead share hole (6,10); solder them together there.
6. Build the R3 network. Solder R3a (100 Ω) in column 9 from (9,6) to (9,10), R3b (100 Ω) in column 9 from (9,10) to (9,14), and R3c (100 Ω) in column 10 from (10,10) to (10,14). R3a's bottom lead and R3b's top lead share hole (9,10). Then tie the pairs: bridge (9,10) to (10,10) and bridge (9,14) to (10,14).
7. Solder the receiver at (11,8), (12,8), (13,8) with its dome toward the top edge. Check its pin order first (section 1.3).
8. Make the underside traces from the table above, one net at a time, using bare wire, trimmed component leads, or solder bridges. Start with ground. Leave an empty row between runs that sit side by side.
9. Slide heat-shrink onto four wires of about 30 cm: two red, two black. Solder a red wire to A1 and A2 and a black wire to K1 and K2. Solder LED1 to the A1 and K1 pair and LED2 to the A2 and K2 pair, anode to red and cathode to black. Shrink the tubing over the joints.
10. Inspect every joint for solder bridges and cold joints (dull or cracked). No two traces should cross, and the only ties between neighboring parts are the two R3 bridges. Reflow any joint that looks doubtful.

#### 1.6 Checks before connecting to the Pi

With the board unplugged and a multimeter in continuity mode:

- 5V to GND: no beep.
- 3V3 to GND: no beep.
- 5V to 3V3: no beep.
- Resistance from the 5V pad to each LED's anode wire: about 147 Ω for LED1 and 150 Ω for LED2.
- Resistance from G17 to Q1's base: about 1 kΩ.

#### 1.7 Connect and place

1. With the Pi powered off, connect the five jumpers: GND (green) to pin 6, TX (purple) to pin 12, 5V (orange) to pin 2, 3V3 (yellow) to pin 1, RX (light gray) to pin 11. Check each one twice.
2. Aim the LEDs at the tree's hanging receiver, one on each side, 30 to 100 cm away with a clear line of sight. The 45 degree beam is forgiving. Use clips or tape to hold them.
3. Keep the VS1838B somewhere you can point the real remote at it while recording codes.

### Part 2: Raspberry Pi setup

#### 2.1 Flash the OS

1. Open Raspberry Pi Imager. Device: Raspberry Pi Zero. OS: Raspberry Pi OS (other), then Raspberry Pi OS Lite (32-bit). Storage: your microSD card.
2. Open the settings: set hostname to treelights, set a username and password, enter your 2.4 GHz Wi-Fi name and password plus the Wi-Fi country, set your time zone, and under Services enable SSH with password authentication.
3. Write the card, put it in the Pi, and power it on. The first boot is slow on a Zero, so wait 2 to 3 minutes.

A 4 GB card is Raspberry Pi's recommended minimum for the Lite OS, so it works. The OS uses roughly 2 GB and the packages in 2.3 add a few hundred MB, which leaves about 1 GB free. Run sudo apt clean after the installs in 2.3 to clear downloaded files. If you have an 8 GB or larger card, use that for more headroom.

#### 2.2 Connect over SSH

From a terminal on your computer (PowerShell on Windows 10/11, Terminal on macOS):

```
ssh YOURUSER@treelights.local
```

If treelights.local is not found, look up the Pi's IP address in your router's device list and use that instead. Type yes when asked to accept the fingerprint.

#### 2.3 Update and install packages

```
sudo apt update
sudo apt full-upgrade -y
sudo apt install -y v4l-utils python3-flask python3-apscheduler unzip
```

Do not install lirc or lircd. The app talks to the kernel IR drivers directly through ir-ctl.

Set the time zone, because schedules fire in the Pi's local time:

```
sudo timedatectl set-timezone America/New_York
timedatectl
```

Replace America/New\_York with yours (find it with timedatectl list-timezones). The output should show the right time zone and System clock synchronized: yes.

#### 2.4 Enable the IR drivers

```
sudo nano /boot/firmware/config.txt
```

On older OS images the file is /boot/config.txt. Add these two lines at the bottom:

```
dtoverlay=gpio-ir,gpio_pin=17
dtoverlay=pwm-ir-tx,gpio_pin=18
```

While the file is open, find the line dtparam=audio=on and change it to dtparam=audio=off. The hardware PWM that makes the carrier conflicts with the onboard audio driver. If you added the old gpio-ir-tx line from an earlier version of this guide, remove it.

Save with Ctrl+O, Enter, then Ctrl+X. Reboot with sudo reboot, wait a minute, and SSH back in.

#### 2.5 Verify the IR devices

```
ls /dev/lirc*
for d in /dev/lirc*; do echo == $d; ir-ctl -d $d -f; done
```

You should see two devices, for example /dev/lirc0 and /dev/lirc1. One reports 'Device can receive raw IR' (your receiver) and the other 'Device can send raw IR' (your transmitter). The numbers can change between boots, and the app and the recording script detect them automatically. If you see only one device, check the two config lines for typos and reboot. You can also look at the boot messages with:

```
dmesg | grep -i -E 'lirc|gpio-ir'
```

#### 2.6 Test the receiver

Use your receive device in place of /dev/lirc1 below:

```
ir-ctl -d /dev/lirc1 -r
```

Point the remote at the receiver and tap a button. Lines of numbers with + and - signs should appear. Press Ctrl+C to stop. If nothing appears, see Part 6.

### Part 3: Install the app

#### 3.1 Copy the files to the Pi

On your computer, clone this repository and copy it to the Pi:

```
git clone https://github.com/mjrinker/treelights.git
scp -r treelights YOURUSER@treelights.local:~/
ssh YOURUSER@treelights.local
cd treelights
chmod +x record_codes.sh install_service.sh
```

#### 3.2 Record the remote

```
./record_codes.sh
```

- The script finds your receiver automatically. For each button it asks you to press Enter, then tap that button on the real remote.
- The buttons are: on, off, dim, brighten, timer6, timer8, timer6639, timer\_clear, and mode1 to mode11 (mode N is the remote's color mode button N).
- Tap once, briefly, with the remote about 5 to 15 cm from the receiver. Do not hold the button, because holding sends repeat codes.
- If a capture fails, the script asks you to try again.
- When done, ls codes | wc -l should print 19.
- To redo one button later, run ./record\_codes.sh mode4 (with the button name you want).

#### 3.3 Test sending

Use your transmit device in place of /dev/lirc0:

```
ir-ctl -d /dev/lirc0 --carrier 38000 --send codes/on.txt
```

The lights should react. Try off, mode3, and four sends of dim in a row. To confirm an LED is firing, look at it through your phone's front camera while sending; a working IR LED usually shows a faint glow.

#### 3.4 Run the app by hand

```
python3 app.py
```

It prints which transmit device it picked. On your phone (same Wi-Fi), open http://treelights.local:8000 and try On, a mode, and a brightness level. Press Ctrl+C in the terminal to stop it.

#### 3.5 Start on boot

```
./install_service.sh
```

Run it without sudo. It creates a systemd service for your user and starts it. Useful commands:

```
systemctl status treelights
journalctl -u treelights -f
sudo systemctl restart treelights
sudo systemctl disable --now treelights
```

Restart the service after editing app.py. New or re-recorded code files are read at send time, so they need no restart.

#### 3.6 Give the Pi a fixed address

In your router, reserve an IP address for the Pi (look under DHCP reservation or static lease; the Pi's MAC address is shown by ip link show wlan0). iPhones and Macs resolve treelights.local on their own. Some Android phones do not, so use the IP address there, for example http://192.168.1.50:8000.

#### 3.7 Add it to your home screen

- iPhone (Safari): Share, then Add to Home Screen.
- Android (Chrome): the menu, then Add to Home screen or Install app.

The home-screen icon is a tree on both iPhone and Android. If you added the app before the icon existed, delete the old shortcut and add it again, because phones cache the icon. It is a plain-HTTP page, so it has no service worker and no offline mode. That is fine, because the page is useless without the Pi anyway. Do not forward this app's port on your router: it is meant for your home network only.

### Part 4: Using the app

#### Lights tab

- Power: On and Off.
- Brightness: the minus and plus buttons send one dimmer or brighter step. The numbered buttons 1 to 4 are levels. Level 1 sends dimmer four times. Level 2 sends dimmer four times and then brighter once, level 3 sends brighter twice, and level 4 brighter three times. A level takes about 2 to 3 seconds because there is a short pause between codes.
- Modes: each bulb shows its pattern. The number matches the remote's button.
  1. Color cycle (staccato)
  2. Multicolor (RGB)
  3. Warm white
  4. Warm white with some color (mostly warm)
  5. Warm white with more color (mostly multicolor)
  6. Slo-glo (gradual color cycle)
  7. Breathing (staccato twinkling cycle)
  8. Multicolor flashing
  9. Warm white flashing
  10. Color cycle flashing
  11. In Wave (fading twinkling cycle)
- Timers: 6h, 8h, 6/6/3/9, and Clear, matching the remote. (The tree's 6639 timer is labeled 6/6/3/9 in the app.)

#### Hide and show buttons

Tap Edit at the top. Every button gets a small marker: a filled dot means shown and a hollow ring means hidden. Tap a button to flip it, then tap Done. The setting is stored on the Pi, so every phone sees the same layout.

#### Schedules tab

1. Tap New schedule.
2. Enter a name and a time, and pick the days (all days are selected by default).
3. Add steps in order using the dropdown and the Add step button. Remove a step with its x.
4. Tap Save schedule. Use the toggle on a card to pause or resume it, Run now to test it, Edit to change it, and Delete to remove it.

Because the lights report no state, always begin with On. Examples:

- Evening on, weekdays 5:30 PM: On, Mode 3, Brightness 3.
- Night off, every day 11:30 PM: Off.
- Self-limiting evening: On, Mode 6, then 6h timer. The tree's own timer turns the lights off even if the Pi is down at that moment (test how your tree's timer behaves first).

Schedules are saved in data.json and reloaded when the app starts. After a power loss the Pi needs Wi-Fi to fix its clock, so a job that was due during the outage runs up to 15 minutes late and is skipped after that.

#### Sun-based and random schedules

In the schedule form, When has two choices:

- Exact time: runs at the time you choose. The time can be a clock time, or a sun time with an optional offset, such as 30 minutes before sunset. The sun times are sunrise, sunset, dawn, dusk, nightfall, and solar noon.
- Random time between: pick a start and an end. Each day the schedule runs at a random moment between them, which is handy for making the house look lived in while you are away. Both ends can be clock times or sun times, for example from an hour before sunset to nightfall. A window that runs past midnight, such as 11 PM to 1 AM, works too.

The random time is picked once each day, shortly after midnight, and is kept if the Pi restarts. The schedule card shows the time it picked for today, or the next window.

Sun times need your location. On the More tab, tap Set location and enter your latitude and longitude (press and hold your home in a map app to read them). The card then lists today's times so you can check them. The times are worked out on the Pi without the internet, and they agree with published tables to within a few minutes.

What the sun times mean:

- Sunrise and sunset: the top edge of the sun at the horizon.
- Dawn and dusk: the sun 6 degrees below the horizon (civil twilight), just before sunrise and just after sunset.
- Nightfall: the sun 18 degrees below the horizon (astronomical dusk), when the sky is fully dark.
- Solar noon: the sun at its highest.

Far from the equator, some sun times do not happen on some days, such as sunset at midsummer in the Arctic. The schedule simply skips those days. Changing your location picks today's times again.

#### Duplicating a schedule

Tap Duplicate on a schedule card. A form opens with a copy named Copy of the original. Change anything you like, then tap Save schedule. Nothing is created until you save, so the copy cannot double up with the original by accident.

#### Timers tab

A timer runs its steps once and then removes itself. Use it to turn the lights off after a few hours, or at a certain date and time.

1. Tap New timer.
2. Under When, choose After a set time (type hours and minutes, or tap a quick pick such as 2 hours) or At a date and time.
3. Under Then do, add the steps to run when the timer ends. Off is added for you, and you can add or remove steps the same way as in schedules.
4. Check Turn the lights on now to send On right away. With Off as the step, that gives you On for 2 hours, for example.
5. Tap Start timer. The Timers tab shows when it will run and a countdown. Tap Cancel timer to stop it.

- App timers are separate from the tree's own 6h, 8h, and 6639h timer buttons, which run inside the tree's receiver. App timers run on the Pi, so the Pi has to stay on and connected.
- Timers are saved in data.json and come back after a reboot. A timer that came due while the Pi was off still runs if it is at most 15 minutes late; older ones are dropped.
- You can have up to 20 timers at once, at most a year ahead. Dates and times use the Pi's time zone.

#### Presets

A preset is a saved list of steps shown as a button on the Lights tab. One tap runs the steps in order, so On, Mode 3, Brightness 2 becomes a single button. Because the tree cannot report its state, a preset is also a reliable way to put it into a known setting.

1. On the Lights tab, tap Edit, then New preset.
2. Type a name and add steps, the same way as in schedules.
3. Tap Save, then Done.

Tap a preset to run it. To change or delete one, tap Edit and then tap the preset. You can have up to 24.

#### Waits (pauses between steps)

In any list of steps, whether a preset, a schedule, or a timer, you can add a wait. Under the step picker, type a length, choose seconds or minutes, and tap Add wait.

- Use waits to space out commands, for example Mode 3, wait 5 seconds, Brightness 2 if the tree needs a moment between buttons. You can also make a slow fade: Brightness 1, wait 5 minutes, Brightness 2, wait 5 minutes, Brightness 3.
- One wait can be 1 second to 10 minutes. All the waits in one list can add up to at most 1 hour. For anything longer, use a timer.
- A list with waits keeps running in the background after you tap it, and the other buttons still work in the meantime. The activity log shows each step as it is sent.
- If the app restarts while a list is waiting, for example because the Pi reboots, the rest of that list is skipped.
- Tapping a preset twice runs it twice at the same time.

#### Current state and Last state

The tree reports nothing back, so the app keeps track of what it last sent, and, if Listen to the remote is on (More tab), what the real remote sent.

- A preset gets a gold outline when the tree is in the state that preset sets, for example On, Mode 3, Brightness 2, and the buttons it sets are outlined too. A preset that only makes a relative change, such as one press of dimmer, is never outlined.
- The buttons for the current On or Off, mode, and brightness have a gold outline. The page refreshes itself every few seconds, so a press of the real remote shows up without reloading.
- This is only what the app knows. It can be wrong after a power cut, or if someone uses the button on the light module itself. Pressing the right buttons fixes it.
- While the tree is off it ignores every button except On, so the app ignores mode, brightness, and timer presses made while it is off. When you turn it on, it resumes the mode and brightness it had before.
- The tree's own timers (6h, 8h, 6/6/3/9) get a gold outline while one is active, and a small badge on the button counts down the time left (hours:minutes:seconds). The 6/6/3/9 timer (the remote's 6639 button) runs in four parts that repeat until you press Clear: on 6 hours, off 6, on 3, off 9. Its badge shows which part it is in (for example 2/4 · 6h off) and the countdown to the next part, and the app follows the tree on and off as the parts change. If your tree's 6639 works differently, change PARTS_6639 in app.py. Clear, Off, or the timer running out deactivates it. Pressing Off cancels the tree's own timer, as it does on the real remote. When a timer runs out, the app assumes the tree switched itself off.

The Last state button sits next to On and Off.

- Last state goes back to the previous mode and brightness. On and Off presses are skipped, so after turning the tree off and on again it still goes back to the setting before your last change.
- If the tree is off, it also sends On.
- A burst of changes counts as one: a preset, or a few quick taps of dimmer or brighter within 10 seconds. Last state goes back to how it was before the burst.
- Pressing it again goes back to where you were, like the last-channel button on a TV remote.
- It is greyed out until there is a previous state, and its tooltip says where it would go. Under Edit you can hide it like any other button.

The Google bridge reads this state, so the Google Home app shows On or Off and the brightness from it. After updating, say Hey Google, sync my devices once so Google starts asking. To keep the earlier behavior, where Google does not ask for state, add this line to bridge\_config.json (keep the commas between entries correct), restart the bridge, and re-sync:

```
"command_only": true,
```

#### Season dates for schedules

In the schedule form, tick Only during a season and choose a start and end date, such as December 1 to January 6. The dates repeat every year, and a range that crosses New Year works. Outside the season the schedule does nothing, and its card shows when it will next run, which can be months away.

#### Vacation mode and skipping a run

- Vacation mode is a card at the top of the Schedules tab. It stays collapsed, showing only its name and the toggle, until you turn vacation mode on, which opens it. The arrow next to the name opens or closes it whenever you like, so you can set it up before switching it on. Turn it on and the app pauses every schedule and every timer, and makes the lights look like someone is home. Pick a "Back on" date first, or after, and it switches itself off that morning, so schedules run again on that day. The return date has to be after today and within a year.
- While it is on, the buttons and the real remote still work. Each schedule card says "Paused by vacation mode". Every schedule run or timer it holds back is written to the activity log as skipped. A timer that is held back is gone for good, because timers only run once.
- "Make it look like someone is home" is on by default. Each evening, at random times, the lights turn on, change to a different mode now and then, sometimes go off for 8 to 25 minutes and come back on in another mode, and turn off for the night. Entries in the activity log are marked Vacation.
- You choose when the evening starts and roughly when it ends, and which of the 11 modes it may use. Start and end work like the times in a normal schedule: a clock time, or sunrise, sunset, dawn, dusk, nightfall or solar noon, with an optional number of minutes before or after (sun times need your location set). The defaults are sunset and 10:30 PM. By default it uses modes 1 to 6, the steady ones, and leaves out the flashing modes. The start and end are shifted by a random amount each day (up to about 20 minutes), and the plan is different every day.
- If you turn vacation mode on part-way through the evening, it starts a few minutes from now and carries on until the usual end time. The plan survives a restart of the Pi. If the Pi was off when an event was due, events more than 10 minutes late are dropped.
- If you turn vacation mode off while the lights are on, they stay on.
- "Skip next run" is a button on each schedule card. It skips only the next run, once: the card then says "Skipping Tue, Dec 8, 11:59 PM. Then: Wed, Dec 9, 11:59 PM". Tap "Undo skip" to take it back. A skipped run is logged as skipped, and the schedule carries on as normal after it.
- For a schedule with a random time or a sun time, the next run is the next day it applies to, or today if today's time has not passed yet.
- Editing or pausing a schedule does not cancel a skip. Deleting it does.

The buttons along the bottom of each schedule card are, from left to right: Run now (play), Skip next run (skip, highlighted while a run is being skipped; tap again to undo), Edit (pencil), Duplicate (two squares) and Delete (bin).

#### Pi power

Under Pi power on the More tab you can have the Pi shut down or restart on a schedule, with as many schedules as you like. Each has a time, days and an on/off switch, and an option to turn the tree on when the Pi starts back up (skipped while vacation mode is on, and never after an unexpected power cut).

Run this once on the Pi so the app is allowed to do it:

```
bash ~/treelights/install_power_permission.sh
```

A Pi that has shut down stays off until its power is cut and restored, so set a smart plug to switch off a few minutes after the shutdown and on again when you want it back. Nothing runs while it is off. The "Pi restarted" notification is not sent when the Pi starts up after a shutdown or restart you scheduled. A power schedule is ignored during the first 10 minutes after the Pi starts.

#### Themes

The app comes with seven looks, each in light and dark. Pick one under Theme on the More tab, below Pi power. Every section on the More tab can be collapsed by tapping its heading, and each device remembers which ones you closed. Above the themes, choose System (follows the device's light or dark setting, the default), Light or Dark. Both choices are saved on that phone or computer only.

- Modern (the default): clean and flat.
- Remote: styled like a hardware remote, with a readout showing the mode, brightness and tree timer.
- Tree: a tree at the top of the Lights tab lights up in the current mode's colors and glows more as you raise the brightness.
- Retro box: a 1960s box of Christmas lights, with the modes listed like effects printed on the box.
- Ugly sweater: a knitted look with a cross-stitched tree and the modes as sewn-on buttons.
- 8-bit: a pixel-art video game.
- Snow globe: the tree inside a snow globe, where it snows while the lights are on.

The tabs are at the bottom of the screen in every theme. The look is in static/themes.css and the fonts are in static/fonts, so copy both to the Pi along with static/index.html. The fonts are served by the Pi, so they work without the internet.

#### The More tab

Each card on the More tab can be collapsed by tapping its heading:

- Status: a health check for the Pi. It shows the Pi's clock (and whether it matches your phone), whether the clock is synced from the internet, the Wi-Fi name and signal, how long the Pi and the app have been running, the Pi's temperature, whether the IR transmitter and receiver were found, and the last send error with when it happened. Each row has an icon instead of a label (press and hold or hover to see its name). Next to the Pi's time, a blue sync icon means the clock matches your device and a green check means it is synced from the internet (a red stop sign means it isn't). The Wi-Fi row shows colored signal bars and the strength in dBm, and the temperature is green, yellow or red, shown in both °C and °F. The small i buttons explain what the values mean. Uptimes count up live. It refreshes every 15 seconds while you look at it, and Refresh updates it now. A yellow warning appears at the top of the card when something looks wrong: the Pi's clock is more than 2 minutes off from your phone, the clock hasn't synced, the Wi-Fi is very weak (-80 dBm or worse), no IR transmitter was found, or the last send failed and nothing has worked since. A wrong clock matters most, because schedules run by the Pi's clock. The Pi has no battery-backed clock, so after a power cut it can be wrong until Wi-Fi is back.
- Activity: a log of what was sent to the tree and what asked for it: the app, a preset, a schedule, a timer, Google, the real remote, or the system. The newest entries are first, failures show in red, and Clear log empties it. The last 500 entries are kept.
- Remote: logs presses of the real remote (see below).
- Notifications: phone alerts through ntfy (see below). Everything is off until you turn it on.
- Pi power: scheduled shutdowns and restarts (see above).
- Theme: how the app looks (see above).
- Location: used for sun-based schedules. In earlier versions this card was at the bottom of the Schedules tab.
- Security: set, change or remove a PIN (see below).

#### Notifications (ntfy alerts)

The Pi can send an alert to your phone when something goes wrong. It uses ntfy (ntfy.sh), a free service with no account needed. Nothing is sent until you turn it on, and each kind of alert has its own switch, also off by default.

1. Install the free ntfy app on your phone (iPhone or Android).
2. On the More tab, open Notifications and turn on Send alerts to my phone. The app makes up a long random topic name for you (tap Make one for another).
3. In the ntfy app, subscribe to that topic name.
4. Tap Send a test alert. It should arrive on your phone within a few seconds.
5. Turn on the events you care about under Tell me when:
   - A send to the tree failed (the IR LEDs or their wiring may have a problem). At most one alert every 15 minutes.
   - The real remote is used during vacation mode. It needs Listen to the remote to be on. At most one every 5 minutes.
   - The Pi restarted, which is usually a power cut. It is sent once the Wi-Fi is back, and it is not sent when you only update the app.
   - The Pi is running hot (75 °C or more). At most one an hour.

The topic name works like a password on the public ntfy.sh server: anyone who knows it can read your alerts. Use the long random one. The alerts say only things like "Mode 3 (app) could not be sent", nothing about who you are. Under Advanced you can point the Pi at your own ntfy server and give it an access token. If a notification cannot be sent, a line shows in the activity log. The control page itself is still never reachable from the internet. The Pi only makes outgoing requests to the ntfy server.

#### Logging the real remote

If you put the Pi's receiver next to the tree's own receiver, both hear the remote. The Pi matches what it hears against the buttons you recorded and adds a line to the activity log, such as Remote: Mode 3. It only listens and never acts on what it hears.

- Turn it on or off with the switch on the More tab. It needs nothing beyond the receiver you already wired, and it is on by default when a receiver is found.
- The Pi ignores what it hears while it is sending its own codes, and for about a third of a second afterward, so that its own LEDs are not logged as the remote. Pressing the remote and then an app button works fine.
- Holding a button, or a quick repeat of the same one, is logged once. Pressing again after a short pause is logged again.
- Only buttons you recorded can be recognized. Anything else is ignored.
- The button on the light module itself sends no infrared signal, so the Pi cannot hear it. Wiring into it would mean opening the module and tapping its circuit board. That is risky and depends on how the module is built, so don't try it without a close look at the board.

#### PIN

By default, anyone on your Wi-Fi can use the control page. To lock it, open More, then Security, then Set a PIN (4 to 12 digits).

- A phone asks for the PIN once and then stays signed in for 90 days. Lock this phone signs one out.
- After 5 wrong tries, sign-in locks for 10 minutes.
- Changing or removing the PIN needs the current one. Changing it signs out every other phone.
- The Google bridge runs on the Pi itself and is not asked for the PIN. Only the bridge should ever be exposed to the internet, never the control page on port 8000.
- If you are locked out, SSH into the Pi and run the commands below. They stop the app, clear the PIN, and start it again:

```
sudo systemctl stop treelights
cd ~/treelights
python3 -c "import json; d=json.load(open('data.json')); d['security']={}; d['sessions']={}; json.dump(d, open('data.json','w'))"
sudo systemctl start treelights
```

### Part 5: Tuning

- Pause between codes: GAP in app.py (default 0.3 seconds). Raise it if a command registers twice or not at all; lower it if levels feel slow.
- Brightness levels: the expand() function in app.py. Change the 4 if your remote needs a different number of dimmer presses to reach the dimmest setting.
- Carrier frequency: --carrier 38000 in the send command. Most tree remotes use 38 kHz.
- Port: the last line of app.py (default 8000).
- Backups: copy the codes folder and data.json off the Pi once everything is set up.

### Part 6: Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| No /dev/lirc\* devices | Config lines missing or mistyped, or no reboot. Recheck Part 2.4 |
| Only one lirc device | One overlay line is wrong or on the wrong GPIO number |
| Receiver shows nothing | Wrong leg order, not on 3.3V, remote not pointed at it, or OUT not wired to the RX pad |
| Recorded codes but the tree ignores them | Aim the LEDs closer and straighter; check LED polarity and transistor orientation; re-record that button; try --carrier 36000 or 40000. If the LEDs glow when held high but nothing works, the software carrier is the likely cause: use the pwm-ir-tx setup in 2.4 (this build needed it) |
| LED shows no glow on a phone camera | Transistor flipped, LED reversed, or TX not reaching the base |
| A command applies twice | Raise GAP in app.py |
| Brightness levels are off by one | The dimmer count in expand() is wrong for your remote |
| Page will not load | Phone must be on the same Wi-Fi; run systemctl status treelights; try the IP address instead of .local |
| Button shows an error message | The message is ir-ctl output: a missing codes file or a wrong device are the usual causes |
| Schedules fire at the wrong hour | Time zone or clock; check timedatectl |
| Permission denied on /dev/lirc | Add your user to the video group and reboot: sudo usermod -aG video YOURUSER |
| Random Pi crashes or disconnects | Use a proper 5V 2.5A power supply |

### Part 7: File reference

| File | What it does |
| --- | --- |
| app.py | Backend: sends IR codes, stores presets, schedules and timers, runs the scheduler, logs the real remote, handles the PIN |
| sun.py | Works out sunrise, sunset, dawn, dusk, nightfall and solar noon for sun-based schedules |
| static/index.html | The phone interface |
| static/themes.css, static/fonts/ | The seven themes and their fonts |
| static/tree.webp | The tree picture used by the Tree and Snow globe themes |
| demo/ | The demo with a pretend tree |
| install\_power\_permission.sh | Lets the app shut down and restart the Pi |
| static/\*.png | App icons |
| codes/ | One recorded file per remote button |
| record\_codes.sh | Guided recording of the remote's buttons |
| install\_service.sh | Installs the start-on-boot service for the app |
| google\_bridge.py | Optional: the Google Home bridge (sign-in and voice commands) |
| setup\_bridge.py | One-time setup for the bridge |
| install\_bridge\_service.sh | Installs the start-on-boot service for the bridge |
| google\_home\_icon\_144.png | The app icon to upload to the Google console |
| data.json | Created automatically; holds hidden buttons, presets, schedules, timers, your location, settings, and the PIN (as a hash) |
| activity.jsonl | Created automatically; the activity log |
| bridge\_config.json, bridge\_state.json | Created by the bridge. Keep them private |

### Part 8: Google Home (optional)

This lets you control the tree from the Google Home app and by voice. It adds a second small service, the bridge, that Google talks to. The integration stays in Google's private test mode, so it only works for your own account. Allow about an hour.

#### 8.1 What you can say

Google decides which phrasings it accepts, so treat these as the first ones to test.

| Say | What happens |
| --- | --- |
| Hey Google, turn on the Christmas tree (or: turn the Christmas tree on) | Sends On |
| Hey Google, turn off the Christmas tree (or: turn the Christmas tree off) | Sends Off |
| Hey Google, set the Christmas tree to warm white (or: to mode 3) | Sends that mode's button. Ending with the word mode can help, as in warm white mode |
| Hey Google, set the Christmas tree brightness to 3 | Levels 1 to 4. Larger numbers count as percentages: up to 25% is level 1, up to 50% level 2, up to 75% level 3, above that level 4 |
| Hey Google, make the Christmas tree brighter (or dimmer) | One brighter or dimmer step |
| Hey Google, set a timer for 2 hours on the Christmas tree | Starts an app timer that turns the lights off after that time. Any length up to a year. A new timer replaces the old one |
| Hey Google, cancel the Christmas tree timer | Cancels it |
| Hey Google, set the Christmas tree remote timer to 6 hours | Presses the remote's own timer button: 6 hours, 8 hours, 6639 hours, or off to clear it |
| Hey Google, set the Christmas tree preset to Evening (or: set the Christmas tree to Evening) | Runs the preset with that name, exactly as tapping it in the app. Say the preset's name as you saved it |

Limits to know about:

- Google's timers are lengths of time only. A specific clock time by voice (turn it off at 11 pm) is Google's own feature and may not work with this device. Use the Timers tab or a Google Home automation for that.
- The walkthrough 'create a Christmas tree schedule' isn't possible, because Google doesn't allow custom conversations. Use the app's Schedules tab or Google Home automations instead.
- The tree never reports its state. Google shows what the app has tracked (see Current state and Last state in Part 4), which can be wrong after a power cut or if someone uses the button on the light module.

#### 8.2 How the pieces connect

Google reaches a public https address (Tailscale Funnel), which leads to the bridge on the Pi (port 8001), which talks to the app on the Pi (port 8000), which sends the IR codes. Only the bridge is public. The control page and its buttons stay on your home network.

#### 8.3 Setup

1. Update the app first. Make sure the Pi has the latest files (app.py, the static folder, and the bridge files), restart the app with sudo systemctl restart treelights, and confirm the Timers tab shows.
2. Install Tailscale on the Pi by following Tailscale's Raspberry Pi install page for your OS version (tailscale.com/docs/install/rpi, which links a page for each version: Trixie, Bookworm, Bullseye). To see which version you have, run grep VERSION\_CODENAME /etc/os-release, then run sudo tailscale up and sign in. See 8.5 if the install fails.
3. Publish the bridge's port: sudo tailscale funnel --bg 8001, then run tailscale funnel status. It shows your public address, something like https://treelights.example.ts.net. If it says Funnel or HTTPS must be enabled, follow the link it gives you to your Tailscale admin page.
4. Create the Google project. Open the Google Home Developer Console (console.home.google.com), choose Create project, name it, and note the Project ID shown under the name. Then choose Add cloud-to-cloud integration, then Next: Develop, then Next: Setup. Leave that page open.
5. On the Pi, run cd \~/treelights && python3 setup\_bridge.py. Enter the project ID, the public address from step 3, and a password for linking. It prints the values you need.
6. Start the bridge with ./install\_bridge\_service.sh. Check curl -s http://127.0.0.1:8001/healthz, which should print ok. Then open your public address plus /healthz in your phone's browser on mobile data. It should print ok there too.
7. On the console's Setup page, fill in: Integration name (for example Christmas tree lights, without the word Google), App icon (upload google\_home\_icon\_144.png from this repository), then under Account linking the Client ID, Client secret, Authorization URL and Token URL, and the Cloud fulfillment URL. Use the values from step 5, then click Save. If the console asks for other required details, fill in the minimum, since this stays a private test.
8. In the console, open Test and start testing if it offers that.
9. On a phone signed in to the same Google account, open Google Home, tap the + button, choose Set up device, then Works with Google, and search for \[test\] followed by your integration name. Enter your password and tap Agree and link. The Christmas tree appears; pick a room for it.
10. Try the voice commands from 8.1.

For Raspberry Pi OS Trixie, the Tailscale install commands for step 2 are:

```
curl -fsSL https://pkgs.tailscale.com/stable/raspbian/trixie.noarmor.gpg | sudo tee /usr/share/keyrings/tailscale-archive-keyring.gpg >/dev/null
curl -fsSL https://pkgs.tailscale.com/stable/raspbian/trixie.tailscale-keyring.list | sudo tee /etc/apt/sources.list.d/tailscale.list
sudo apt-get update
sudo apt-get install tailscale
sudo tailscale up
```

sudo tailscale up prints a link. Open it on your phone or computer to sign in.

#### 8.4 Security

- Only the bridge is reachable from the internet, and only through the Tailscale address. The control page on port 8000 stays on your home network.
- Google can act only with a token it gets after you enter the password. Tokens are stored as hashes. Five wrong passwords lock the sign-in for 15 minutes.
- bridge\_config.json holds the client secret and is readable only by your user. Do not share it or post it.
- Unlinking in the Google Home app revokes all tokens.

#### 8.5 If the Pi Zero can't run Tailscale

Run the bridge on another always-on computer or Pi on your network. Copy google\_bridge.py and setup\_bridge.py there, install python3-flask, and start it with TREE\_APP\_URL=http://treelights.local:8000 python3 google\_bridge.py. Then install Tailscale (or another tunnel, such as Cloudflare Tunnel, which needs a domain you own) on that machine and publish port 8001 from there. Everything else in 8.3 stays the same.

#### 8.6 Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| The console can't update the setting or reach the URL | The fulfillment address isn't reachable. Check tailscale funnel status, systemctl status treelights-bridge, and the public /healthz address |
| Sign-in says Wrong password or Too many attempts | Use the password from setup. After 5 wrong tries sign-in locks for 15 minutes; sudo systemctl restart treelights-bridge clears it |
| The tree shows as offline in Google Home | The bridge can't reach the app. Check systemctl status treelights, then journalctl -u treelights-bridge -f |
| A voice phrase isn't understood | Try the controls on the device's page in Google Home first, then rephrase. Note the exact phrase and what Google said, so the mode names can be adjusted |
| You changed mode names in the bridge | Say Hey Google, sync my devices, or unlink and relink |
| The public address changed | Run python3 setup\_bridge.py again with the new address, then update the Authorization, Token and fulfillment URLs in the console |
| You want to start over | Delete bridge\_state.json and restart the bridge to sign everything out. Run setup\_bridge.py again for a new password and secret |

#### 8.7 Presets by voice

Every preset you save in the app becomes a choice in a third mode on the Christmas tree, called preset, next to the pattern and remote timer modes. The bridge reads the preset list from the app when Google syncs, so Google only learns about new, renamed or deleted presets when it syncs again. After changing presets, say Hey Google, sync my devices. A preset Google no longer knows about is not run, and the bridge says so. Two presets with the same name get a number on the second one (Evening, Evening 2). If you have no presets, the preset mode is left out. The Google Home app still shows only on, off and brightness for a light, so this is for voice. If a preset name is not understood, rename it to something short and distinct from the mode names.

#### 8.8 Picking a mode in the Google Home app

For a light, the Google Home app shows only on and off and a brightness slider. It has no place for custom modes, so the modes cannot appear on the Christmas tree's own page. If you want a way to pick a few favorite modes in the app, the bridge can add a small switch for each mode you choose, named Tree warm white, Tree multicolor, and so on. This is off by default.

- Turning a switch on sets that pattern. Turning it off turns the tree off.
- The switch for the pattern you chose last shows as on. This comes from the app's tracked state, so it can be wrong after a power cut or if the button on the light module is used.
- By voice, you can say Hey Google, turn on Tree warm white, or Tree mode 3. The earlier phrases, such as set the Christmas tree to warm white, still work.
- After updating the bridge, restart it with sudo systemctl restart treelights-bridge. Then re-sync by saying Hey Google, sync my devices, or by unlinking and relinking in the Google Home app. The new switches appear under All devices. Put them in a room, for example one named Christmas tree.
- To turn on switches for the modes you pick, add a line like this to bridge\_config.json (keep the commas between entries correct), restart the bridge, and re-sync. The numbers are the remote's mode buttons. Use true instead of a list for all 11, or false (or leave the line out) for none:

```
"mode_tiles": [3, 2, 6],
```

Google also has a scene type, but community reports say scenes do not appear as tiles in the Google Home app. They show up under Home Control in the Assistant settings and in routines. That is why the bridge uses switches instead.

A Matter version of this device would not help with modes. Google Home maps only a fixed list of Matter clusters, such as on and off, level, color, fan speed, and a few appliance modes. A custom light mode or a timer has no place in that list. Matter would add local control without a tunnel, but it would offer less than the current bridge.

## Credits

The fonts in static/fonts come from Google Fonts and are licensed under the SIL Open Font License.
