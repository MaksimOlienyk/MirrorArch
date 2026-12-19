# MirrorArch

An Arch Linux desktop with a horizontal Hyprland workspace, a Waybar control center and an offline graphical installer for x86-64.

[Download the UEFI test build and view assembly instructions](https://github.com/MaksimOlienyk/MirrorArch/releases/tag/v2026.12.18)

Download both ISO parts and verify the joined image before writing it to USB. The GitHub source archives are not bootable. This image reached the installer in a VM. A full installation of this build has not been tested.

![MirrorArch installer showing the update and new installation choices](docs/installer.png)

## Before installing

Use UEFI. Back up your files and save your Windows recovery key before changing partitions. This is a custom build and is not affiliated with Arch Linux.

**Power settings are aggressive.** The live image defaults to CPU polling on one core. Choose HLT for lower power use. The installed performance service requests a 99% minimum CPU frequency and disables sleep. Review [the service](media/system/usr/local/sbin/mirror-performance) before using this configuration on a laptop.

**Privacy.** The desktop records recent screen clips with OBS and stores copied text in clipboard history. Review the startup commands in [hyprland.lua](media/home/.config/hypr/hyprland.lua) before use.

- **Update MirrorArch** expects an existing MirrorArch installation. It replaces managed settings and saves a backup under `/root`. It keeps the partition layout.
- **New installation** can use free space or replace a selected Linux partition. Confirm the disk and partition before accepting an erase prompt. The default root size is 50 GiB. Remaining selected space goes to `/home`.

[Installation guide in Ukrainian](docs/installation-uk.md) · [Build notes](docs/build.md)

## Desktop

Press **Super + P** for the shortcut list. Hold **Super + V** and use the arrow keys to reposition a window. Release **V** to drop it.

Hover over the Waybar control center to see CPU and GPU temperatures, display brightness and battery status. Hover over Bluetooth or Clipboard to open the side panel. The sound panel includes a microphone noise gate set to −40 dBFS by default.

## Source map

- [Installer](media/wizard.py), [partition planner](media/layout.py) and [installation routines](media/install.py)
- [Desktop configuration](media/home/.config) and [Waybar scripts](media/home/.config/waybar/scripts)
- [Hyprland window strip](media/home/.config/hypr/window-strip) and [SDDM theme](media/system/usr/share/sddm/themes/mirror-glass)
- [Package manifest](build/list) and [ISO assembly](build.sh)

This repository contains the installer and desktop sources. MirrorGallery and ReplayGlass are separate applications. Their source trees and compiled binaries are excluded. Third-party components retain their own licenses.
