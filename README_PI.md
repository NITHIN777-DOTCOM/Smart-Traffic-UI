# Smart Traffic on a Raspberry Pi

An AI model watches three recorded traffic videos of a Chennai T-junction and decides, every
30 seconds, which road gets the green light. You watch it in a web browser. There is no real
traffic light: the signals exist only on screen.

## You need

- A Raspberry Pi 4 or 5 (a Pi 3 works but is slow) with **64-bit Raspberry Pi OS**: Bullseye,
  Bookworm or Trixie, Desktop or Lite. Any 64-bit Linux PC works too.
- About **3 GB free** on the SD card.
- **No internet** if the `offline` folder is on the pendrive (it normally is). Without it the Pi
  needs internet for the first setup only.

## How to run it

1. Plug in the pendrive, open a Terminal, go to its `SmartTraffic` folder, e.g.
   `cd /media/$USER/<pendrive name>/SmartTraffic`
2. **`bash setup.sh`**: once, 10 to 20 minutes. It copies everything to `~/SmartTraffic` and
   ends with `Setup complete. Run: bash start.sh`. Then you can unplug the pendrive.
3. **`cd ~/SmartTraffic && bash start.sh`**: every time. After a minute or two it prints
   `Smart Traffic is running` and the address, normally `http://localhost:8000`. A browser opens
   by itself if the Pi has one.

Press **Ctrl+C** in that window to stop it (or `bash stop.sh` from another window).

To watch from another laptop or tablet on the same Wi-Fi, open the second address `start.sh`
prints (`http://<pi address>:8000`). That is the smoother way: the other device then plays the
videos and the Pi only runs the model.

## Settings (only if you want to change something)

Edit `smarttraffic.conf` in `~/SmartTraffic` (port, local-only or Wi-Fi access, video folders,
model), save, and run `bash start.sh` again. Optional: `bash start.sh --autostart` starts it at
every boot; `bash start.sh --no-autostart` undoes that.

## Connecting the Pi to Wi-Fi (only if setup asks for internet)

Click the Wi-Fi icon on the desktop, or in a terminal:

    nmcli device wifi list
    nmcli device wifi connect "NETWORK NAME" password "PASSWORD"

or plug in an Ethernet cable. Check with `ping -c 1 pypi.org`, then run `bash setup.sh` again.

## If something goes wrong

Every message the scripts print, and what to do:

| Message | What it means and what to do |
|---|---|
| `this needs a 64-bit system` | The Pi runs the 32-bit system. Re-flash the SD card with *Raspberry Pi OS (64-bit)* using Raspberry Pi Imager, then start again. |
| `not enough free space` | Free some space: `sudo apt clean`, `sudo apt autoremove`, empty the Trash, delete big files in Downloads; or use a bigger SD card. Then run `bash setup.sh` again. |
| `no internet connection, and this folder has no offline install files` | Connect Wi-Fi or Ethernet (see above), then run `bash setup.sh` again. |
| `WARNING: this is an older Raspberry Pi` / `less than 2 GB of memory` | It runs, but slowly and it may run out of memory. A Pi 4 or 5 with 4 GB or more is better. |
| `the offline install did not work` | Setup carries on by itself with the internet instead. Nothing to do unless it stops later. |
| `installed with the system Python and library VERSION RANGES` | Neither the offline files nor the internet route worked, so a fallback was used. It runs, but the AI's decisions may differ slightly from the laptop's. Run `bash setup.sh` again with the pendrive's `offline` folder or internet to get the exact versions. |
| `The system library ... is missing` | Setup installs it with `apt` (it may ask for your password) and carries on. If it cannot, run the `sudo apt install ...` command it prints. Unrelated `apt` warnings (e.g. about NodeSource) are harmless. |
| `The libraries do not load:` then `module that failed: X` / `its error: ...` | The line names the library and its error. The next lines say what kind of problem it is. If it is not one of the rows below, run `bash setup.sh` again; if it repeats, run `bash doctor.sh` and send a photo of the screen. |
| `This is NOT a memory page-size problem. The PyTorch library ... is the GPU (NVIDIA CUDA) version` / `libcudart.so... not found` | The environment has the GPU version of PyTorch, which looks for NVIDIA graphics libraries a Pi does not have. This package installs the CPU version. Copy the latest SmartTraffic folder from the pendrive and run `bash setup.sh` again. Do **not** change the kernel for this. |
| `Python stopped with no error message (signal SEGV) while importing: X` | Python crashed while loading library X. On a Pi 5 (16 KB memory pages) setup then offers the 4 KB kernel, as a last resort (next row). |
| `Switch this Pi to the 4 KB kernel now? (y/N)` (Pi 5) | Asked only when nothing else explains the failure: the Pi 5 uses 16 KB memory pages and a library still does not load. **y**: setup checks that `/boot/firmware/kernel8.img` exists, backs up `config.txt` (`config.txt.smarttraffic-backup-<date>`) and adds `kernel=kernel8.img`; then `sudo reboot` and run `bash setup.sh` again. **N**: nothing changes, and it prints the steps to do it by hand. To undo: delete the `kernel=kernel8.img` line from `/boot/firmware/config.txt` (or put the backup back) and reboot. `bash doctor.sh` shows whether it is set. |
| `already has kernel=kernel8.img, but the page size is still 16384` | The line is there but the Pi has not been restarted since. Run `sudo reboot`, then `bash setup.sh`. |
| `the backend did not start correctly` (end of setup) | Run `bash setup.sh` again. If it repeats, run `bash doctor.sh` and send a photo of the screen. |
| `Smart Traffic is not set up yet ... Run bash setup.sh first` | Setup was never run or did not finish. Run `bash setup.sh` (from the pendrive). |
| `Port 8000 is in use by ... Using port 8001 instead` | Another program has port 8000. Nothing to do: use the address printed afterwards. |
| `Smart Traffic is already running` | It is running; open the address it names. To restart: `bash stop.sh`, then `bash start.sh`. |
| `VIDEO_DIR ... has no ... .mp4` / `HOST ... must be` / `PORT must be` | A value in `smarttraffic.conf` is wrong. Fix it, or leave the value empty for the default. |
| `the Pi is hot` / `under-voltage or throttling` | Add airflow or a fan, and use the official power supply. It runs slower until fixed. |
| `Smart Traffic stopped while starting` / `The model failed to start` | The last lines of the log are printed. Run `bash start.sh` again; if it repeats, run `bash doctor.sh` and send a photo of the screen. |
| "Backend offline" in the browser | The program is not running. Run `bash start.sh`. |
| Slow or jerky | The Pi runs the model with the same settings as the laptop (lighter settings changed its decisions). Watch from another device on the same Wi-Fi (see above) and close other programs on the Pi. |

For any other problem: `bash doctor.sh` prints what is needed to diagnose it; a photo of the
screen is enough.

## What is in the folder

| Item | What it is |
|---|---|
| `setup.sh`, `start.sh`, `stop.sh` | The two steps, and stopping |
| `smarttraffic.conf` | Optional settings |
| `offline/` | Python, the libraries and `uv` for installing with no internet (stays on the pendrive) |
| `media/model/` | The videos the AI reads (full quality) |
| `videos/` | Lighter copies of the same videos, only for showing in the browser |
| `engine/`, `bridge/`, `dist/` | The AI model, the program that runs it, and the website |
| `requirements-pi.txt`, `requirements-pi-compat.txt` | Exact library versions, and the fallback ranges |
| `doctor.sh` | Troubleshooting report |
| `start.ps1`, `stop.ps1` | The same as start and stop, for a Windows laptop |
