# Tree Lights controller

Raspberry Pi Zero WH that sends IR codes to Christmas tree lights. Flask app (`app.py`) with a single-page PWA (`static/index.html`), APScheduler schedules, and a Google Home cloud-to-cloud bridge (`google_bridge.py`, port 8001, exposed with Tailscale Funnel). The control page (port 8000) stays home-network only; never expose it.

## Layout
- `app.py` backend; `sun.py` sunrise/sunset maths; `static/index.html` the UI (vanilla JS); `static/themes.css` the seven themes; `static/fonts/` self-hosted theme fonts; `static/tree.webp` the owner's tree photo (cut out), used by the tree and globe themes with bulbs at `BULB_ROWS` coordinates
- Themes: modern (default, follows light/dark), remote, tree, box, sweater, pixel, globe. Set by `<html data-theme>`, saved per device in localStorage `tl-theme`. Each has light and dark: `<html data-mode>`, chosen System/Light/Dark (localStorage `tl-mode`, default system). Check any UI change in all seven themes, both modes.
- `backup/index.before-themes.html` is the UI from before themes
- `demo/` runs the real page against a pretend backend and tree (`python3 demo/serve.py`, port 8800). When an API route or its data changes, update `demo/demo.js` to match. It is live at https://treelights-mjrinker.vercel.app: Vercel runs `demo/build.py` (see `vercel.json`) when `main` is pushed.
- `README.md` is the build guide; keep it in sync per feature (the old separate guide file is no longer in git).
- `codes/*.txt` recorded IR codes are gitignored; the ones in use live on the Pi (made with `record_codes.sh`)
- Runtime files, not in the repo: `data.json`, `device.json`, `activity.jsonl`, `bridge_config.json`, `bridge_state.json`
- Services: `treelights`, `treelights-bridge` (`install_service.sh`, `install_bridge_service.sh`)

## Hardware
TX GPIO18 (`pwm-ir-tx`) via 1k to a 2N3904 driving two IR LEDs; RX GPIO17 (`gpio-ir`, VS1838B). Devices found by capability under `/dev/lirc*`. Send with `ir-ctl --carrier 38000`.

## Behaviour to keep
- Steps: on, off, dim, brighten, level1-4, mode1-11, timer6, timer8, timer6639, timer_clear, wait:N.
- The tree reports nothing back, so `device` state is tracked from what we sent or heard from the real remote. While off, the tree ignores everything except On (so the app ignores those too).
- Tree timers: 6h and 8h switch it off at the end. 6639 repeats on 6h, off 6h, on 3h, off 9h until cleared (assumed order, unconfirmed on the real tree).
- Slo-glo (mode 6) on the real tree is a gradual fade through the static modes; the UI pictures fade through modes 2-5 (`sloVars`).
- Off clears the tree's own timer (same as the real remote). The 6639 button is labeled 6/6/3/9 in the app.
- Vacation mode (settings.vacation) and per-schedule skips (data.json `skips`) are checked when a schedule fires, in `held_back()`, and when an app timer fires (`run_timer`, skipped and dropped). Buttons and the remote ignore them. While vacation is on, `sim_loop` (a thread, every 20 s) runs a random daily plan (data.json `sim`) that imitates someone being home: on, mode changes, short off gaps, off for the night. Config in settings.vacation.sim (from, to, modes).
- Deploy: Claude copies changed files with scp to `treelights:treelights/` and restarts with `ssh treelights 'sudo -n /usr/bin/systemctl restart treelights'` (and `treelights-bridge` when google_bridge.py changed). Never overwrite codes/ or the runtime data files on the Pi.
- Google: presets are a third Modes setting (`preset`, values `preset_<id>`), built from the app's presets at SYNC time, so Google needs 'sync my devices' after preset changes.
- Remote listener ignores input for 0.35 s after its own sends.
- PIN uses hashed session cookies; requests from 127.0.0.1 without X-Forwarded-For are trusted (the bridge).

- Pi power schedules (data.json `power`, More tab) run `sudo -n /usr/bin/systemctl poweroff|reboot`, allowed by `install_power_permission.sh` (owner runs it once). Ignored in the first 10 min after boot (no RTC; avoids shutdown loops). `planned_power` + boot_id suppresses the 'Pi restarted' notification on the next boot, and if the schedule has `tree_on` sends On 10 s after that boot (not in vacation mode). A smart plug powers the Pi back on each morning.

## Workflow
One feature at a time; the owner tests on the Pi and reports fixes before the next. Done: delay action, state tracking and Last state, timer badges, vacation mode + skip next run per schedule, vacation presence simulation, presets by voice via Google, status card on the More tab (GET /api/status: Pi clock vs phone, NTP, Wi-Fi from /proc/net/wireless + nmcli, uptime, temp, IR devices, last send error from the activity log; warnings in the UI; awaiting owner test). failure alerts via ntfy (settings.notify: enabled, server, topic, token, per-event switches; `notify(event, ...)` in app.py; all off by default; token never sent to the page; awaiting owner test). UI themes with a picker on the More tab (awaiting owner test). Then: sweater/8-bit/snow globe themes, tree photo, Slo-glo fade, Pi power schedules (awaiting owner test). Nothing queued after this.
Tests used a stubbed apscheduler, a fake `ir-ctl`, the Flask test client and Playwright. The guide is README.md, kept in sync per feature.
