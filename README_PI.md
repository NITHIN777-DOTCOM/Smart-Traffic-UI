# Smart Traffic on a Raspberry Pi

This folder runs the Smart Traffic demo on a Raspberry Pi 4 or 5: an AI model watches three
recorded traffic videos of a Chennai T-junction and decides, every 30 seconds, which road gets
the green light. You watch it in a web browser. There is no real traffic light: the signals
exist only on screen.

## What is in this folder

| Item | What it is |
|---|---|
| `setup.sh` | Run once: installs everything (needs internet) |
| `start.sh` / `stop.sh` | Start and stop the demo |
| `media/model/` | The videos the AI model reads to make its decisions (full quality) |
| `videos/` | Lighter 480p copies of the same videos, only for showing in the browser |
| `engine/` | The AI model |
| `bridge/` | The program that runs the model and the website |
| `dist/` | The website |
| `requirements-pi.txt` | The list of libraries `setup.sh` installs |
| `start.ps1` / `stop.ps1` | The same, for testing on a Windows laptop |

You need a Raspberry Pi 4 or 5 with **64-bit Raspberry Pi OS** and about 4 GB of free space.

## How to run it

1. **Plug in the pendrive** and open a Terminal on the Pi. Go to the pendrive's
   `SmartTraffic` folder, for example: `cd /media/$USER/<pendrive name>/SmartTraffic`
2. **Run `bash setup.sh`** (only the first time; needs internet, takes 10 to 20 minutes).
   It copies everything to the `SmartTraffic` folder in your home folder and installs the
   libraries. You can unplug the pendrive afterwards.
3. **Run `cd ~/SmartTraffic && bash start.sh`.** Wait until it says "Smart Traffic is running"
   (loading the model takes a minute or two).
4. **Open the address it prints** in a web browser: `http://localhost:8000` on the Pi itself.

To stop it: `bash stop.sh` (in `~/SmartTraffic`).

**Tip:** you can also open the demo from another laptop or tablet on the same Wi-Fi, using the
second address `start.sh` prints (`http://<pi-ip>:8000`). That is the smoother option: the
other device then plays the three videos, so the Pi only runs the model.

## If something goes wrong

- **"this needs 64-bit Raspberry Pi OS"**: the Pi runs the 32-bit system. Install
  *Raspberry Pi OS (64-bit)* with Raspberry Pi Imager and start again from step 1.
- **Setup stops while installing libraries**: there was no internet, or it dropped. Connect
  the Pi to Wi-Fi (check that a web page opens) and run `bash setup.sh` again; it continues
  where it stopped.
- **"Port 8000 is already in use"**: Smart Traffic is perhaps already running (open the
  address), or another program uses that port. Run `bash stop.sh`, or start on another port:
  `PORT=8080 bash start.sh`.
- **"Backend offline" in the browser**: the program is not running. Run `bash start.sh` again;
  if it stops, the last lines of `run/server.log` say why.
- **Slow or jerky**: the Pi runs the model with the same settings as the laptop (lighter
  settings changed its decisions, so none are used), so it may be slower. Open the demo from
  another device on the same Wi-Fi instead (see the tip above): the Pi then only runs the
  model. Closing other programs on the Pi also helps.
- **"a system library is missing"** during setup (Raspberry Pi OS *Lite*): run
  `sudo apt install libgl1 libglib2.0-0`, then `bash setup.sh` again.
