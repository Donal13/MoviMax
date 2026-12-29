#!/usr/bin/env python3
"""Makes the installers: an .msi for Windows and a .tar.gz for Linux.

    python packaging/build.py [windows] [linux]     (both, if none is named)

They bring their own Python, Qt and FFmpeg, so nothing else has to be installed.
The one for Linux can be made on Windows too, but the .msi only on Windows. What
this downloads stays in build/cache and has to match the checksums below.
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = ROOT / "build"
RESULT = ROOT / "installers"
VERSION = re.search(r'__version__ = "(.+)"', (ROOT / "movimax/__init__.py").read_text("utf-8"))[1]
PYTHON = "3.14"

# To update one, change its address and its checksum (PyPI and GitHub show them).
# Keep the versions for Windows and Linux the same.
PYPI = "https://files.pythonhosted.org/packages/"
PARTS = {
    "python-win": (
        "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip",
        "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"),
    "python-linux": (
        "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
        "cpython-3.14.11%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
        "af8720bd1e0d71d84f3da6cbf0d8ac93fc1bc381e868f173c880a3f134bd0b19"),
    "pyqt-win": (
        PYPI + "3e/c9/5c214080b8194cc060581d2664f8839ff30626b90e70fb2e802537d27d75/"
        "pyqt6-6.12.2-cp310-abi3-win_amd64.whl",
        "430cfc8caa269fe323bf5e30027702c1994c2d8a0984ae91e2d6f87946d54b7c"),
    "pyqt-linux": (
        PYPI + "0c/4c/5c0afc82bec7248449da21771dbb02e34c91b513cb8744521cc7f4ac4c44/"
        "pyqt6-6.12.2-cp310-abi3-manylinux_2_34_x86_64.whl",
        "aa4248c59ce457e597cc78efcbd2c16eafa072c875c865acda21de590548a03a"),
    "sip-win": (
        PYPI + "d3/31/ff2980af4bcf15435a65fde29ef38b46051597a511fa07a731c65460b21a/"
        "pyqt6_sip-13.13.2-cp314-cp314-win_amd64.whl",
        "0dc243ede269ae7786002e98a647a823ae82c64fda0948491696ab1f69ea3d9e"),
    "sip-linux": (
        PYPI + "fa/18/ff0d14566c7930e21fdd45b652a2a632877640b1beb9652057b362a02e9a/"
        "pyqt6_sip-13.13.2-cp314-cp314-manylinux1_x86_64.manylinux_2_5_x86_64.whl",
        "f5b0235589a126f51d2f40f7b33daaebd9c13ca748475c69c5d105c4e9ea2bae"),
    "qt-win": (
        PYPI + "28/c6/26fd9524059e71a2ae89c5c8bd7e8f2358e49641b0273471e3f9ad13f902/"
        "pyqt6_qt6-6.12.1-py3-none-win_amd64.whl",
        "1ab5f90b863cbc074f8f097a9ddf8bfff7efa6a3048e4bb59bb94fc904a5ac91"),
    "qt-linux": (
        PYPI + "f7/eb/4540b5d63a68629b62acb02c4163becdd8d41dca6784fa0fc7feffec6ca5/"
        "pyqt6_qt6-6.12.1-py3-none-manylinux_2_34_x86_64.whl",
        "33208952342131e0477a461e31c654b679fa71b2b32af96422587ed0ea3e47ca"),
    "ffmpeg-win": (
        PYPI + "d9/07/73b19acba7237928a8199c5526d9370b842bf51db457c4cbe835d7d2b9cd/"
        "imageio_ffmpeg-0.8.2-py3-none-win_amd64.whl",
        "c5d528e1daa9c17c71d7a600c31e1a0983ca739a20dd014159b2b7431b0b1ea7"),
    "ffmpeg-linux": (
        PYPI + "5d/14/3b70aad546d18016d41ab45f41046ea0ab857a9b353fdf12f3f07a7a6f15/"
        "imageio_ffmpeg-0.8.2-py3-none-manylinux_2_28_x86_64.whl",
        "4749aa8d7c46c0c194373e97d0dba0b8cee66cd1c4fcea84a91ac37d46f79dc1"),
    "wix": (
        "https://github.com/wixtoolset/wix3/releases/download/wix3141rtm/wix314-binaries.zip",
        "6ac824e1642d6f7277d0ed7ea09411a508f6116ba6fae0aa5f2c7daa2ff43d31"),
}

# Qt is large, and MoviMax uses little of it. After a change here or a newer Qt,
# run the tests with the packaged programs: .github/workflows/installers.yml does.
MODULES = "Core|Gui|Widgets|Multimedia|MultimediaWidgets|Network|Svg"
WANTED = re.compile("|".join((
    rf"PyQt6/(__init__\.py|Qt({MODULES})\.(pyd|abi3\.so)|sip\..*(pyd|so))$",
    r"imageio_ffmpeg/.*",
    # Windows
    rf"PyQt6/Qt6/bin/(Qt6({MODULES})|(av|sw)\w+-\d+|msvcp140(_[12])?|vcruntime140(_1)?)\.dll$",
    r"PyQt6/Qt6/plugins/(platforms/q(windows|offscreen)|styles/\w+|multimedia/ffmpeg\w+)\.dll$",
    # Linux
    rf"PyQt6/Qt6/lib/libQt6({MODULES}|Concurrent|DBus|OpenGL|XcbQpa|WaylandClient|"
    r"WlShellIntegration|FFmpegStub-[\w-]+|"
    r"Quick|Qml|QmlMeta|QmlModels|QmlWorkerScript)\.so[.\d]*$",     # used by the FFmpeg plugin
    r"PyQt6/Qt6/lib/lib(av|sw|icu)\w+\.so[.\d]*$",
    r"PyQt6/Qt6/plugins/(platforms/libq(xcb|wayland|offscreen)|multimedia/libffmpeg\w+|"
    r"platformthemes/\w+|platforminputcontexts/\w+|xcbglintegrations/[\w-]+|"
    r"wayland-decoration-client/\w+|wayland-graphics-integration-client/libqt-plugin-wayland-egl|"
    r"wayland-shell-integration/libxdg-shell)\.so$",
    # Both
    r"PyQt6/Qt6/plugins/(iconengines|imageformats)/\w+\.(dll|so)$",
)))
UNWANTED_PYTHON = re.compile(
    r"(test|idlelib|tkinter|turtledemo|ensurepip|pydoc_data|site-packages|config-[^/]+|"
    r"turtle\.py|lib-dynload/(_tkinter|_curses|_test|_ctypes_test|xx|readline|_dbm|_gdbm)[^/]*)"
    r"(/|$)|(^|/)__pycache__/")


def say(text):
    print(text, flush=True)


# --- parts --------------------------------------------------------------------

def part(name):
    """The downloaded file, after checking it."""
    url, checksum = PARTS[name]
    path = BUILD / "cache" / name / urllib.parse.unquote(url.rsplit("/", 1)[1])
    if not path.exists():
        say(f"Downloading {path.name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        unfinished = path.with_name(path.name + ".part")
        with urllib.request.urlopen(url, timeout=60) as source, open(unfinished, "wb") as target:
            shutil.copyfileobj(source, target)
        unfinished.replace(path)
    with open(path, "rb") as f:
        found = hashlib.file_digest(f, "sha256").hexdigest()
    if found != checksum:
        raise SystemExit(f"{path} isn't the file it should be. Its checksum is {found}.")
    return path


def packages(system):
    """(name, contents) of what is needed from the Python packages."""
    for name in ("pyqt", "sip", "qt", "ffmpeg"):
        with zipfile.ZipFile(part(f"{name}-{system}")) as z:
            for info in z.infolist():
                if WANTED.match(info.filename) and not info.is_dir():
                    yield info.filename, z.read(info)


def app():
    """(name, contents) of MoviMax itself."""
    for path in (ROOT / "video_editor.py", *sorted((ROOT / "movimax").glob("*.py")),
                 ROOT / "movimax/movimax.svg"):
        yield path.relative_to(ROOT).as_posix(), path.read_bytes().replace(b"\r\n", b"\n")


def licences(system):
    yield "README.txt", (HERE / "LICENCES.txt").read_bytes()
    yield "MoviMax.txt", (ROOT / "LICENSE").read_bytes()
    for name, title in (("pyqt", "PyQt6 and FFmpeg, GPL 3"), ("qt", "Qt, LGPL 3"),
                        ("ffmpeg", "imageio-ffmpeg")):
        with zipfile.ZipFile(part(f"{name}-{system}")) as z:
            text = next(n for n in z.namelist() if n.endswith("LICENSE"))
            yield f"{title}.txt", z.read(text)
    if system == "win":
        with zipfile.ZipFile(part("python-win")) as z:
            yield "Python.txt", z.read("LICENSE.txt")


# --- Windows ------------------------------------------------------------------

def build_windows():
    if sys.platform != "win32":
        raise SystemExit("The Windows installer can only be made on Windows.")
    work = BUILD / "windows"
    if work.exists():
        shutil.rmtree(work)
    program, tools = work / "MoviMax", work / "python"

    def put(where, files):
        for name, data in files:
            path = program / where / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    say("Windows: putting the program together")
    dll = f"python{PYTHON.replace('.', '')}"
    with zipfile.ZipFile(part("python-win")) as z:
        z.extractall(tools)
        put("runtime", ((n, z.read(n)) for n in z.namelist()
                        if n.endswith((".dll", ".pyd", ".zip"))
                        and not re.match(r"(lib)?(_?ssl|crypto|_?sqlite)|_hashlib|winsound", n)))
    # Where this Python looks for its modules, and nowhere else
    put("runtime", [(f"{dll}._pth", f"{dll}.zip\n.\n..\\packages\n..\\app\n".encode())])
    put("packages", packages("win"))
    put("app", app())
    put("licences", licences("win"))
    # Compiled now, as nothing should be written into the program's folder later
    run(tools / "python.exe", "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash",
        "-s", program, program / "app", program / "packages")

    constants = work / "Build.cs"
    constants.write_text(
        "[assembly: System.Reflection.AssemblyTitle(\"MoviMax\")]\n"
        "[assembly: System.Reflection.AssemblyProduct(\"MoviMax\")]\n"
        f"[assembly: System.Reflection.AssemblyVersion(\"{VERSION}\")]\n"
        f"static class Build {{ public const string Python = \"{dll}.dll\"; }}\n", "utf-8")
    # The compiler that is part of Windows
    run(Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"), "/nologo",
        "/target:winexe", "/platform:x64", "/optimize", f"/out:{program / 'MoviMax.exe'}",
        f"/win32icon:{HERE / 'windows/movimax.ico'}",
        f"/win32manifest:{HERE / 'windows/MoviMax.exe.manifest'}",
        HERE / "windows/launcher.cs", constants)

    say("Windows: making the installer")
    with zipfile.ZipFile(part("wix")) as z:
        z.extractall(work / "wix")
    source = (HERE / "windows/movimax.wxs").read_text("utf-8")
    folders, components = harvest(program)
    source = source.replace("<!-- FOLDERS -->", folders).replace("<!-- FILES -->", components)
    (work / "movimax.wxs").write_text(source, "utf-8")
    run(work / "wix/candle.exe", "-nologo", "-arch", "x64", f"-dVersion={VERSION}",
        f"-dProgram={program}", f"-dIcon={HERE / 'windows/movimax.ico'}",
        "-o", work / "movimax.wixobj", work / "movimax.wxs")
    RESULT.mkdir(exist_ok=True)
    msi = RESULT / f"MoviMax-{VERSION}.msi"
    # The checks left out are about sharing a computer, but this installs for one user only;
    # the warning is about installing the same version again, which is fine
    run(work / "wix/light.exe", "-nologo", "-spdb", "-sice:ICE38", "-sice:ICE64", "-sice:ICE91",
        "-sw1076", "-ct", min(8, os.cpu_count() or 1), "-o", msi, work / "movimax.wixobj")
    return msi


def harvest(program):
    """WiX's description of all files except MoviMax.exe: (folders, components)."""
    def name(kind, path):
        return kind + hashlib.sha256(path.as_posix().encode()).hexdigest()[:32]

    def folder(path):
        inner = "".join(folder(p) for p in sorted(path.iterdir()) if p.is_dir())
        rel = path.relative_to(program)
        return f"<Directory Id=\"{name('d', rel)}\" Name={quoteattr(path.name)}>{inner}</Directory>\n"

    components = []
    for path in sorted(program.rglob("*")):
        rel = path.relative_to(program)
        if path.is_file() and rel.as_posix() != "MoviMax.exe":
            components.append(
                f"<Component Id=\"{name('c', rel)}\" Directory=\"{name('d', rel.parent)}\" Guid=\"*\">"
                f"<File Id=\"{name('f', rel)}\" KeyPath=\"yes\" Source={quoteattr(str(path))}/>"
                "</Component>\n")
    return "".join(folder(p) for p in sorted(program.iterdir()) if p.is_dir()), "".join(components)


def run(*command):
    done = subprocess.run([str(c) for c in command], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace")
    if done.returncode:
        raise SystemExit(f"{Path(command[0]).name} failed:\n{done.stdout}")


# --- Linux --------------------------------------------------------------------

def build_linux():
    RESULT.mkdir(exist_ok=True)
    result = RESULT / f"MoviMax-{VERSION}-linux-x64.tar.gz"
    unfinished = BUILD / result.name
    BUILD.mkdir(exist_ok=True)
    say("Linux: making the package")
    site = f"runtime/lib/python{PYTHON}/site-packages/"
    with tarfile.open(unfinished, "w:gz", compresslevel=6) as out:
        def put(name, data, program=False):
            info = tarfile.TarInfo(f"MoviMax-{VERSION}/{name}")
            info.size, info.mtime, info.mode = len(data), int(time.time()), 0o755 if program else 0o644
            out.addfile(info, io.BytesIO(data))

        def text(name):
            return ((HERE / "linux" / name).read_bytes().replace(b"\r\n", b"\n")
                    .replace(b"@VERSION@", VERSION.encode()))

        put("install.sh", text("install.sh"), program=True)
        put("movimax", text("movimax"), program=True)
        put("MoviMax.desktop", text("MoviMax.desktop"))
        put("movimax.xml", text("movimax.xml"))
        put("movimax.svg", (ROOT / "movimax/movimax.svg").read_bytes())
        for name, data in licences("linux"):
            put(f"licences/{name}", data)
        for name, data in app():
            put(f"app/{name}", data)
        with tarfile.open(part("python-linux")) as python:
            library = f"python/lib/python{PYTHON}/"
            for member in python:
                name = member.name.removeprefix(library)
                if member.name == f"python/bin/python{PYTHON}":
                    # Under its own name in the list of running programs
                    put("runtime/bin/movimax", python.extractfile(member).read(), program=True)
                elif member.isfile() and name != member.name and not UNWANTED_PYTHON.match(name):
                    put(f"runtime/lib/python{PYTHON}/{name}", python.extractfile(member).read())
        for name, data in packages("linux"):
            put(site + name, data, program="/binaries/ffmpeg-" in name)
    unfinished.replace(result)
    return result


if __name__ == "__main__":
    makers = {"windows": build_windows, "linux": build_linux}
    chosen = sys.argv[1:] or list(makers)
    if set(chosen) - set(makers):
        raise SystemExit(__doc__)
    for system in chosen:
        made = makers[system]()
        say(f"Made {made.relative_to(ROOT)} ({made.stat().st_size / 1e6:.0f} MB)")
