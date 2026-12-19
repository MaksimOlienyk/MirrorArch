# Build notes

This is a source snapshot of the 2026-12-18 build. ISO assembly requires additional inputs. Do not run the installer on a development host.

## Check the partition planner

Run from the repository root on Linux with Python 3, util-linux and gptfdisk. The checks use simulated layouts and a sparse test image.

```sh
PYTHONPATH=media python3 -B build/plan-test.py
PYTHONPATH=media python3 -B build/verify-layout.py
```

## Assembly inputs

1. Supply the matching Arch Linux x86-64 installation ISO under `build/archlinux-x86_64.iso`. The assembly script pins the December 2026 boot volume ID. A different base image needs matching boot entries and volume identifiers.
2. Supply the matching pacman sync databases under `build/db/sync`. Verify upstream signatures. Create `media/packages` and run `python3 build/fetch.py` to collect the files listed in `build/list`. Old package versions may require the Arch Linux Archive.
3. Provide the tools referenced by the scripts, including xorriso, mtools, bsdtar and mksquashfs. Run `python3 build/gui-layer.py` with mksquashfs at `build/tools/usr/bin/mksquashfs`.
4. Build the window strip with headers for the target Hyprland version. Compile the Waybar GTK module from `waybar-hover.c` as `waybar-hover.so` with GTK 3 and GModule. Place both shared objects next to their sources.
5. Supply the application binaries at `media/cliprecord` and `media/system/usr/local/bin/mirrorgallery`, the MirrorGallery icons, a clean OBS profile, GTK theme assets, and the wallpaper files expected by the installer and SDDM. The installer replaces the OBS profile UID placeholder at install time. Do not copy a personal browser profile or OBS account data.
6. Create `out`, `build/loader/entries` and `build/boot/syslinux`. Run `bash build.sh` with a fully staged payload. Test UEFI boot and disk selection in an isolated VM before writing removable media.

The [reference checksum](MirrorArch.iso.sha256) identifies the original image. Rebuilds can differ.
