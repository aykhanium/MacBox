# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the pinned Wine runtime and prepare its vendor-supplied dependencies."""

from contextlib import contextmanager
import hashlib
from pathlib import Path, PurePosixPath
import plistlib
import shutil
import subprocess
import tempfile
import zipfile

from runtime import METAL, import_runtime, validate_runtime


ARCHIVES = {
    "toolchain": (
        "https://github.com/mstorsjo/llvm-mingw/releases/download/20261117/"
        "llvm-mingw-20261117-ucrt-macos-universal.tar.xz",
        "98d340bbb8d46b09ad6886ffba88bd9d5415e131c316de48e6bd7647377446aa",
    ),
    "dxc": (
        "https://github.com/microsoft/DirectXShaderCompiler/releases/download/v1.9.2609/"
        "dxc_2026_09_29.zip",
        "ad31b1fc8443175d204f77a611fdb3ef2ec42759bdc2f1167368de24a4a7e7f1",
    ),
    "sdl-headers": (
        "https://www.libsdl.org/release/SDL2-2.32.10.tar.gz",
        "5f5993c530f084535c65a6879e9b26ad441169b3e25d789d83287040a9ca5165",
    ),
    "sdl-framework": (
        "https://www.libsdl.org/release/SDL2-2.32.10.dmg",
        "4a7ac31640d70214e848f994be8a12849c0f97918a7e6c2e27a40036166d1a7f",
    ),
}


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(directory, url, expected):
    destination = directory / url.rsplit("/", 1)[1]
    if destination.is_file() and sha256(destination) == expected:
        return destination
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        artifact = Path(temporary) / destination.name
        subprocess.run(["/usr/bin/curl", "--fail", "--location", "--silent",
                        "--show-error", "--retry", "3", "--output", str(artifact), url],
                       check=True)
        if sha256(artifact) != expected:
            raise RuntimeError(f"SHA-256 mismatch: {destination.name}")
        artifact.replace(destination)
    return destination


@contextmanager
def mounted(image, mountpoint):
    mountpoint.mkdir()
    subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-quiet",
                    "-mountpoint", str(mountpoint), str(image)], check=True)
    try:
        yield mountpoint
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", str(mountpoint)], check=True)


def copy_gptk(wine, gptk, build, expected):
    with mounted(gptk, build / "gptk") as outer:
        images = sorted(outer.glob("Evaluation*.dmg"))
        if len(images) != 1:
            raise RuntimeError("Expected one Evaluation disk image inside the Apple toolkit")
        with mounted(images[0], build / "evaluation") as inner:
            redist = inner / "redist"
            with (redist / METAL / "Resources/Info.plist").open("rb") as plist:
                if plistlib.load(plist).get("CFBundleVersion") != expected:
                    raise RuntimeError(f"Game Porting Toolkit must supply D3DMetal {expected}")
            subprocess.run(["/usr/bin/ditto", str(redist / "lib"), str(wine / "lib")], check=True)


def unpack_dxc(archive, destination):
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            # Microsoft's Windows zip uses backslashes in its entry names.
            relative = PurePosixPath(member.filename.replace("\\", "/"))
            if relative.is_absolute() or ".." in relative.parts or any(":" in p for p in relative.parts):
                raise RuntimeError(f"Unexpected path in DXC archive: {member.filename}")
            target = destination.joinpath(*relative.parts)
            if member.filename.endswith(("/", "\\")):
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(member) as incoming, target.open("wb") as output:
                    shutil.copyfileobj(incoming, output)


def build_wine(engine, lock):
    target = engine / "target"
    target.mkdir(exist_ok=True)
    wine = target / "wine-cx"
    stamp = wine / ".victory-patches"
    if not stamp.is_file() or stamp.read_text().strip() != lock["wine_patch_sha256"]:
        with tempfile.TemporaryDirectory(prefix="macbox-wine-", dir="/private/tmp") as temporary:
            alias = Path(temporary) / "target"
            alias.symlink_to(target, target_is_directory=True)
            deps = alias / "deps-x86"
            subprocess.run([str(engine / "tools/macos/build-deps.sh"), str(deps)], check=True)
            subprocess.run(["/usr/bin/env", f"DEPS={deps}", f"CROSSOVER_VERSION={lock['crossover']}",
                            str(engine / "tools/macos/build-crossover-wine.sh")], check=True)
    return wine


def add_sdl(wine, engine, headers, framework, build):
    subprocess.run(["/usr/bin/tar", "-xf", str(headers), "-C", str(build),
                    "SDL2-2.32.10/include"], check=True)
    with mounted(framework, build / "sdl") as image:
        # Keep the framework intact so its signature and Info.plist stay together.
        sdl = wine / "lib/external/SDL2.framework"
        subprocess.run(["/usr/bin/ditto", str(image / sdl.name), str(sdl)], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(sdl)], check=True)

    crossover = engine / "target/crossover"
    source = crossover / "sources/wine"
    objects = crossover / "build"
    winebus = Path("dlls/winebus.sys")
    sdl_object = build / "bus_sdl.o"
    sdl_name = '@loader_path/../../external/SDL2.framework/Versions/A/SDL2'
    # Halfwave's pinned Wine builder uses --without-sdl. Reuse its object files
    # and compile the SDL backend with the same headers and Unix library ABI.
    subprocess.run(["/usr/bin/clang", "-arch", "x86_64", "-c",
                    str(source / winebus / "bus_sdl.c"), "-o", str(sdl_object),
                    "-Iinclude", f"-I{source / 'include'}", f"-I{source / winebus}",
                    f"-I{build / 'SDL2-2.32.10/include'}", "-D__WINESRC__", "-DWINE_UNIX_LIB",
                    "-DHAVE_SDL_H=1", f'-DSONAME_LIBSDL2="{sdl_name}"',
                    "-O2", "-fvisibility=hidden", "-fno-stack-protector",
                    "-fno-strict-aliasing", "-fPIC", "-fasynchronous-unwind-tables"],
                   cwd=objects, check=True)
    module = wine / "lib/wine/x86_64-unix/winebus.so"
    matching_objects = [str(winebus / name) for name in
                        ("bus_iohid.o", "bus_udev.o", "bus_xbox360.o", "hid.o", "unixlib.o")]
    subprocess.run(["/usr/bin/clang", "-arch", "x86_64", "-dynamiclib", "-o", str(module),
                    "-install_name", "@rpath/winebus.so", "-Wl,-rpath,@loader_path/",
                    "-Wl,-rpath,@loader_path/../..", *matching_objects, str(sdl_object),
                    "dlls/ntdll/ntdll.so", "-framework", "IOKit", "-framework", "CoreFoundation"],
                   cwd=objects, check=True)
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(module)], check=True)


def prepare_runtime(state, engine, lock, gptk):
    if (state / "runtime").exists():
        issues = validate_runtime(state, lock)
        if issues:
            raise RuntimeError("\n".join(issues))
        return
    gptk = gptk.expanduser().resolve(strict=True)
    downloads = state / "downloads"
    downloads.mkdir(exist_ok=True)
    archives = {key: download(downloads, *spec) for key, spec in ARCHIVES.items()}
    with tempfile.TemporaryDirectory(prefix=".runtime-build-", dir=state) as temporary:
        build = Path(temporary)
        wine, toolchain, dxc = (build / name for name in ("wine", "toolchain", "dxc"))
        toolchain.mkdir()
        subprocess.run(["/usr/bin/tar", "-xf", str(archives["toolchain"]),
                        "--strip-components", "1", "-C", str(toolchain)], check=True)
        unpack_dxc(archives["dxc"], dxc)
        subprocess.run(["/usr/bin/ditto", str(build_wine(engine, lock)), str(wine)], check=True)
        copy_gptk(wine, gptk, build, lock["d3dmetal"])
        add_sdl(wine, engine, archives["sdl-headers"], archives["sdl-framework"], build)
        import_runtime(state, wine, toolchain, dxc, lock)
