import os
import shutil
import stat
import subprocess
import textwrap
from pathlib import Path

import pytest

from protontricks.util import (create_wine_bin_dir, get_runtime_library_paths,
                               is_steam_deck, is_steam_frame, is_steamos,
                               lower_dict, run_command)


def get_files_in_dir(d):
    return {binary.name for binary in d.iterdir()}


class TestCreateWineBinDir:
    def test_wine_bin_dir_updated(self, home_dir, default_proton):
        """
        Test that the directory containing the helper scripts is kept
        up-to-date with the Proton installation's binaries
        """
        create_wine_bin_dir(default_proton)

        # Check that the Wine binaries exist
        files = get_files_in_dir(
            home_dir / ".cache" / "protontricks" / "proton" / "Proton 4.20"
            / "bin"
        )
        assert set([
            "wine", "wineserver", "wineserver-keepalive", "bwrap-launcher",
            "wineserver-keepalive.bat"
        ]) == files

        # Create a new binary for the Proton installation and delete another
        # one
        proton_bin_path = Path(default_proton.install_path) / "dist" / "bin"

        (proton_bin_path / "winedine").touch()
        (proton_bin_path / "wineserver").unlink()

        # The old scripts will be deleted and regenerated now that the Proton
        # installation's contents changed
        create_wine_bin_dir(default_proton)

        files = get_files_in_dir(
            home_dir / ".cache" / "protontricks" / "proton" / "Proton 4.20"
            / "bin"
        )
        # Scripts are regenerated
        assert set([
            "wine", "winedine", "wineserver-keepalive", "bwrap-launcher",
            "wineserver-keepalive.bat"
        ]) == files


class TestRunCommand:
    def test_user_environment_variables_used(
            self, default_proton, steam_runtime_dir, steam_app_factory,
            home_dir, command_mock, monkeypatch):
        """
        Test that user-provided environment variables are used even when
        Steam Runtime is enabled
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["echo", "nothing"],
            use_steam_runtime=True,
            legacy_steam_runtime_path=steam_runtime_dir / "steam-runtime"
        )

        # Proxy scripts are used if no environment variables are set by the
        # user
        wine_bin_dir = (
            home_dir / ".cache" / "protontricks" / "proton" / "Proton 4.20"
            / "bin"
        )

        command = command_mock.commands[-1]
        assert command.args == ["echo", "nothing"]
        assert command.env["WINE"] == str(wine_bin_dir / "wine")
        assert command.env["WINELOADER"] == str(wine_bin_dir / "wine")
        assert command.env["WINESERVER"] == str(wine_bin_dir / "wineserver")

        assert command.env["WINE_BIN"] == str(
            default_proton.proton_dist_path / "bin" / "wine"
        )
        assert command.env["WINESERVER_BIN"] == str(
            default_proton.proton_dist_path / "bin" / "wineserver"
        )

        monkeypatch.setenv("WINE", "/fake/wine")
        monkeypatch.setenv("WINESERVER", "/fake/wineserver")

        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["echo", "nothing"],
            use_steam_runtime=True,
            legacy_steam_runtime_path=steam_runtime_dir / "steam-runtime"
        )

        # User provided Wine paths are used even when Steam Runtime is enabled
        command = command_mock.commands[-1]
        assert command.args == ["echo", "nothing"]
        assert command.env["WINE"] == "/fake/wine"
        assert command.env["WINELOADER"] == "/fake/wine"
        assert command.env["WINESERVER"] == "/fake/wineserver"

    @pytest.mark.usefixtures("command_mock")
    def test_unknown_steam_runtime_detected(
            self, home_dir, proton_factory, runtime_app_factory,
            steam_app_factory, caplog):
        """
        Test that Protontricks will log a warning if it encounters a Steam
        Runtime it does not recognize
        """
        steam_runtime_medic = runtime_app_factory(
            name="Steam Linux Runtime - Medic",
            appid=14242420,
            runtime_dir_name="medic"
        )
        proton_app = proton_factory(
            name="Proton 5.20", appid=100, compat_tool_name="proton_520",
            is_default_proton=True, required_tool_app=steam_runtime_medic
        )
        steam_app = steam_app_factory(name="Fake game", appid=10)

        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=proton_app,
            steam_app=steam_app,
            command=["echo", "nothing"],
            shell=True,
            use_steam_runtime=True
        )

        # Warning will be logged since Protontricks does not recognize
        # Steam Runtime Medic and can't ensure it's being configured correctly
        warning = next(
            record for record in caplog.records
            if record.levelname == "WARNING"
            and "not recognized" in record.getMessage()
        )
        assert warning.getMessage() == \
            "Current Steam Runtime not recognized by Protontricks."

    @pytest.mark.usefixtures("steam_deck")
    def test_locale_fixed_on_steam_deck(
            self, proton_factory, default_proton, steam_app_factory, home_dir,
            command_mock, caplog):
        """
        Test that Protontricks will fix locale settings if nonexistent locale
        settings are detected and Steam Deck is used to run Protontricks
        """
        # Create binary to fake the 'locale' executable
        locale_script_path = home_dir / ".local" / "bin" / "locale"
        locale_script_path.write_text("""#!/bin/sh
            if [ "$1" = "-a" ]; then
                echo 'C'
                echo 'C.UTF-8'
                echo 'en_US'
                echo 'en_US.utf8'
            else
                echo 'LANG=fi_FI.UTF-8'
                echo 'LC_CTYPE=en_US.utf8'
                echo 'LC_TIME=en_US.UTF-8'
                echo 'LC_NUMERIC=D'
            fi
        """)
        locale_script_path.chmod(
            locale_script_path.stat().st_mode | stat.S_IEXEC
        )

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
            env={
                # Use same environment variables as in the mocked 'locale'
                # script
                "LANG": "fi_FI.UTF-8",
                "LC_CTYPE": "en_US.utf8",
                "LC_TIME": "en_US.UTF-8",
                "LC_NUMERIC": "D"
            }
        )

        # Warning will be logged to indicate 'LANG' was changed
        warning = next(
            record for record in caplog.records
            if record.levelname == "WARNING"
            and "locale has been reset" in record.getMessage()
        )
        assert warning.getMessage().endswith(
            "for the following categories: LANG, LC_NUMERIC"
        )

        # Ensure the incorrect locale settings were changed for the command
        command = command_mock.commands[-1]
        assert command.env["LANG"] == "en_US.UTF-8"
        # LC_CTYPE was not changed as 'en_US.UTF-8' and 'en_US.utf8'
        # are identical after normalization.
        assert command.env["LC_CTYPE"] == "en_US.utf8"
        assert command.env["LC_TIME"] == "en_US.UTF-8"
        assert command.env["LC_NUMERIC"] == "en_US.UTF-8"

    def test_winedlloverrides_defaults_are_set(
            self, steam_app_factory, default_proton, command_mock, caplog):
        """
        Test that Protontricks will automatically set WINEDLLOVERRIDES
        while skipping any DLLs that user has already configured
        """
        dxvk_lib_path = \
            default_proton.proton_dist_path / "lib" / "wine" / "dxvk"
        dxvk_lib_path.mkdir(parents=True)

        (dxvk_lib_path / "dxgi.dll").touch()
        (dxvk_lib_path / "d3d9.dll").touch()
        (dxvk_lib_path / "d3d11.dll").touch()

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
            env={
                "WINEDLLOVERRIDES": "fakelibrary,anotherfakelibrary=b,n;dxgi=b"
            }
        )

        command = command_mock.commands[-1]

        # User-provided environment variables are not overridden
        assert "dxgi=b" in command.env["WINEDLLOVERRIDES"]
        assert "fakelibrary=b,n" in command.env["WINEDLLOVERRIDES"]
        assert "anotherfakelibrary=b,n" in command.env["WINEDLLOVERRIDES"]

        # DXVK overrides are set if the corresponding DLL files exist in the
        # Proton installation
        assert "d3d9=n" in command.env["WINEDLLOVERRIDES"]
        assert "d3d11=n" in command.env["WINEDLLOVERRIDES"]

        assert "d3d10core" not in command.env["WINEDLLOVERRIDES"]

    def test_gstreamer_env_is_set(
            self, steam_app_factory, default_proton, command_mock):
        """
        Test that Protontricks will automatically set GStreamer related
        environment variables if GStreamer appears to be installed for Proton
        """
        (default_proton.proton_dist_path / "lib/gstreamer-1.0").mkdir(
            parents=True
        )

        steam_app = steam_app_factory(name="Fake game", appid=10)

        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
        )

        command = command_mock.commands[-1]

        assert str(default_proton.proton_dist_path / "lib/gstreamer-1.0") \
            in command.env["GST_PLUGIN_SYSTEM_PATH_1_0"]
        assert str(steam_app.prefix_path.parent / "gstreamer-1.0") \
            in command.env["WINE_GST_REGISTRY_DIR"]

    def test_default_proton_env_vars_set(
            self, steam_app_factory, default_proton, command_mock):
        """
        Test that Protontricks will automatically set various Proton related
        environment variables, unless they're already set by the user
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
            env={
                "WINE_LARGE_ADDRESS_AWARE": "2"
            }
        )

        command = command_mock.commands[-1]

        # Default env var is set
        assert command.env["DXVK_ENABLE_NVAPI"] == "1"

        # User-set env var is not overridden
        assert command.env["WINE_LARGE_ADDRESS_AWARE"] == "2"



    def test_bwrap_launcher_crash_detected(
            self, default_new_proton, steam_app_factory, command_mock):
        """
        Test that Protontricks will raise an exception if `bwrap-launcher`
        crashes unexpectedly
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        # Mock a crashing 'bwrap-launcher'
        command_mock.launcher_working = False

        with pytest.raises(RuntimeError) as exc:
            run_command(
                winetricks_path=Path("/usr/bin/winetricks"),
                proton_app=default_new_proton,
                steam_app=steam_app,
                command=["echo", "nothing"],
                shell=True,
                use_steam_runtime=True
            )

        assert str(exc.value) == "bwrap launcher crashed, returncode: 1"

    def test_steam_compat_data_path_env_var(
            self, default_proton, steam_app_factory, monkeypatch,
            command_mock):
        """
        Test that `STEAM_COMPAT_DATA_PATH` environment variable is used
        to set the Wine prefix path if set by user
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        monkeypatch.setenv("STEAM_COMPAT_DATA_PATH", "/custom/path")

        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
        )

        command = command_mock.commands[-1]
        assert command.env["WINEPREFIX"] == "/custom/path/pfx"

    def test_explicit_xauthority_preserved(
            self, default_new_proton, steam_app_factory, tmp_path,
            monkeypatch, command_mock):
        """
        Test that an explicitly set XAUTHORITY is preserved for both
        bwrap-launcher and the executed command even when Mutter Xwayland
        auth files exist in XDG_RUNTIME_DIR
        """
        runtime_dir = tmp_path / "runtime"
        runtime_dir.mkdir()
        (runtime_dir / ".mutter-Xwaylandauth.OTHER").write_bytes(b"cookie")

        fake_proc = tmp_path / "proc"
        fake_proc.mkdir()
        monkeypatch.setattr(
            "protontricks.util._PROC_PATH", fake_proc, raising=False
        )

        explicit_auth = str(tmp_path / "custom-xauthority")
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
        monkeypatch.setenv("XAUTHORITY", explicit_auth)

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_new_proton,
            steam_app=steam_app,
            command=["/bin/env"],
            use_steam_runtime=True,
        )

        launcher_cmd = next(
            cmd for cmd in command_mock.commands
            if isinstance(cmd.args, list)
            and cmd.args[0].endswith("bwrap-launcher")
        )
        target_cmd = command_mock.commands[-1]

        assert launcher_cmd.env["XAUTHORITY"] == explicit_auth
        assert target_cmd.env["XAUTHORITY"] == explicit_auth

    def test_wayland_missing_xauthority_discovers_mutter_file(
            self, default_new_proton, steam_app_factory, tmp_path,
            monkeypatch, command_mock, caplog):
        """
        Test that when XAUTHORITY is unset under Wayland, Protontricks
        discovers the newest readable '.mutter-Xwaylandauth.*' regular file
        in XDG_RUNTIME_DIR and passes it to both bwrap-launcher and the command
        """
        runtime_dir = tmp_path / "runtime"
        runtime_dir.mkdir()

        old_auth = runtime_dir / ".mutter-Xwaylandauth.OLD111"
        old_auth.write_bytes(b"old-cookie")
        os.utime(old_auth, (1000, 1000))

        new_auth = runtime_dir / ".mutter-Xwaylandauth.NEW222"
        new_auth.write_bytes(b"new-cookie")
        os.utime(new_auth, (2000, 2000))

        # Non-regular entries should be ignored even if newer
        dir_entry = runtime_dir / ".mutter-Xwaylandauth.DIR333"
        dir_entry.mkdir()
        os.utime(dir_entry, (3000, 3000))

        symlink_entry = runtime_dir / ".mutter-Xwaylandauth.LNK444"
        symlink_entry.symlink_to(old_auth)

        fake_proc = tmp_path / "proc"
        fake_proc.mkdir()
        monkeypatch.setattr(
            "protontricks.util._PROC_PATH", fake_proc, raising=False
        )

        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_new_proton,
            steam_app=steam_app,
            command=["/bin/env"],
            use_steam_runtime=True,
        )

        launcher_cmd = next(
            cmd for cmd in command_mock.commands
            if isinstance(cmd.args, list)
            and cmd.args[0].endswith("bwrap-launcher")
        )
        target_cmd = command_mock.commands[-1]

        assert launcher_cmd.env["XAUTHORITY"] == str(new_auth)
        assert target_cmd.env["XAUTHORITY"] == str(new_auth)
        assert any(
            str(new_auth) in record.getMessage()
            for record in caplog.records
            if record.levelname == "INFO"
        )

    def test_wayland_missing_xauthority_discovers_from_proc_xwayland(
            self, default_new_proton, steam_app_factory, tmp_path,
            monkeypatch, command_mock):
        """
        Test that when a running Xwayland process matching DISPLAY exists in
        /proc, its '-auth' file is preferred over stale files in
        XDG_RUNTIME_DIR
        """
        runtime_dir = tmp_path / "runtime"
        runtime_dir.mkdir()

        auth_0 = runtime_dir / ".mutter-Xwaylandauth.DISP0"
        auth_0.write_bytes(b"cookie0")
        os.utime(auth_0, (1000, 1000))

        auth_1 = runtime_dir / ".mutter-Xwaylandauth.DISP1"
        auth_1.write_bytes(b"cookie1")
        os.utime(auth_1, (1500, 1500))

        # Newer unrelated file in XDG_RUNTIME_DIR that Xwayland isn't using
        stale_newer = runtime_dir / ".mutter-Xwaylandauth.STALE9"
        stale_newer.write_bytes(b"stale")
        os.utime(stale_newer, (9000, 9000))

        fake_proc = tmp_path / "proc"
        (fake_proc / "not-a-pid").mkdir(parents=True)
        (fake_proc / "50").mkdir(parents=True)
        (fake_proc / "50" / "cmdline").write_bytes(b"/usr/bin/bash\x00")
        (fake_proc / "75").mkdir(parents=True)
        (fake_proc / "75" / "cmdline").write_bytes(
            b"\x00".join([b"/usr/bin/Xwayland", b":2", b"-rootless", b""])
        )
        (fake_proc / "100").mkdir(parents=True)
        (fake_proc / "100" / "cmdline").write_bytes(
            b"\x00".join([
                b"/usr/bin/Xwayland", b":0", b"-rootless",
                b"-auth", os.fsencode(auth_0), b""
            ])
        )
        (fake_proc / "200").mkdir(parents=True)
        (fake_proc / "200" / "cmdline").write_bytes(
            b"\x00".join([
                b"/usr/bin/Xwayland", b":1", b"-rootless",
                b"-auth", os.fsencode(auth_1), b""
            ])
        )
        monkeypatch.setattr(
            "protontricks.util._PROC_PATH", fake_proc, raising=False
        )

        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("DISPLAY", "unix:1.0")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_new_proton,
            steam_app=steam_app,
            command=["/bin/env"],
            use_steam_runtime=True,
        )

        launcher_cmd = next(
            cmd for cmd in command_mock.commands
            if isinstance(cmd.args, list)
            and cmd.args[0].endswith("bwrap-launcher")
        )
        target_cmd = command_mock.commands[-1]

        assert launcher_cmd.env["XAUTHORITY"] == str(auth_1)
        assert target_cmd.env["XAUTHORITY"] == str(auth_1)

    def test_wayland_stale_mutter_xauthority_replaced(
            self, default_proton, steam_app_factory, tmp_path,
            monkeypatch, command_mock):
        """
        Test that a stale XAUTHORITY pointing to a deleted Mutter Xwayland
        auth file is replaced with the active one
        """
        runtime_dir = tmp_path / "runtime"
        runtime_dir.mkdir()
        active_auth = runtime_dir / ".mutter-Xwaylandauth.ACTIVE"
        active_auth.write_bytes(b"active-cookie")

        fake_proc = tmp_path / "proc"
        fake_proc.mkdir()
        monkeypatch.setattr(
            "protontricks.util._PROC_PATH", fake_proc, raising=False
        )

        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
        monkeypatch.setenv(
            "XAUTHORITY", str(runtime_dir / ".mutter-Xwaylandauth.DELETED")
        )

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
        )

        assert command_mock.commands[-1].env["XAUTHORITY"] == str(active_auth)

    def test_wayland_missing_xauthority_no_files_no_crash(
            self, default_proton, steam_app_factory, tmp_path,
            monkeypatch, command_mock):
        """
        Test that missing XAUTHORITY on Wayland does not crash when no
        Xwayland auth files exist
        """
        runtime_dir = tmp_path / "empty-runtime"
        runtime_dir.mkdir()

        fake_proc = tmp_path / "proc"
        fake_proc.mkdir()
        monkeypatch.setattr(
            "protontricks.util._PROC_PATH", fake_proc, raising=False
        )

        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
        )

        assert "XAUTHORITY" not in command_mock.commands[-1].env

    def test_x11_session_does_not_use_mutter_xauthority(
            self, default_proton, steam_app_factory, tmp_path,
            monkeypatch, command_mock):
        """
        Test that a non-Wayland (X11) session does not pick up stale Mutter
        Xwayland auth files from XDG_RUNTIME_DIR
        """
        runtime_dir = tmp_path / "runtime"
        runtime_dir.mkdir()
        (runtime_dir / ".mutter-Xwaylandauth.STALE").write_bytes(b"stale")

        fake_proc = tmp_path / "proc"
        fake_proc.mkdir()
        monkeypatch.setattr(
            "protontricks.util._PROC_PATH", fake_proc, raising=False
        )

        monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
        monkeypatch.setenv("DISPLAY", ":0")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
        )

        assert "XAUTHORITY" not in command_mock.commands[-1].env

    def test_remote_display_does_not_use_local_xauthority(
            self, default_proton, steam_app_factory, tmp_path,
            monkeypatch, command_mock):
        """
        Test that a remote DISPLAY (e.g. SSH X11 forwarding) does not get
        overridden with a local Xwayland auth file
        """
        runtime_dir = tmp_path / "runtime"
        runtime_dir.mkdir()
        (runtime_dir / ".mutter-Xwaylandauth.LOCAL").write_bytes(b"local")

        fake_proc = tmp_path / "proc"
        fake_proc.mkdir()
        monkeypatch.setattr(
            "protontricks.util._PROC_PATH", fake_proc, raising=False
        )

        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setenv("DISPLAY", "localhost:10.0")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))

        steam_app = steam_app_factory(name="Fake game", appid=10)
        run_command(
            winetricks_path=Path("/usr/bin/winetricks"),
            proton_app=default_proton,
            steam_app=steam_app,
            command=["/bin/env"],
        )

        assert "XAUTHORITY" not in command_mock.commands[-1].env


class TestLauncherScripts:
    def test_bwrap_launcher_preserves_xauthority(
            self, default_new_proton, steam_app_factory, tmp_path):
        """
        Test that the generated bwrap-launcher script passes XAUTHORITY
        through in the environment to Steam Runtime's 'run' script
        """
        wine_bin_dir = create_wine_bin_dir(default_new_proton)
        bwrap_launcher = wine_bin_dir / "bwrap-launcher"
        steam_app = steam_app_factory(name="Fake game", appid=10)

        # Syntax check bwrap-launcher
        subprocess.run(["/bin/bash", "-n", str(bwrap_launcher)], check=True)

        fake_runtime = tmp_path / "fake-runtime"
        fake_runtime.mkdir()
        capture_file = tmp_path / "bwrap-env.txt"
        fake_run = fake_runtime / "run"
        fake_run.write_text(textwrap.dedent(f"""\
            #!/bin/bash
            printf 'XAUTHORITY=%s\\n' "$XAUTHORITY" > "{capture_file}"
            printf 'DISPLAY=%s\\n' "$DISPLAY" >> "{capture_file}"
            printf 'ARGS=%s\\n' "$*" >> "{capture_file}"
        """))
        fake_run.chmod(0o755)

        auth_file = tmp_path / ".mutter-Xwaylandauth.TEST01"
        auth_file.write_bytes(b"cookie")

        env = {
            "PATH": "/usr/bin:/bin",
            "PROTON_PATH": str(default_new_proton.install_path),
            "WINEPREFIX": str(steam_app.prefix_path),
            "STEAM_RUNTIME_PATH": str(fake_runtime),
            "STEAM_APP_PATH": str(steam_app.install_path),
            "STEAM_APPID": str(steam_app.appid),
            "PROTONTRICKS_TEMP_PATH": str(tmp_path),
            "PROTONTRICKS_SESSION_ID": "testsession",
            "PROTONTRICKS_LOG_LEVEL": "WARNING",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XAUTHORITY": str(auth_file),
        }

        read_fd, write_fd = os.pipe2(0)
        try:
            subprocess.run(
                [str(bwrap_launcher), str(write_fd)],
                env=env,
                pass_fds=[write_fd],
                check=True,
            )
        finally:
            os.close(read_fd)
            os.close(write_fd)

        captured = capture_file.read_text()
        assert f"XAUTHORITY={auth_file}\n" in captured
        assert "DISPLAY=:0\n" in captured

    def test_wine_launch_script_bwrap_and_direct_xauthority(
            self, default_new_proton, steam_app_factory, tmp_path):
        """
        Test that wine_launch.sh:
        - in bwrap host mode, does NOT pass --pass-env XAUTHORITY/DISPLAY/
          WAYLAND_DISPLAY to steam-runtime-launch-client (preserving the
          container's pressure-vessel Xauthority mapping), while passing
          other env vars
        - in inside-container and non-bwrap modes, preserves XAUTHORITY when
          exec'ing the Wine binary
        """
        wine_bin_dir = create_wine_bin_dir(default_new_proton)
        wine_proxy = wine_bin_dir / "wine"
        steam_app = steam_app_factory(name="Fake game", appid=10)

        # Syntax check wine_launch.sh
        subprocess.run(["/bin/bash", "-n", str(wine_proxy)], check=True)

        fake_runtime = tmp_path / "fake-runtime"
        pv_bin = fake_runtime / "pressure-vessel" / "bin"
        pv_bin.mkdir(parents=True)
        launch_capture = tmp_path / "launch-client-args.txt"
        fake_launch_client = pv_bin / "steam-runtime-launch-client"
        fake_launch_client.write_text(textwrap.dedent(f"""\
            #!/bin/bash
            printf '%s\\n' "$@" > "{launch_capture}"
        """))
        fake_launch_client.chmod(0o755)

        fake_proton_bin = tmp_path / "proton-bin"
        fake_proton_bin.mkdir()
        wine_capture = tmp_path / "wine-env.txt"
        fake_wine = fake_proton_bin / "wine"
        fake_wine.write_text(textwrap.dedent(f"""\
            #!/bin/bash
            printf 'XAUTHORITY=%s\\n' "$XAUTHORITY" > "{wine_capture}"
        """))
        fake_wine.chmod(0o755)

        auth_file = tmp_path / ".mutter-Xwaylandauth.TEST02"
        auth_file.write_bytes(b"cookie")

        base_env = {
            "PATH": "/usr/bin:/bin",
            "PROTON_PATH": str(default_new_proton.install_path),
            "PROTON_BIN_PATH": str(fake_proton_bin),
            "PROTON_LD_LIBRARY_PATH": str(tmp_path / "lib"),
            "WINEPREFIX": str(steam_app.prefix_path),
            "STEAM_RUNTIME_PATH": str(fake_runtime),
            "STEAM_APPID": str(steam_app.appid),
            "PROTONTRICKS_TEMP_PATH": str(tmp_path),
            "PROTONTRICKS_SESSION_ID": "testsession",
            "PROTONTRICKS_LOG_LEVEL": "WARNING",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XAUTHORITY": str(auth_file),
        }

        # 1. bwrap host mode: invokes steam-runtime-launch-client without
        #    overwriting container's XAUTHORITY/DISPLAY/WAYLAND_DISPLAY
        bwrap_env = dict(base_env, PROTONTRICKS_STEAM_RUNTIME="bwrap")
        subprocess.run(
            [str(wine_proxy), "--version"], env=bwrap_env, check=True
        )

        launch_args = launch_capture.read_text().splitlines()
        pass_env_vars = {
            launch_args[i + 1]
            for i, arg in enumerate(launch_args)
            if arg == "--pass-env" and i + 1 < len(launch_args)
        }
        assert "WINEPREFIX" in pass_env_vars
        assert "XAUTHORITY" not in pass_env_vars
        assert "DISPLAY" not in pass_env_vars
        assert "WAYLAND_DISPLAY" not in pass_env_vars

        # 2. Inside container mode: preserves container XAUTHORITY
        inside_env = dict(
            base_env,
            PROTONTRICKS_STEAM_RUNTIME="bwrap",
            PROTONTRICKS_INSIDE_STEAM_RUNTIME="1",
            PROTONTRICKS_FIRST_START="1",
            XAUTHORITY="/run/pressure-vessel/Xauthority",
        )
        subprocess.run(
            [str(wine_proxy), "--version"], env=inside_env, check=True
        )
        assert (
            "XAUTHORITY=/run/pressure-vessel/Xauthority\n"
            == wine_capture.read_text()
        )

        # 3. Direct (non-bwrap) mode: preserves host/discovered XAUTHORITY
        direct_env = dict(base_env, PROTONTRICKS_STEAM_RUNTIME="off")
        subprocess.run(
            [str(wine_proxy), "--version"], env=direct_env, check=True
        )
        assert f"XAUTHORITY={auth_file}\n" == wine_capture.read_text()


class TestLowerDict:
    def test_lower_nested_dict(self):
        """
        Turn all keys in a nested dictionary to lowercase using `lower_dict`
        """
        before = {
            "AppState": {
                "Name": "Blah",
                "appid": 123450,
                "userconfig": {
                    "Language": "English"
                }
            }
        }

        after = {
            "appstate": {
                "name": "Blah",
                "appid": 123450,
                "userconfig": {
                    "language": "English"
                }
            }
        }

        assert lower_dict(before) == after


class TestIsSteamOSOrValveDevice:
    def test_not_steam_deck(self):
        """
        Test that non-Steam Deck environment is detected correctly
        """
        assert not is_steam_deck()

    @pytest.mark.usefixtures("steam_deck")
    def test_is_steam_deck(self):
        """
        Test that Steam Deck environment is detected correctly
        """
        assert is_steam_deck()

    def test_is_not_steam_frame(self):
        """
        Test that non-Steam Frame environment is detected correctly
        """
        assert not is_steam_frame()

    @pytest.mark.usefixtures("steam_frame")
    def test_is_steam_frame(self):
        """
        Test that Steam Frame environment is detected correctly
        """
        assert is_steam_frame()

    def test_not_steamos(self):
        """
        Test that non-SteamOS environment is detected correctly
        """
        assert not is_steamos()

    @pytest.mark.usefixtures("steam_deck")
    def test_is_steamos(self):
        assert is_steamos()


def test_get_runtime_library_paths(default_new_proton):
    """
    Test that `get_runtime_library_paths` returns the correct LD_LIBRARY_PATH
    value using the correct order
    """
    runtime_root = \
        default_new_proton.required_tool_app.install_path / "soldier/files"
    proton_root = default_new_proton.install_path / "dist"

    # Ensure only the 'aarch64-linux-gnu' library exists for the runtime and Proton;
    # they should be only such directories present in LD_LIBRARY_PATH
    shutil.rmtree(proton_root / "lib")
    shutil.rmtree(runtime_root / "lib")

    proton_dir = proton_root / "lib/x86_64-linux-gnu"
    runtime_dir = runtime_root / "lib/x86_64-linux-gnu"

    proton_dir.mkdir(parents=True)
    runtime_dir.mkdir(parents=True)

    # Retrieve bwrap values. Runtime related directories are omitted since
    # Steam Runtime script will take care of them.
    value = get_runtime_library_paths(default_new_proton, use_bwrap=True)
    assert str(runtime_root) not in value

    paths = value.split(":")
    # x86-64 dir is included
    assert str(proton_dir) in paths
    assert str(runtime_dir) not in paths
    assert str(proton_root / "lib/i386-linux-gnu") not in paths

    value = get_runtime_library_paths(default_new_proton, use_bwrap=False)
    paths = value.split(":")

    # x86-64 dir is included for both
    assert str(proton_dir) in paths
    assert str(runtime_dir) in paths

    assert paths.index(str(proton_dir)) < paths.index(str(runtime_dir))

    # 'i386' is omitted due to the directory not existing
    assert str(proton_root / "lib/i386-linux-gnu") not in paths
    assert str(runtime_root / "lib/i386-linux-gnu") not in paths
