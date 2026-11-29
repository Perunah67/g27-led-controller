# G27-Led-Controller
A tiny Windows app that lets you control the shift LEDs on a Logitech G27 steering wheel yourself, with no game running. Make the lights bounce, sweep, chase or flash, change the speed, and record your own animations by clicking the LEDs.

If you want to support me head on over to https://ko-fi.com/jakey15/goal?g=0

# DISCLAIMER
*This whole app was vibecoded with Claude in about 20min*

**All feedback, bug reports and suggestions are highly appreciated and you can send them in here: https://www.reddit.com/r/LogitechG/comments/1y8adjr/custom_patterns_for_g27_wheel_lights/**

# Features
- 19 built-in animations: bounce, sweeps, center in/out, fill, chase, theater chase, police flash, rev meter, sparkle, binary counter and more
- Adjustable speed, line width and pause between loops
- Choose which LEDs are used, mirror left/right, invert
- Built-in recorder: record live or frame by frame by clicking the LEDs, then save and reuse your animations
- Optional auto-pause while a game of your choice is running, so the game can control the LEDs
- Remembers your settings and recordings
- Music mode: LEDs react to whatever your PC is playing (Spotify, YouTube, etc.) as a volume meter (green > yellow > red), bass/mid/treble, or a 5-band spectrum

# Download

Grab the latest .exe from the Releases page. No Python needed.


# Run from source
Install Python 3.12 (newer versions may not have a prebuilt hidapi yet)

- py -3.12 -m pip install -r requirements.txt
- py -3.12 g27_leds_10.py

# Build the exe yourself

- py -3.12 -m pip install pyinstaller
- py -3.12 -m PyInstaller --onefile --windowed --collect-all soundcard --name G27-LED-Controller g27_leds_10.py

# How to use

Make sure your G27 is plugged in and in native G27 mode (USB ID 046d:c29b). 
- Logitech's driver software (G HUB / Gaming Software) sets this up.
- Start the app and pick an animation.
- To record: press Record, click the LEDs in the preview to toggle them, press Stop. Use Save as to keep it. Tick Step-by-step to add frames one at a time with Add frame.
 - Settings and recordings are saved as .json files next to the app. To share a recording, send the .recordings.json file.

# Limitations

G27 LEDs are on/off only with fixed colours (green, yellow, red). There is no RGB or brightness control on this hardware.

The LED command is a 5-bit mask, so the 10-LED version maps animations onto it. Use the LED layout dropdown if the order looks wrong on your wheel.
Logitech software or a running game can overwrite the LEDs. Close Logitech's LED features if you see flickering.

Windows only. Not tested on other wheels (G25, G29, etc.).

# Troubleshooting

- **"G27 not found"**: check the cable and that the wheel is in native mode.
- **"Compatibility mode"**: switch the wheel to G27 mode in Logitech's software.
- **Antivirus warning on the exe**: PyInstaller exes are often flagged falsely because they are unsigned. You can inspect or run the source instead.


# Disclaimer

Unofficial project, not affiliated with or endorsed by Logitech. Logitech and G27 are trademarks of their owners. Use at your own risk.

# Credits

The LED command follows the one used by the open-source Linux hid-lg4ff driver.
