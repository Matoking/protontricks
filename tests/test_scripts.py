import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from protontricks.util import (
    BWRAP_LAUNCHER_SH_SCRIPT,
    WINE_SCRIPT_TEMPLATE,
    WINESERVER_KEEPALIVE_SH_SCRIPT,
)

SYSTEM_PATH = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")


def _make_executable(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _spawn_fake_wineserver(tmp_dir, env):
    """Spawn a lightweight bash process whose /proc/<pid>/comm is
    'wineserver'.
    """
    script_path = tmp_dir / "wineserver"
    if not script_path.exists():
        _make_executable(script_path, "#!/bin/bash\nIFS= read -r _\n")

    proc = subprocess.Popen(
        [str(script_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )

    # Wait until the kernel has exec'd the script and comm is 'wineserver'
    comm_path = Path(f"/proc/{proc.pid}/comm")
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if (
            comm_path.is_file()
            and comm_path.read_text().strip() == "wineserver"
        ):
            return proc
        time.sleep(0.01)

    proc.terminate()
    proc.wait(timeout=5)
    raise RuntimeError("Timed out waiting for fake wineserver process")


def _stop_proc(proc):
    if proc.stdin:
        try:
            proc.stdin.close()
        except OSError:
            pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _create_wine_proxy(tmp_path, script_name="wine"):
    proton_bin = tmp_path / "proton" / "bin"
    proton_bin.mkdir(parents=True, exist_ok=True)

    _make_executable(
        proton_bin / script_name,
        f"#!/bin/bash\n"
        f"{sys.executable} -c "
        f"'import json, os; print(json.dumps(dict(os.environ)))'\n",
    )

    proxy_dir = tmp_path / "proxy"
    proxy_dir.mkdir(parents=True, exist_ok=True)
    proxy_script = proxy_dir / script_name
    content = WINE_SCRIPT_TEMPLATE.replace("@@name@@", script_name)
    content = content.replace("@@script_path@@", str(proxy_script))
    _make_executable(proxy_script, content)
    return proxy_script, proton_bin


class TestShellScriptSyntax:
    @pytest.mark.parametrize(
        "name,content",
        [
            ("wine_launch.sh", WINE_SCRIPT_TEMPLATE),
            ("bwrap_launcher.sh", BWRAP_LAUNCHER_SH_SCRIPT),
            ("wineserver_keepalive.sh", WINESERVER_KEEPALIVE_SH_SCRIPT),
        ],
    )
    def test_bash_syntax_valid(self, tmp_path, name, content):
        script = tmp_path / name
        script.write_text(content, encoding="utf-8")
        result = subprocess.run(
            ["/bin/bash", "-n", str(script)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr


class TestWineLaunchScript:
    def test_copies_ntsync_and_sync_vars_from_running_wineserver(
        self, tmp_path
    ):
        """
        Running wineserver with WINENTSYNC=1, WINEFSYNC=0, WINEESYNC=0
        propagates exact sync mode to a 2nd process launched in the prefix.
        """
        prefix = tmp_path / "pfx"
        prefix.mkdir()
        proxy_script, proton_bin = _create_wine_proxy(tmp_path)

        server_env = {
            "PATH": SYSTEM_PATH,
            "WINEPREFIX": str(prefix),
            "WINENTSYNC": "1",
            "WINE_NTSYNC": "1",
            "PROTON_USE_NTSYNC": "1",
            "WINEFSYNC": "0",
            "WINEESYNC": "0",
        }
        server = _spawn_fake_wineserver(tmp_path, server_env)
        try:
            caller_env = {
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(prefix),
                "PROTON_BIN_PATH": str(proton_bin),
                "PROTONTRICKS_STEAM_RUNTIME": "off",
                "PROTONTRICKS_LOG_LEVEL": "INFO",
                # Conflicting caller sync vars must be overridden
                "WINEFSYNC": "1",
                "WINEESYNC": "1",
            }
            result = subprocess.run(
                [str(proxy_script)],
                env=caller_env,
                capture_output=True,
                text=True,
                check=True,
            )
            child_env = json.loads(result.stdout)
            assert child_env.get("WINENTSYNC") == "1"
            assert child_env.get("WINE_NTSYNC") == "1"
            assert child_env.get("PROTON_USE_NTSYNC") == "1"
            assert child_env.get("WINEFSYNC") == "0"
            assert child_env.get("WINEESYNC") == "0"
        finally:
            _stop_proc(server)

    def test_copies_proton_no_ntsync_and_unsets_absent_sync_vars(
        self, tmp_path
    ):
        """
        When running wineserver disables ntsync via PROTON_NO_NTSYNC=1 and
        omits WINENTSYNC/WINEESYNC (like Proton's env.pop), the 2nd process
        mirrors both set and unset sync variables.
        """
        prefix = tmp_path / "pfx"
        prefix.mkdir()
        proxy_script, proton_bin = _create_wine_proxy(tmp_path)

        server_env = {
            "PATH": SYSTEM_PATH,
            "WINEPREFIX": str(prefix),
            "PROTON_NO_NTSYNC": "1",
            "WINEFSYNC": "1",
            "WINE_DISABLE_FAST_SYNC": "1",
        }
        server = _spawn_fake_wineserver(tmp_path, server_env)
        try:
            caller_env = {
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(prefix),
                "PROTON_BIN_PATH": str(proton_bin),
                "PROTONTRICKS_STEAM_RUNTIME": "off",
                "PROTONTRICKS_LOG_LEVEL": "INFO",
                # Stale caller sync vars absent from wineserver must be unset
                "WINENTSYNC": "1",
                "PROTON_USE_NTSYNC": "1",
                "WINEESYNC": "1",
            }
            result = subprocess.run(
                [str(proxy_script)],
                env=caller_env,
                capture_output=True,
                text=True,
                check=True,
            )
            child_env = json.loads(result.stdout)
            assert child_env.get("PROTON_NO_NTSYNC") == "1"
            assert child_env.get("WINEFSYNC") == "1"
            assert child_env.get("WINE_DISABLE_FAST_SYNC") == "1"
            assert "WINENTSYNC" not in child_env
            assert "PROTON_USE_NTSYNC" not in child_env
            assert "WINEESYNC" not in child_env
        finally:
            _stop_proc(server)

    def test_bwrap_passes_unset_sync_vars_to_launch_client(self, tmp_path):
        """
        When using bwrap, wine_launch.sh passes --pass-env for both set and
        unset wineserver sync variables so steam-runtime-launch-client clears
        stale values inherited by bwrap-launcher.
        """
        prefix = tmp_path / "pfx"
        prefix.mkdir()
        proxy_script, proton_bin = _create_wine_proxy(tmp_path)

        runtime_dir = tmp_path / "SteamLinuxRuntime_4"
        launch_client = (
            runtime_dir
            / "pressure-vessel"
            / "bin"
            / "steam-runtime-launch-client"
        )
        launch_client.parent.mkdir(parents=True)
        dump_code = (
            "import json, os, sys; "
            'print(json.dumps({"argv": sys.argv[1:], '
            '"env": dict(os.environ)}))'
        )
        _make_executable(
            launch_client,
            f"#!/bin/bash\n{sys.executable} -c '{dump_code}' \"$@\"\n",
        )

        server_env = {
            "PATH": SYSTEM_PATH,
            "WINEPREFIX": str(prefix),
            "WINENTSYNC": "1",
        }
        server = _spawn_fake_wineserver(tmp_path, server_env)
        try:
            caller_env = {
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(prefix),
                "PROTON_BIN_PATH": str(proton_bin),
                "STEAM_RUNTIME_PATH": str(runtime_dir),
                "STEAM_APPID": "1623730",
                "PROTONTRICKS_SESSION_ID": "test123",
                "PROTONTRICKS_STEAM_RUNTIME": "bwrap",
                "PROTONTRICKS_LOG_LEVEL": "INFO",
                "WINEFSYNC": "1",
                "PROTON_NO_NTSYNC": "1",
            }
            result = subprocess.run(
                [str(proxy_script), "app.exe"],
                env=caller_env,
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(result.stdout)
            argv = payload["argv"]
            env = payload["env"]

            assert env.get("WINENTSYNC") == "1"
            assert "WINEFSYNC" not in env
            assert "PROTON_NO_NTSYNC" not in env

            passed_vars = [
                argv[i + 1]
                for i in range(len(argv) - 1)
                if argv[i] == "--pass-env"
            ]
            assert "WINENTSYNC" in passed_vars
            assert "WINEFSYNC" in passed_vars
            assert "PROTON_NO_NTSYNC" in passed_vars
        finally:
            _stop_proc(server)

    def test_wineprefix_no_substring_collision(self, tmp_path):
        """
        A wineserver running for /tmp/.../pfx2 must not falsely match
        WINEPREFIX=/tmp/.../pfx.
        """
        prefix = tmp_path / "pfx"
        prefix2 = tmp_path / "pfx2"
        prefix.mkdir()
        prefix2.mkdir()
        proxy_script, proton_bin = _create_wine_proxy(tmp_path)

        server_env = {
            "PATH": SYSTEM_PATH,
            "WINEPREFIX": str(prefix2),
            "WINENTSYNC": "1",
            "WINEFSYNC": "0",
            "WINEESYNC": "0",
        }
        server = _spawn_fake_wineserver(tmp_path, server_env)
        try:
            caller_env = {
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(prefix),
                "PROTON_BIN_PATH": str(proton_bin),
                "PROTONTRICKS_STEAM_RUNTIME": "off",
                "PROTONTRICKS_LOG_LEVEL": "INFO",
            }
            result = subprocess.run(
                [str(proxy_script)],
                env=caller_env,
                capture_output=True,
                text=True,
                check=True,
            )
            child_env = json.loads(result.stdout)
            # Must not copy from pfx2; defaults should be applied instead
            assert child_env.get("WINEFSYNC") == "1"
            assert child_env.get("WINEESYNC") == "1"
            assert "WINENTSYNC" not in child_env
        finally:
            _stop_proc(server)

    def test_wineprefix_regex_metacharacters_and_trailing_slash(
        self, tmp_path
    ):
        """
        Paths with regex metacharacters (+, ., [, ]) and trailing slashes
        must match literally without regex interpretation.
        """
        decoy_prefix = tmp_path / "game+1X0[test]" / "pfx"
        real_prefix = tmp_path / "game+1.0[test]" / "pfx"
        other_prefix = tmp_path / "game+1.0[other]" / "pfx"
        decoy_prefix.mkdir(parents=True)
        real_prefix.mkdir(parents=True)
        other_prefix.mkdir(parents=True)
        proxy_script, proton_bin = _create_wine_proxy(tmp_path)

        decoy_dir = tmp_path / "decoy_srv"
        real_dir = tmp_path / "real_srv"
        decoy_dir.mkdir()
        real_dir.mkdir()

        decoy_server = _spawn_fake_wineserver(
            decoy_dir,
            {
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(decoy_prefix),
                "WINENTSYNC": "0",
                "WINEFSYNC": "0",
                "WINEESYNC": "0",
            },
        )
        real_server = _spawn_fake_wineserver(
            real_dir,
            {
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(real_prefix),
                "WINENTSYNC": "1",
                "WINEFSYNC": "0",
                "WINEESYNC": "1",
            },
        )
        try:
            # Match real_prefix even with a trailing slash in caller WINEPREFIX
            result = subprocess.run(
                [str(proxy_script)],
                env={
                    "PATH": SYSTEM_PATH,
                    "WINEPREFIX": f"{real_prefix}/",
                    "PROTON_BIN_PATH": str(proton_bin),
                    "PROTONTRICKS_STEAM_RUNTIME": "off",
                    "PROTONTRICKS_LOG_LEVEL": "INFO",
                },
                capture_output=True,
                text=True,
                check=True,
            )
            child_env = json.loads(result.stdout)
            assert child_env.get("WINENTSYNC") == "1"
            assert child_env.get("WINEFSYNC") == "0"
            assert child_env.get("WINEESYNC") == "1"

            # Unrelated prefix with similar chars must not match either server
            result_other = subprocess.run(
                [str(proxy_script)],
                env={
                    "PATH": SYSTEM_PATH,
                    "WINEPREFIX": str(other_prefix),
                    "PROTON_BIN_PATH": str(proton_bin),
                    "PROTONTRICKS_STEAM_RUNTIME": "off",
                    "PROTONTRICKS_LOG_LEVEL": "INFO",
                },
                capture_output=True,
                text=True,
                check=True,
            )
            other_env = json.loads(result_other.stdout)
            assert other_env.get("WINEFSYNC") == "1"
            assert other_env.get("WINEESYNC") == "1"
            assert "WINENTSYNC" not in other_env
        finally:
            _stop_proc(real_server)
            _stop_proc(decoy_server)

    def test_proton_use_ntsync_sets_winentsync_when_no_wineserver(
        self, tmp_path
    ):
        prefix = tmp_path / "pfx_fresh"
        prefix.mkdir()
        proxy_script, proton_bin = _create_wine_proxy(tmp_path)

        result = subprocess.run(
            [str(proxy_script)],
            env={
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(prefix),
                "PROTON_BIN_PATH": str(proton_bin),
                "PROTONTRICKS_STEAM_RUNTIME": "off",
                "PROTONTRICKS_LOG_LEVEL": "INFO",
                "PROTON_USE_NTSYNC": "1",
            },
            capture_output=True,
            text=True,
            check=True,
        )
        child_env = json.loads(result.stdout)
        assert child_env.get("WINENTSYNC") == "1"

        # PROTON_NO_NTSYNC=1 suppresses default WINENTSYNC=1
        result_no = subprocess.run(
            [str(proxy_script)],
            env={
                "PATH": SYSTEM_PATH,
                "WINEPREFIX": str(prefix),
                "PROTON_BIN_PATH": str(proton_bin),
                "PROTONTRICKS_STEAM_RUNTIME": "off",
                "PROTONTRICKS_LOG_LEVEL": "INFO",
                "PROTON_USE_NTSYNC": "1",
                "PROTON_NO_NTSYNC": "1",
            },
            capture_output=True,
            text=True,
            check=True,
        )
        child_env_no = json.loads(result_no.stdout)
        assert "WINENTSYNC" not in child_env_no


class TestBwrapLauncherScript:
    def _run_bwrap_launcher(
        self, base_dir, proton_path, wineprefix, runtime_path, app_path
    ):
        launcher = base_dir / "bwrap-launcher"
        _make_executable(launcher, BWRAP_LAUNCHER_SH_SCRIPT)

        fake_run = runtime_path / "run"
        dump_argv = "import json, sys; print(json.dumps(sys.argv[1:]))"
        _make_executable(
            fake_run,
            f"#!/bin/bash\n{sys.executable} -c '{dump_argv}' \"$@\"\n",
        )

        result = subprocess.run(
            [str(launcher), "3"],
            env={
                "PATH": SYSTEM_PATH,
                "PROTON_PATH": str(proton_path),
                "WINEPREFIX": str(wineprefix),
                "STEAM_RUNTIME_PATH": str(runtime_path),
                "STEAM_APP_PATH": str(app_path),
                "STEAM_APPID": "1623730",
                "PROTONTRICKS_SESSION_ID": "test123",
                "PROTONTRICKS_TEMP_PATH": str(base_dir),
                "PROTONTRICKS_LOG_LEVEL": "INFO",
            },
            capture_output=True,
            text=True,
            check=True,
        )
        argv = json.loads(result.stdout)
        return [
            argv[i + 1]
            for i in range(len(argv) - 1)
            if argv[i] == "--filesystem"
        ]

    def test_no_prefix_collision_for_additional_mounts(self):
        """
        A mount of /var/tmp/.../pfx must not suppress mounting
        /var/tmp/.../pfx2.
        """
        with tempfile.TemporaryDirectory(
            dir="/var/tmp", prefix="pt-bwrap-"
        ) as tmp:
            base = Path(tmp)
            proton_dir = base / "pfx"
            prefix_dir = base / "pfx2"
            runtime_dir = base / "runtime"
            app_dir = base / "runtime_extra"
            for d in (proton_dir, prefix_dir, runtime_dir, app_dir):
                d.mkdir()

            mounts = self._run_bwrap_launcher(
                base, proton_dir, prefix_dir, runtime_dir, app_dir
            )
            assert str(proton_dir) in mounts
            assert str(prefix_dir) in mounts
            assert str(runtime_dir) in mounts
            assert str(app_dir) in mounts

    def test_regex_and_glob_metacharacters_in_mount_paths(self):
        """
        Mount deduplication must treat +, ., [, ], * literally:
        - .../game+1.0[test]/sub is covered by .../game+1.0[test]
        - .../game+1X0[test] is NOT covered by .../game+1.0[test]
        - .../same/ is deduplicated with .../same
        """
        with tempfile.TemporaryDirectory(
            dir="/var/tmp", prefix="pt-bwrap-"
        ) as tmp:
            base = Path(tmp)
            proton_dir = base / "game+1.0[test]"
            sub_app_dir = proton_dir / "sub"
            dot_collision_dir = base / "game+1X0[test]"
            runtime_dir = base / "slr4"
            for d in (proton_dir, sub_app_dir, dot_collision_dir, runtime_dir):
                d.mkdir()

            mounts = self._run_bwrap_launcher(
                base,
                f"{proton_dir}/",
                dot_collision_dir,
                runtime_dir,
                sub_app_dir,
            )
            assert str(proton_dir) in mounts
            assert str(dot_collision_dir) in mounts
            assert str(runtime_dir) in mounts
            # sub_app_dir is already inside proton_dir, so do not duplicate
            assert str(sub_app_dir) not in mounts


class TestWineserverKeepaliveMatching:
    def test_proc_has_wineprefix_exact_and_safe(self, tmp_path):
        """
        Verify wineserver_keepalive.sh's proc_has_wineprefix matches exact
        normalized prefixes and rejects substring, regex, and multiline decoys.
        """
        # Extract function definitions up to the first top-level statement
        func_defs = WINESERVER_KEEPALIVE_SH_SCRIPT.split(
            'touch "$PROTONTRICKS_TEMP_PATH/keepalive"'
        )[0]
        helper = tmp_path / "keepalive_funcs.sh"
        helper.write_text(func_defs, encoding="utf-8")

        target = str(tmp_path / "game+1.0[test]" / "pfx")
        env_exact = tmp_path / "env_exact"
        env_exact.write_bytes(
            f"FOO=bar\0WINEPREFIX={target}/\0BAZ=1\0".encode()
        )
        env_substr = tmp_path / "env_substr"
        env_substr.write_bytes(f"WINEPREFIX={target}2\0".encode())
        env_multiline = tmp_path / "env_multiline"
        env_multiline.write_bytes(
            f"DECOY=hello\nWINEPREFIX={target}\0WINEPREFIX=/other\0".encode()
        )

        check_script = (
            f'source "{helper}"\n'
            f'norm=$(normalize_path "{target}")\n'
            f'proc_has_wineprefix "{env_exact}" "$norm"\n'
            f'! proc_has_wineprefix "{env_substr}" "$norm"\n'
            f'! proc_has_wineprefix "{env_multiline}" "$norm"\n'
        )
        result = subprocess.run(
            ["/bin/bash", "-e", "-c", check_script],
            env={"PATH": SYSTEM_PATH},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
