v0.9.3 (2026-12-17)
==================

Features
--------
  - Project settings with server-side selection of metadata profiles, workflows
    and sidecar templates; built-in definitions and editable user copies
  - generated project and film Properties dialogs, inherited metadata and
    configurable accordion fields; persistent values in .settings.yaml and
    working values in browser localStorage
  - Keep properties when creating the next film
  - workflows replace file templates, separating layout, rules and filename
    generation; workflow-specific metadata fields extend the selected profile
  - Jinja sidecar generation during capture replaces Capture presets; supports
    multiple templates and replacing or appending the image extension
  - Lightroom XMP template with archival IPTC metadata, scanner identification,
    monochrome processing, negative inversion, rotation and flip
  - monoscope
  - proxy HDMI stream via digie35_server to avoid TCP congestion
  - auto selection of camera mappings

v0.9.2 (2026-12-02)
==================

Features
--------
  - reversible desktop power-key configuration in digie35_install/uninstall
    for labwc, Wayfire and Openbox; preserves unrelated user configuration
  - support pishutdown on newer Raspberry Pi OS and the legacy shutdown helper
    on Bookworm; remove fake-process suppression of the system power dialog
  - reload labwc automatically in a desktop session, or via SIGHUP over SSH
    when exactly one labwc process belongs to the current user
  - avoid a secondary destructor AttributeError when EEPROM initialization fails

v0.9 (2026-11-18)
=================

Features
--------
  - flattening press for motorized adapter
  - still latest image from both USB preview and external stream
  - save capture preview on disk and display later in browser
  - exposure+gain backlight
  - manual backlight gain input
  - max.motor run time
  - backlight auto off
  - filmstrip preview
  - stream/snapshot mode to analyze preview image
  - color-box to get RGB value
  - hot key to clear error
  - digie35_image_analyzer tool
  - postponed backlight switch off after no film detected
  - test server controls all I/O
  - play sound on error
  - autocapture on load
  - AOT light box, Digie120 support
  - external light adapter on AOT bus (for Digie120 using Digie35 adapters)
  - external trigger support
  - reset factory settings
  - save accordion/panel state
  - backlight color temperature
  - shared local JSON storage for persistent server-side profiles and settings
  - camera profiles and command mapping
  - half-press control
  - AF/MF modes
  - manual focusing
  - display metering
  - backlight profiles and calibration
  - autofocus driven by digie on particular point
  - zoom around cursor position
  - improved image browser

Fixes
-----
  - cleanup on SIGTERM
  - RPI4 GPIO21 issue when INPUT
  - motherboard, xboard, adapter object cleanup
  - .description.txt optional in film directory
  - Eject direction not affected by reverse sense
  - use last volume even after server restart
  - digie35_install adjusts rights to parent directories to satisfy nginx

v0.8 (2025-04-24)
=================

Features
--------
  - RGB+W, RGBAW intensity control
  - more sensitive logging to avoid floods on DEBUG level
  - websocket logging, visible in browser console or CLI client
  - file template patters for name of captured file 
  - GUI accordion
  - crop slider visualization
  - settings modal dialog
  - access key rewamping
  - on-screen notification
  - focus control vs. global hotkey
  - backlight notification when more clients connected
  - image filename notification
  - digie35_test_server stuff rewritten but still in development

Fixes
-----
  - digie35_server service is frozen during boot and shutdown helper start because of missing PATH
  - USB Preview revert to last state after camera reveals
  - stop multi/serial picture when a movement key is pressed
  - CLI verbosity for server
  - revert backlight state after reload

v0.7 (2025-01-21)
=================

Features
--------
  - support for XMP presets

v0.6 (2025-01-11)
=================

Features
--------
  - bookworm support at RPI5
  - support for RPI5 power button and lxde shutdown helper
  - XMP support
  - repo moved to repos.digie35.com

Fixes
-----
  - select camera by usbid or name as usbid increases value
  - fix stepper board v 1.03 enable signal

v0.5 (2024-06-19)
=================

Features
--------
  - board 1.03 support
  - plugin detection on server side and client notification


v0.4 (2024-05-26)
=================

Fixes
-----
  * autoincrement film_id will reuse next empty film_id
  * swapped sense of reverse, i.e. normal direction is right to left
  * eject will force to move even film is not detected to refresh sensors states

Features
--------
  * hot key fo backlight
  * changelog introduced
  * do not capture when backlight is off
  * consider only files larger then 100kB as images when listing directories to avoid potential metadata, e.g. Lightroom .xmp)

v0.3 (2024-05-20)
=================

Features
--------
  * upgrade script
  * watch_*.py scripts
  * gpiozero support (required for RPI 6)
