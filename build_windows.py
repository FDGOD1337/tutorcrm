"""Package with a minimal DLL search path, isolated from other local Qt installs."""
import os
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parent
    system = Path(os.environ["SystemRoot"])
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join(map(str, [
        Path(sys.executable).parent, Path(sys.base_prefix), system / "System32", system,
    ]))
    for key in ("PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH"):
        env.pop(key, None)
    env["PYINSTALLER_CONFIG_DIR"] = str(root / "build" / "cache")
    subprocess.run([sys.executable, "windows_version.py"], check=True, cwd=root, env=env)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "--onefile",
        "--windowed", "--noupx", "--add-data", "VERSION:.", "--add-data", "QT-NOTICES.txt:.",
        "--icon", "assets/app.ico", "--add-data", "assets/app.ico:assets",
        "--version-file", "build/version.txt", "--name", "TutorCRM", "desktop.py",
    ], check=True, cwd=root, env=env)


if __name__ == "__main__":
    main()
