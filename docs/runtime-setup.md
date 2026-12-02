# Runtime setup and troubleshooting

`./macbox setup --gptk <disk-image> --game <game-folder>` builds the
CrossOver 26.3.0 source with the pinned Halfwave patches and stages D3DMetal
4.0 beta 3 from the Apple disk image. It checks the vendor archive hashes
for SDL 2.32.10, LLVM-MinGW 20261117 UCRT and DXC 1.9.2609 before using them.
The source pin and runtime versions are recorded in
[`engine.lock.json`](../engine.lock.json) and
[`scripts/prepare_runtime.py`](../scripts/prepare_runtime.py). Plan for
at least 15 GB of free space for the upstream Wine build.

Game files, Rosetta, the Xcode toolchain and Apple's toolkit use their own
distribution channels. Obtain Game Porting Toolkit 4.0 beta 3 under your
Apple account from [Apple Developer Downloads](https://developer.apple.com/download/all/?q=game%20porting%20toolkit).
Use the complete game directory containing `game_scarlett_master.exe` and
its accompanying data files. The game directory can be on a mounted SSD.

## Prepared dependencies

If you already have a compatible runtime, provide its directories directly.

```sh
./macbox setup \
  --wine "/path/to/wine-cx" \
  --toolchain "/path/to/llvm-mingw" \
  --dxc "/path/to/dxc" \
  --game "/path/to/game"
./macbox doctor
./macbox build
```

- Wine is x86-64 under Rosetta. Its native library dependencies must also
  support x86-64. The Halfwave builder builds them from source because
  Apple Silicon Homebrew libraries are normally arm64.
- Use the pinned Halfwave Wine patches and the toolkit's Evaluation disk
  image inside the outer DMG. Keep the full `redist/lib` layout and the
  framework metadata. The DXC DLLs in the Windows archive are a separate
  input from D3DMetal's `libdxcompiler.dylib`. MacBox imports the Windows
  compiler from `bin/x64`.
- Setup reuses an existing `runtime` directory. To test a freshly prepared
  runtime alongside an existing installation, run the setup, build and
  launch commands with the same `MACBOX_HOME` pointing at a new directory
  outside the repository. The original installation stays available.

## Wine file access

In a default Wine prefix, drive `Z:` maps to the Mac's root directory. A
Windows process can access files subject to the macOS user's permissions.
Using a separate `MACBOX_HOME` separates MacBox's state and caches. It
does not sandbox the process.

## Connected controller with no game input

macOS can show the controller as connected while Wine's XInput sees zero
controllers. This was reproduced with an Xbox Wireless Controller
(`045e:0b20`) over Bluetooth. The pinned Halfwave Wine builder uses
`--without-sdl`, and its raw HID path did not expose this device through
XInput. Setup with `--gptk` builds the SDL backend against the same Wine
sources and installs the signed, universal SDL2 framework alongside
D3DMetal. Restart MacBox after installing a Wine change so its device
service reloads the module.

If pairing succeeds and then the device drops, reconnect from macOS Bluetooth
settings first. Check the game log for `pads=[0]` and then
`input watch: pad 0` after a press. The first line confirms enumeration.
The second shows input reaching the engine. A run can render its menus
normally even while controller input is missing. [Apple controller help](https://support.apple.com/en-us/111099)

## Rosetta exits while loading

Look in `~/Library/Application Support/MacBox/logs` for the latest
`*-run.log`. `EmulateForward on a synchronous exception` can occur when
Rosetta encounters a game vector store that crosses a protected page.
Record the fault's `x86_rip`, the mapped base for the main image, the engine
pin and the launch profile. The difference between the two addresses is the
game image offset. Halfwave supports `VICTORY_PATCH_MASKED=all,<hex offset>`
for supported instructions missed by its default scan. Such offsets depend
on the game build. A successful patch count confirms installation of the
workaround. Loading through the same scene is the test of whether it helped.
[Upstream Rosetta diagnosis](https://github.com/pragyaangaur/VIctory-macOS/issues/144)

If crashes move between different vector stores, the pinned Halfwave checkout
can generate a broader workaround with `cargo xtask wide-stores`. Use the
cached DLL from the first `image mapped` line in the run log, which names
the main game image. Use the resulting list with the same game build.

```sh
state="$HOME/Library/Application Support/MacBox"
engine="$state/sources/halfwave-0351832aa7261733676bac721b9c564214d4b01b"
image="/absolute/path/to/the/cached/main-game-image.dll"
sites="$state/cache/rosetta-wide-stores.txt"
(cd "$engine" && cargo xtask wide-stores "$image") > "$sites"
wide_path="$(python3 -c 'import sys; print("Z:" + sys.argv[1].replace("/", chr(92)))' "$sites")"
VICTORY_PATCH_WIDE="$wide_path" VICTORY_OUTPUT=1280x720 ./macbox run --console series-s
```

If a run is too slow, `VICTORY_OUTPUT=1280x720 ./macbox run` reduces the
requested output size. Menu frame rates say little about performance after
the world loads.
