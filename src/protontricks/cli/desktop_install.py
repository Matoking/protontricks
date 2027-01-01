import argparse
import shutil
import sys
from pathlib import Path
from subprocess import run

import importlib.resources


def install_desktop_entries():
    """
    Install the desktop entry files for Protontricks.

    This should only be necessary when using an installation method that does
    not support .desktop files (eg. pip/pipx)

    :returns: Directory containing the installed .desktop files
    """
    xdg_data_dir = Path.home() / ".local" / "share"

    # Install icon
    icon_dir_path = xdg_data_dir / "icons/hicolor/scalable/apps"
    icon_path_resolver = importlib.resources.path(
        "protontricks.data.share.icons.hicolor.scalable.apps",
        "protontricks.svg"
    )

    with icon_path_resolver as icon_path:
        icon_dir_path.mkdir(exist_ok=True, parents=True)
        shutil.copy(icon_path, icon_dir_path / "protontricks.svg")

    # Install desktop file
    applications_dir = xdg_data_dir / "applications"
    applications_dir.mkdir(parents=True, exist_ok=True)

    desktop_path_resolver = importlib.resources.path(
        "protontricks.data.share.applications", "protontricks.desktop"
    )
    launch_path_resolver = importlib.resources.path(
        "protontricks.data.share.applications", "protontricks-launch.desktop"
    )

    with desktop_path_resolver as desktop_path, \
            launch_path_resolver as launch_path:
        run([
            "desktop-file-install", "--dir", str(applications_dir),
            str(desktop_path), str(launch_path)
        ], check=True)

    return xdg_data_dir


def cli(args=None):
    main(args)


def main(args=None):
    """
    'protontricks-desktop-install' script entrypoint
    """
    if args is None:
        args = sys.argv[1:]

    parser = argparse.ArgumentParser(
        description=(
            "Install Protontricks application shortcuts for the local user\n"
        ),
        formatter_class=argparse.RawTextHelpFormatter
    )

    # This doesn't really do much except accept `--help`
    parser.parse_args(args)

    print("Installing desktop integration for the local user...")
    install_dir = install_desktop_entries()
    print(f"\nDone. Files have been installed under {install_dir}")
    print("The Protontricks shortcut and desktop integration should now work.")


if __name__ == "__main__":
    main()
