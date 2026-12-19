import os
import shutil
import time
from pathlib import Path

import pytest
import vdf

from protontricks.steam import (SteamApp, _get_steamapps_subdirs,
                                find_appid_proton_prefix,
                                find_steam_compat_tool_app,
                                find_steam_installations, find_steam_path,
                                get_custom_compat_tool_installations,
                                get_custom_windows_shortcuts, get_steam_apps,
                                get_steam_lib_paths, get_tool_appid,
                                iter_appinfo_sections)


class TestSteamApp:
    def test_steam_app_from_appmanifest(self, steam_app_factory, steam_dir):
        """
        Create a SteamApp from an appmanifest file
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"

        steam_app = SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[steam_dir / "steam" / "steamapps"]
        )

        assert steam_app.name == "Fake game"
        assert steam_app.appid == 10
        assert not steam_app.icon_path

    def test_steam_app_from_appmanifest_and_steam_path(
            self, steam_app_factory, steam_dir):
        """
        Create a SteamApp from an appmanifest file and Steam path
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"

        steam_app = SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[steam_dir / "steam" / "steamapps"],
            steam_path=steam_dir
        )

        assert steam_app.name == "Fake game"
        assert steam_app.appid == 10

    @pytest.mark.parametrize(
        "content",
        [
            b"",  # Empty VDF is ignored
            b"corrupted",  # Can't be parsed as VDF
            bytes([255]),  # Can't be decoded as Unicode
        ]
    )
    def test_steam_app_from_appmanifest_invalid(
            self, steam_app_factory, content):
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"
        appmanifest_path.write_bytes(content)

        # Invalid appmanifest file is ignored
        assert not SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[]
        )

    def test_steam_app_from_appmanifest_empty(self, steam_app_factory):
        """
        Try to deserialize an empty appmanifest and check that no SteamApp
        is returned
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"
        appmanifest_path.write_text("")

        # Empty appmanifest file is ignored
        assert not SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[]
        )

    @pytest.mark.parametrize(
        "content",
        [
            b"",  # Empty VDF is ignored
            b"corrupted",  # Can't be parsed as VDF
        ]
    )
    def test_steam_app_from_appmanifest_corrupted_toolmanifest(
            self, steam_runtime_soldier, proton_factory, caplog, content):
        """
        Test trying to a SteamApp manifest from an incomplete
        Proton installation with an empty or corrupted toolmanifest.vdf file
        """
        proton_app = proton_factory(
            name="Proton 5.13", appid=10, compat_tool_name="proton_513",
            required_tool_app=steam_runtime_soldier
        )
        # Empty the "toolmanifest.vdf" file
        (proton_app.install_path / "toolmanifest.vdf").write_bytes(content)

        assert not SteamApp.from_appmanifest(
            path=proton_app.install_path.parent.parent / "appmanifest_10.acf",
            steam_lib_paths=[]
        )

        assert len(caplog.records) == 1
        record = caplog.records[0]

        assert "Tool manifest for Proton 5.13 is empty" in record.message

    def test_steam_app_from_appmanifest_permission_denied(
            self, steam_app_factory, caplog, monkeypatch):
        """
        Test trying to read a SteamApp manifest that the user doesn't
        have read permission for
        """
        def _mock_read_text(self, encoding=None):
            """
            Mock `pathlib.Path.read_text` that mimics a failure due to
            insufficient permissions
            """
            raise PermissionError("Permission denied")

        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"

        monkeypatch.setattr(
            "pathlib.Path.read_text", _mock_read_text
        )

        assert not SteamApp.from_appmanifest(
            path=appmanifest_path, steam_lib_paths=[]
        )

        record = caplog.records[-1]
        assert record.getMessage() == (
            f"Skipping appmanifest {appmanifest_path} due "
            "to insufficient permissions"
        )

    def test_steam_app_proton_dist_path(self, default_proton):
        """
        Check that correct path to Proton binarires and libraries is found
        using the `SteamApp.proton_dist_path` property
        """
        # 'dist' exists and is found correctly
        assert str(default_proton.proton_dist_path).endswith(
            "Proton 4.20/dist"
        )

        # Create a copy named 'files'. This will be favored over 'dist'.
        shutil.copytree(
            str(default_proton.install_path / "dist"),
            str(default_proton.install_path / "files")
        )
        assert str(default_proton.proton_dist_path).endswith(
            "Proton 4.20/files"
        )

        # If neither exists, None is returned
        shutil.rmtree(str(default_proton.install_path / "dist"))
        shutil.rmtree(str(default_proton.install_path / "files"))
        assert default_proton.proton_dist_path is None

    def test_steam_app_proton_bin_path(self, default_proton):
        """
        Check that the correct directory containing Proton's Wine executables
        is found using the `SteamApp.proton_bin_path` property
        """
        dist_path = default_proton.proton_dist_path

        # 'bin' exists and is found correctly
        assert default_proton.proton_bin_path == dist_path / "bin"

        # ARM64 Proton ships 'bin-arm64' instead, which is favored over 'bin'
        (dist_path / "bin-arm64").mkdir()
        (dist_path / "bin-arm64" / "wine").touch()
        assert default_proton.proton_bin_path == dist_path / "bin-arm64"

        # Official Valve ARM64 builds ship 'bin-arm64' only
        shutil.rmtree(str(dist_path / "bin"))
        assert default_proton.proton_bin_path == dist_path / "bin-arm64"

        # If neither exists, None is returned
        shutil.rmtree(str(dist_path / "bin-arm64"))
        assert default_proton.proton_bin_path is None

    def test_steam_app_userconfig_name(self, steam_app_factory):
        """
        Try creating a SteamApp from an older version of the app manifest
        which contains the application name in a different field

        See GitHub issue #103 for details
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"
        data = vdf.loads(appmanifest_path.read_text())

        # Older installations store the name in `userconfig/name` instead
        del data["AppState"]["name"]
        data["AppState"]["userconfig"] = {
            "name": "Fake game"
        }

        appmanifest_path.write_text(vdf.dumps(data))

        app = SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[]
        )

        assert app.name == "Fake game"

    def test_steam_appmanifest_missing_installdir(self, steam_app_factory):
        """
        Ensure an appmanifest file containing a nearly empty `AppState` object
        is skipped

        Regression test for #465
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"

        # Write an incomplete appmanifest containing a nearly empty 'AppState'
        # object.
        appmanifest_path.write_text(
            vdf.dumps({
                "AppState": {"name": "Fake game", "appid": 10}
            })
        )

        assert SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[]
        ) is None

    def teststeam_appmanifest_stateflags_uninstalled(self, steam_app_factory):
        """"
        Ensure an appmanifest file with the "uninstalled" state flag set
        is skipped

        Regression test for #465
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"

        # Write an incomplete appmanifest containing a nearly empty 'AppState'
        # object. Steam client can sometimes generate these, apparently.
        appmanifest_path.write_text(
            vdf.dumps({"AppState": {"appid": 10, "stateflags": "1"}})
        )

        assert SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[]
        ) is None

    def test_steam_appmanifest_last_updated_empty(
            self, steam_app_factory, caplog):
        """
        Ensure an appmanifest file with the "lastupdated" field empty, or
        with a non-integer value is ignored with a warning

        Regression test for #509
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        appmanifest_path = \
            Path(steam_app.install_path).parent.parent / "appmanifest_10.acf"

        # Write an incomplete appmanifest containing a nearly empty 'AppState'
        # object. Steam client can sometimes generate these, apparently.
        appmanifest_path.write_text(
            vdf.dumps({
                "AppState": {
                    "name": "Fake game",
                    "installdir": "Fake game",
                    "appid": 10,
                    "lastupdated": ""
                }
            })
        )

        app = SteamApp.from_appmanifest(
            path=appmanifest_path,
            steam_lib_paths=[]
        )
        assert app.last_updated == 0

        assert any(
            record for record in caplog.records
            if "'last_updated' field had non-integer value" in str(record)
        )


def _manifest(appid, compat_tools):
    return {"appinfo": {"appid": appid, "extended": {
        "compat_tools": compat_tools
    }}}


class TestGetToolAppid:
    """
    Compatibility tools are declared across several Steam Play manifests.
    Valve ships ARM64 compatibility tools in a manifest of their own.
    """
    MAIN = _manifest(891390, {
        "proton_experimental": {
            "appid": 1493710, "aliases": "proton-experimental"
        },
        "proton_11": {"appid": 4628710, "aliases": "proton-stable"},
    })
    ARM64 = _manifest(3043620, {
        "proton-experimental-arm64": {
            "appid": 4427310, "aliases": "proton-experimental"
        },
        "proton_11-arm64": {
            "appid": 4628740, "aliases": "proton-stable-arm64,proton-stable"
        },
    })

    def test_tool_from_secondary_manifest(self):
        """
        An ARM64 compat tool is found even though it is declared in a
        manifest other than the main one
        """
        assert get_tool_appid(
            "proton-experimental-arm64", [self.MAIN, self.ARM64]
        ) == 4427310
        assert get_tool_appid(
            "proton_11-arm64", [self.MAIN, self.ARM64]
        ) == 4628740

    def test_ambiguous_alias_resolves_to_main_manifest(self):
        """
        'proton-stable' is an alias in both manifests, while
        'proton-stable-arm64' is an alias only in the ARM64 manifest
        """
        # Ambiguous alias resolves to the main manifest
        assert get_tool_appid(
            "proton-stable", [self.MAIN, self.ARM64]
        ) == 4628710
        # Unambiguous alias resolves to the ARM64 manifest
        assert get_tool_appid(
            "proton-stable-arm64", [self.MAIN, self.ARM64]
        ) == 4628740

    def test_exact_name_preferred_over_alias(self):
        """
        A tool's own name takes precedence over the same name used as an
        alias by a tool in an earlier manifest
        """
        main = _manifest(891390, {
            "some_tool": {"appid": 100, "aliases": "shared-name"}
        })
        other = _manifest(3043620, {
            "shared-name": {"appid": 200, "aliases": ""}
        })

        assert get_tool_appid("shared-name", [main, other]) == 200

    def test_main_manifest_unaffected(self):
        """
        Tool names in the main manifest keep resolving as before
        """
        for name in ("proton_experimental", "proton-experimental"):
            assert get_tool_appid(name, [self.MAIN, self.ARM64]) == 1493710

    def test_unknown_tool(self):
        assert get_tool_appid("does-not-exist", [self.MAIN, self.ARM64]) \
            is None


class TestFindSteamCompatToolApp:
    def test_find_steam_specific_app_proton(
            self, steam_app_factory, steam_dir, default_proton,
            proton_factory):
        """
        Set a specific Proton version for a game and check that it is
        detected correctly
        """
        custom_proton = proton_factory(
            name="Proton 6.66", appid=54440, compat_tool_name="proton_6_66"
        )
        steam_app_factory(
            name="Fake game", appid=10,
            compat_tool_name="proton_6_66")

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[default_proton, custom_proton],
            appid=10
        )

        # Proton 4.20 is the global default, but Proton 6.66 is the selected
        # version for this game
        assert proton_app.name == "Proton 6.66"

    @pytest.mark.usefixtures("arm64")
    def test_find_arm64_compat_tool(
            self, steam_app_factory, steam_dir, proton_factory):
        """
        Check that the compatibility tool with the '-arm64' suffix is
        preferred on ARM64
        """
        proton = proton_factory(
            name="Proton 11.0", appid=100, compat_tool_name="proton-stable"
        )
        arm64_proton = proton_factory(
            name="Proton 11.0 (ARM64)", appid=200,
            compat_tool_name="proton-stable-arm64"
        )
        steam_app_factory(
            name="Fake game", appid=10, compat_tool_name="proton-stable"
        )

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[proton, arm64_proton],
            appid=10
        )

        assert proton_app.name == "Proton 11.0 (ARM64)"

    @pytest.mark.usefixtures("arm64")
    def test_find_arm64_compat_tool_differing_name(
            self, steam_app_factory, steam_dir, proton_factory):
        """
        Check that the corresponding ARM64 compatibility tool is found even
        when its name is not derived from the configured name
        """
        proton = proton_factory(
            name="Proton Experimental", appid=100,
            compat_tool_name="proton_experimental",
            aliases=["proton-experimental"], is_default_proton=False
        )
        arm64_proton = proton_factory(
            name="Proton Experimental (ARM64)", appid=200,
            compat_tool_name="proton-experimental-arm64",
            aliases=["proton-experimental"], is_default_proton=False
        )
        steam_app_factory(
            name="Fake game", appid=10,
            compat_tool_name="proton_experimental"
        )

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[proton, arm64_proton],
            appid=10
        )

        assert proton_app.name == "Proton Experimental (ARM64)"

    @pytest.mark.usefixtures("arm64")
    def test_find_arm64_compat_tool_already_suffixed(
            self, steam_app_factory, steam_dir, proton_factory):
        """
        Check that a compatibility tool name that already has the '-arm64'
        suffix is resolved as-is
        """
        arm64_proton = proton_factory(
            name="Proton 11.0 (ARM64)", appid=200,
            compat_tool_name="proton-stable-arm64"
        )
        steam_app_factory(
            name="Fake game", appid=10,
            compat_tool_name="proton-stable-arm64"
        )

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[arm64_proton],
            appid=10
        )

        assert proton_app.name == "Proton 11.0 (ARM64)"

    @pytest.mark.usefixtures("arm64")
    def test_find_arm64_compat_tools_first(
            self, steam_app_factory, steam_dir, proton_factory,
            steam_config_path, caplog):
        """
        Ensure that all ARM64 compat tools are searched first
        before attempting any x86-64 compatibility tools
        """
        proton_arm64 = proton_factory(
            name="Proton 11.0 (ARM64)", appid=10,
            compat_tool_name="proton-stable-arm64"
        )
        proton_experimental = proton_factory(
            name="Proton Experimental", appid=20,
            compat_tool_name="proton-experimental"
        )

        steam_app = steam_app_factory(name="Fake game", appid=30)

        # Clear Steam configuration to remove any app Proton selections
        steam_config_path.write_text("{}")

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[proton_experimental, proton_arm64],
            # Non-existent Proton app to force
            appid=30
        )

        # 'Experimental or stable Proton' fallback was used
        assert next(
            record for record in caplog.records
            if "Using Proton Experimental or stable Proton" in record.message
        )

        assert proton_app.name == "Proton 11.0 (ARM64)"

    def test_find_compat_tool_not_arm64(
            self, steam_app_factory, steam_dir, proton_factory):
        """
        Check that the '-arm64' suffix is not used outside of ARM64
        """
        proton = proton_factory(
            name="Proton 11.0", appid=100, compat_tool_name="proton-stable"
        )
        arm64_proton = proton_factory(
            name="Proton 11.0 (ARM64)", appid=200,
            compat_tool_name="proton-stable-arm64"
        )
        steam_app_factory(
            name="Fake game", appid=10, compat_tool_name="proton-stable"
        )

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[proton, arm64_proton],
            appid=10
        )

        assert proton_app.name == "Proton 11.0"

    @pytest.mark.usefixtures("info_logging")
    def test_find_legacy_tool_mapping_global(
            self, steam_dir, steam_config_path, proton_factory,
            steam_app_factory):
        """
        Check that legacy tool mappings are detected
        """
        custom_proton_a = proton_factory(
            name="Proton A", compat_tool_name="proton_a", appid=123
        )
        custom_proton_b = proton_factory(
            name="Proton B", compat_tool_name="proton_b", appid=321
        )

        # Set Proton A as the game specific Proton, and B as the global default
        steam_config_path.write_text(
            vdf.dumps({
                "InstallConfigStore": {
                    "Software": {
                        "Valve": {
                            "Steam": {
                                "ToolMapping": {
                                    "0": {
                                        "name": "proton_b"
                                    },
                                    "10": {
                                        "name": "proton_a"
                                    }
                                }
                            }
                        }
                    }
                }
            })
        )

        # Game specific Proton detected correctly
        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[custom_proton_a, custom_proton_b],
            appid=10
        )
        assert proton_app.name == "Proton A"

        # Global Proton detected correctly
        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[custom_proton_a, custom_proton_b]
        )
        assert proton_app.name == "Proton B"

    @pytest.mark.usefixtures("info_logging")
    @pytest.mark.parametrize("device", ["steam_deck", "steam_frame"])
    def test_find_device_specific_profile(
            self, request, steam_app_factory, proton_factory, appinfo_factory,
            default_proton, steam_config_path, steam_dir, device):
        """
        Create a device-specific compatibility profile for a game and ensure
        that it is used if `config.vdf` doesn't contain any configuration
        """
        custom_proton = proton_factory(
            name="Proton 7.77", compat_tool_name="proton_7_77", appid=777
        )

        steam_app_factory(name="Fake game", appid=10)

        if device == "steam_deck":
            request.getfixturevalue("steam_deck")
        elif device == "steam_frame":
            request.getfixturevalue("steam_frame")

        # Add device-specific compatibility profile
        appinfo_factory(
            appid=10,
            appinfo={
                "common": {
                    f"{device}_compatibility": {
                        "configuration": {
                            "recommended_runtime": "proton_7_77"
                        }
                    }
                }
            }
        )

        # Remove the tool mappings from 'config.vdf' to ensure it won't be used
        steam_config_path.write_text(
            vdf.dumps({
                "InstallConfigStore": {
                    "Software": {
                        "Valve": {
                            "Steam": {}
                        }
                    }
                }
            })
        )

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[default_proton, custom_proton],
            appid=10
        )

        assert proton_app.name == "Proton 7.77"

    @pytest.mark.usefixtures("info_logging")
    @pytest.mark.parametrize(
        "alias,name",
        [
            ("proton-stable", "Proton 9.0"),
            ("proton-experimental", "Proton Experimental")
        ]
    )
    def test_find_steam_default_proton(
            self, steam_app_factory, steam_dir, proton_factory,
            steam_config_path, caplog, alias, name):
        """
        Ensure the function returns the Proton Experimental or stable version
        of Proton if no other configuration is available
        """
        proton_app = proton_factory(
            name=name, appid=20, compat_tool_name="proton-installation",
            aliases=[alias]
        )
        steam_app_factory(name="Fake game", appid=10)

        # Clear the 'config.vdf' and remove any tool mappings, emulating
        # a situation in which the user has only installed games but hasn't
        # touched any Steam Play settings
        steam_config_path.write_text(
            vdf.dumps({
                "InstallConfigStore": {
                    "Software": {
                        "Valve": {
                            "Steam": {}
                        }
                    }
                }
            })
        )

        found_proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[proton_app],
            appid=10
        )

        assert found_proton_app.name == proton_app.name

        assert any(
            record for record in caplog.records
            if "Using Proton Experimental or stable Proton as fallback"
            in record.message
        )

    @pytest.mark.usefixtures("info_logging")
    def test_find_steam_steamplay_manifest_app_mapping(
            self, steam_app_factory, steam_dir, proton_factory,
            appinfo_app_mapping_factory, steam_config_path, caplog):
        """
        Ensure the function returns the Proton version defined in the
        Steam Play manifest if one is defined
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)
        proton_app = proton_factory(
            name="Test Proton", appid=123450, compat_tool_name="test-proton"
        )

        appinfo_app_mapping_factory(
            steam_app=steam_app, compat_tool_name="test-proton"
        )

        steam_config_path.write_text(
            vdf.dumps({
                "InstallConfigStore": {
                    "Software": {
                        "Valve": {
                            "Steam": {}
                        }
                    }
                }
            })
        )

        proton_app = find_steam_compat_tool_app(
            steam_path=steam_dir,
            steam_apps=[steam_app, proton_app],
            appid=10
        )

        assert proton_app.appid == 123450

        assert any(
            record for record in caplog.records
            if "App has default compatibility tool mapping in the Steam Play"
            in record.message
        )


class TestFindLibraryPaths:
    @pytest.mark.parametrize(
        "new_struct", [False, True], ids=["old struct", "new struct"]
    )
    def test_get_steam_lib_paths(
            self, steam_dir, steam_library_factory, new_struct):
        """
        Find the Steam library folders generated with either the old or new
        structure.
        Older Steam releases only use a field value containing the path
        to the library, while newer releases store a dict with additional
        information besides the library path.
        """
        library_a = steam_library_factory(
            "TestLibrary_A", new_struct=new_struct
        )
        library_b = steam_library_factory(
            "TestLibrary_B", new_struct=new_struct
        )

        lib_paths = get_steam_lib_paths(steam_dir)
        lib_paths.sort(key=lambda path: str(path))

        assert len(lib_paths) == 3
        assert str(lib_paths[0]) == str(steam_dir)
        assert str(lib_paths[1]) == str(library_a)
        assert str(lib_paths[2]) == str(library_b)

    def test_get_steam_lib_paths_corrupted_libraryfolders(
            self, steam_dir, steam_library_factory):
        """
        Try to find the Steam library folders and ensure a corrupted
        libraryfolders.vdf causes an exception to be raised
        """
        steam_library_factory("TestLibrary")

        (steam_dir / "steamapps" / "libraryfolders.vdf").write_text(
            "Corrupted"
        )

        with pytest.raises(ValueError) as exc:
            get_steam_lib_paths(steam_dir)

        assert "Library folder configuration file" in str(exc.value)

    def test_get_steam_lib_paths_duplicate_paths(
            self, steam_dir, steam_library_factory):
        """
        Retrive Steam library folders and ensure duplicate paths (eg.
        an existing path OR a symlink that resolves to an existing path)
        are removed from the returned list.

        Regression test for #118
        """
        library_dir = steam_library_factory("TestLibrary_A")

        # Create a symlink from TestLibrary_B to TestLibrary_A
        (library_dir.parent / "TestLibrary_B").symlink_to(library_dir)

        # Add the duplicate library folder
        vdf_data = vdf.loads(
            (steam_dir / "steamapps" / "libraryfolders.vdf").read_text()
        )
        vdf_data["LibraryFolders"]["2"] = str(
            library_dir.parent / "TestLibrary_B"
        )
        (steam_dir / "steamapps" / "libraryfolders.vdf").write_text(
            vdf.dumps(vdf_data)
        )

        library_paths = get_steam_lib_paths(steam_dir)

        # Only two paths should be returned
        assert len(library_paths) == 2
        assert steam_dir in library_paths
        assert library_dir in library_paths

    def test_get_steam_lib_paths_adjust_flatpak_steam_path(
            self, steam_dir, steam_library_factory, home_dir):
        """
        Retrieve Steam library folders and ensure that the
        "~/.local/share/Steam" path is adjusted in the library folder
        configuration file if Steam is installed using Flatpak.

        Regression test for flathub/com.github.Matoking.protontricks#10
        """
        flatpak_steam_dir = \
            home_dir / ".var/app/com.valvesoftware.Steam/.local/share/Steam"
        flatpak_steam_dir.mkdir(parents=True)
        steam_dir.rename(str(flatpak_steam_dir))
        shutil.rmtree(str(home_dir / ".local"))

        libraryfolders_data = {
            "libraryfolders": {
                "0": {
                    "path": str(home_dir / ".local/share/Steam")
                }
            }
        }
        (flatpak_steam_dir / "steamapps/libraryfolders.vdf").write_text(
            vdf.dumps(libraryfolders_data), "utf-8"
        )

        library_paths = get_steam_lib_paths(
            home_dir / ".var/app/com.valvesoftware.Steam/.local/share/Steam"
        )
        # The only library folder should point under "~/.var/app", even if the
        # path in the configuration file is "~/.local/share/Steam".
        # This needs to be done to adjust for the different path in the
        # Steam Flatpak sandbox.
        assert len(library_paths) == 1
        assert str(library_paths[0]) == str(flatpak_steam_dir)

    def test_get_steam_lib_paths_multiple_case_insensitive_matches(
            self, steam_dir, steam_library_factory, home_dir, caplog):
        """
        Retrieve Steam library folders ensuring that when multiple
        case-insensitive matches are found for one configured path, the first
        path with 'steamapps' directory inside it is picked and a warning
        is printed
        """
        library_dir = steam_library_factory("TestLibrary")
        shutil.copytree(library_dir, library_dir.parent / "TESTLIBRARY")
        shutil.copytree(library_dir, library_dir.parent / "testlibrary")

        # Add 'steamapps' subdir to 'TESTLIBRARY' to ensure it's prioritized
        expected_path = library_dir.parent / "TESTLIBRARY"
        (expected_path / "steamapps").mkdir()

        lib_paths = get_steam_lib_paths(steam_dir)

        assert expected_path in lib_paths
        assert library_dir not in lib_paths

        assert any(
            record for record in caplog.records
            if record.levelname == "WARNING"
            and f"Multiple Steam library folders with name {library_dir}"
            in record.getMessage()
        )

    def test_get_steam_lib_paths_renamed_library(
            self, steam_dir, steam_library_factory, home_dir, caplog):
        """
        Retrieve Steam library folders ensuring that a renamed library path
        can be found if it still matches the old path case-insensitively

        Regression test for #433
        """
        library_dir = steam_library_factory("one/two/three/TestLibrary")

        # Rename to 'ONE/two/THREE/TestLibrary'
        library_dir.parent.rename(library_dir.parent.parent / "THREE")
        library_dir.parent.parent.parent.rename(
            library_dir.parent.parent.parent.parent / "ONE"
        )

        new_library_dir = \
            library_dir.parent.parent.parent.parent / "ONE/two/THREE/TestLibrary"

        lib_paths = get_steam_lib_paths(steam_dir)

        assert library_dir not in lib_paths
        assert new_library_dir in lib_paths

        assert any(
            record for record in caplog.records
            if record.levelname == "WARNING"
            and f"Steam library path {library_dir} in configuration"
            in record.getMessage()
        )

    def test_get_steam_lib_paths_missing_library_parent(
            self, steam_dir, steam_library_factory, home_dir, caplog):
        """
        Retrieve Steam library folders ensuring that a missing parent directory
        prints a warning

        Regression test for #436
        """
        library_dir_a = steam_library_factory("Fake_SSD_A/TestLibrary")
        library_dir_b = steam_library_factory("Fake_SSD_B/TestLibrary")
        library_dir_c = steam_library_factory("Fake_SSD_C/TestLibrary")

        shutil.rmtree(library_dir_b.parent)

        lib_paths = get_steam_lib_paths(steam_dir)

        assert library_dir_a in lib_paths
        assert library_dir_b in lib_paths
        assert library_dir_c in lib_paths

        assert any(
            record for record in caplog.records
            if record.levelname == "WARNING"
            and (
                f"Steam library folder "
                f"{library_dir_b} in Steam configuration does not exist"
                in record.getMessage()
            )
        )


class TestFindAppidProtonPrefix:
    def test_find_appid_proton_prefix_steamapps_case(
            self, steam_app_factory, steam_dir, default_proton,
            steam_library_factory):
        """
        Find the proton prefix directory for a game located inside
        a "SteamApps" directory instead of the default "steamapps".

        Regression test for #33.
        """
        library_dir = steam_library_factory("TestLibrary")
        steam_app_factory(name="Test game", appid=10, library_dir=library_dir)

        os.rename(
            str(library_dir / "steamapps"),
            str(library_dir / "SteamApps")
        )

        path = find_appid_proton_prefix(
            appid=10, steam_lib_paths=[steam_dir, library_dir]
        )

        assert path == \
            library_dir / "SteamApps" / "compatdata" / "10" / "pfx"

    def test_find_appid_proton_prefix_latest_compatdata(
            self, steam_app_factory, steam_library_factory):
        """
        Find the correct Proton prefix directory for a game that has
        three compatdata directories, two of which are old.
        """
        library_dir_a = steam_library_factory("TestLibraryA")
        library_dir_b = steam_library_factory("TestLibraryB")
        library_dir_c = steam_library_factory("TestLibraryC")
        steam_app_factory(
            name="Test game", appid=10, library_dir=library_dir_a
        )

        shutil.copytree(
            str(library_dir_a / "steamapps" / "compatdata"),
            str(library_dir_b / "steamapps" / "compatdata"),
        )
        shutil.copytree(
            str(library_dir_a / "steamapps" / "compatdata"),
            str(library_dir_c / "steamapps" / "compatdata")
        )

        # Give the copy in library B the most recent modification timestamp
        os.utime(
            str(library_dir_a / "steamapps" / "compatdata" / "10" / "pfx.lock"),
            (time.time() - 100, time.time() - 100)
        )
        os.utime(
            str(library_dir_b / "steamapps" / "compatdata" / "10" / "pfx.lock"),
            (time.time() - 25, time.time() - 25)
        )
        os.utime(
            str(library_dir_c / "steamapps" / "compatdata" / "10" / "pfx.lock"),
            (time.time() - 50, time.time() - 50)
        )

        path = find_appid_proton_prefix(
            appid=10,
            steam_lib_paths=[library_dir_a, library_dir_b, library_dir_c]
        )
        assert \
            path == library_dir_b / "steamapps" / "compatdata" / "10" / "pfx"


class TestFindSteamPath:
    def test_find_steam_path_env(
            self, steam_dir, steam_root, tmp_path, monkeypatch):
        """
        Ensure the Steam directory is found when using STEAM_DIR env var
        and when both runtime and steamapps directories exist inside
        the path
        """
        custom_path = tmp_path / "custom_steam"
        custom_path.mkdir()

        monkeypatch.setenv("STEAM_DIR", str(custom_path))

        os.rename(
            str(steam_dir / "steamapps"),
            str(custom_path / "steamapps")
        )

        # The path isn't valid yet
        assert find_steam_path() == (None, None)

        os.rename(
            str(steam_root / "ubuntu12_32"),
            str(custom_path / "ubuntu12_32")
        )
        steam_paths = find_steam_path()
        assert str(steam_paths[0]) == str(custom_path)
        assert str(steam_paths[1]) == str(custom_path)

    @pytest.mark.parametrize(
        "new_path",
        [
            ".var/app/com.valvesoftware.Steam/.local/share/Steam",
            "snap/steam/common/.local/share/Steam"
        ]
    )
    def test_find_steam_path_non_native(
            self, steam_dir, steam_root, home_dir, new_path):
        """
        Ensure that `steam_path` and `steam_root` both point to the Flatpak/Snap
        installation of Steam if either installation is found.

        Regression test for flathub/com.github.Matoking.protontricks#10
        """
        # Copy the existing Steam directory
        steam_non_native_dir = home_dir / new_path
        steam_non_native_dir.parent.mkdir(parents=True)
        shutil.copytree(steam_dir, steam_non_native_dir)

        steam_installations = find_steam_installations()
        steam_path, steam_root = next(
            (steam_path, steam_root) for (steam_path, steam_root) in
            steam_installations
            if str(steam_path) == str(steam_non_native_dir)
        )

        # Since Steam Flatpak installation was found, both of its paths
        # should point to the same installation directory
        assert str(steam_path) == str(steam_non_native_dir)
        assert str(steam_root) == str(steam_non_native_dir)

    def test_find_steam_path_multiple_install_warning(
            self, steam_dir, steam_root, home_dir, caplog):
        """
        Ensure that warning is printed if multiple Steam directories are found,
        instructing the user to select the correct one as necessary.
        """
        steam_flatpak_dir = (
            home_dir / ".var" / "app" / "com.valvesoftware.Steam" / ".local"
            / "share" / "Steam"
        )
        steam_flatpak_dir.parent.mkdir(parents=True)
        shutil.copytree(steam_dir, steam_flatpak_dir)

        find_steam_path()

        assert "Found multiple Steam directories" in caplog.records[2].message
        assert "STEAM_DIR=<path>" in caplog.records[3].message
        assert "The following Steam directories were found" \
            in caplog.records[4].message
        assert str(steam_dir) in caplog.records[5].message
        assert str(steam_flatpak_dir) in caplog.records[6].message


class TestGetSteamApps:
    def test_get_steam_apps_custom_proton(
            self, default_proton, custom_proton_factory, steam_dir,
            steam_root):
        """
        Create a custom Proton installation and ensure
        'get_steam_apps' can find it
        """
        custom_proton = custom_proton_factory(name="Custom Proton")

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )

        assert len(steam_apps) == 2

        found_custom_proton = next(
            app for app in steam_apps
            if app.name == "Custom Proton"
        )
        assert str(found_custom_proton.install_path) == \
            str(custom_proton.install_path)

    def test_get_steam_apps_custom_proton_empty_toolmanifest(
            self, custom_proton_factory, steam_runtime_soldier,
            steam_dir, steam_root, caplog):
        """
        Create a custom Proton installation with an empty toolmanifest and
        ensure a warning is printed and the app is ignored
        """
        custom_proton = custom_proton_factory(name="Custom Proton")
        (custom_proton.install_path / "toolmanifest.vdf").write_text("")

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )

        # Custom Proton is skipped due to empty tool manifest
        assert not any(
            app for app in steam_apps if app.name == "Custom Proton"
        )

        assert len([
            record for record in caplog.records
            if record.levelname == "WARNING"
        ]) == 1

        record = next(
            record for record in caplog.records
            if record.levelname == "WARNING"
        )

        assert record.getMessage().startswith(
            "Tool manifest for Custom Proton is empty"
        )

    @pytest.mark.parametrize(
        "content,error",
        [
            (b"corrupted", " is corrupted. "),
            (b"", " is empty. "),  # Regression test for #241
            (b"\"incompatibilitytools\"\n{\n}", " is incomplete. ")
        ]
    )
    def test_get_steam_apps_custom_proton_corrupted_compatibilitytool(
            self, custom_proton_factory, steam_dir, steam_root, caplog,
            content, error):
        """
        Create a custom Proton installation with a corrupted
        compatibilitytool.vdf and ensure a warning is printed and the app
        is ignored
        """
        custom_proton = custom_proton_factory(name="Custom Proton")
        (custom_proton.install_path / "compatibilitytool.vdf").write_bytes(
            content
        )

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )

        # Custom Proton is skipped due to empty tool manifest
        assert not any(
            app for app in steam_apps if app.name == "Custom Proton"
        )

        assert len([
            record for record in caplog.records
            if record.levelname == "WARNING"
        ]) == 1

        record = next(
            record for record in caplog.records
            if record.levelname == "WARNING"
        )

        assert error in record.getMessage()

    def test_get_steam_apps_in_library_folder(
            self, default_proton, steam_library_factory, steam_app_factory,
            steam_dir, steam_root):
        """
        Create two games, one installed in the Steam installation directory
        and another in a Steam library folder
        """
        library_dir = steam_library_factory(name="GameDrive")
        steam_app_factory(name="Fake game 1", appid=10)
        steam_app_factory(
            name="Fake game 2", appid=20, library_dir=library_dir)

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir, library_dir]
        )

        # Two games and the default Proton installation should be found
        assert len(steam_apps) == 3
        steam_app_a = next(app for app in steam_apps if app.appid == 10)
        steam_app_b = next(app for app in steam_apps if app.appid == 20)

        assert str(steam_app_a.install_path) == \
            str(steam_dir / "steamapps" / "common" / "Fake game 1")
        assert str(steam_app_b.install_path) == \
            str(library_dir / "steamapps" / "common" / "Fake game 2")

    def test_get_steam_apps_proton_precedence(
            self, custom_proton_factory, home_dir, steam_root, steam_dir,
            monkeypatch):
        """
        Create two Proton apps with the same name but located in
        different paths. Only one will be returned due to precedence
        in the directory paths
        """
        custom_compat_dir = home_dir / "CompatTools"

        monkeypatch.setenv(
            "STEAM_EXTRA_COMPAT_TOOLS_PATHS", str(custom_compat_dir)
        )

        proton_app_a = custom_proton_factory(
            name="Fake Proton", compat_tool_dir=custom_compat_dir
        )

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )
        assert len(steam_apps) == 1
        assert str(steam_apps[0].install_path) == \
            str(proton_app_a.install_path)

        # Create a Proton app with the same name in the default directory;
        # this will override the former Proton app we created
        proton_app_b = custom_proton_factory(name="Fake Proton")

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )
        assert len(steam_apps) == 1
        assert str(steam_apps[0].install_path) == \
            str(proton_app_b.install_path)

    def test_get_steam_apps_escape_chars(
            self, steam_app_factory, steam_library_factory,
            steam_root, steam_dir):
        """
        Create a Steam library directory with a name containing the
        character '[' and ensure it is found correctly.

        Regression test for https://github.com/Matoking/protontricks/issues/47
        """
        library_dir = steam_library_factory(name="[HDD-1] SteamLibrary")
        steam_app_factory(name="Test game", appid=10, library_dir=library_dir)

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir, library_dir]
        )

        assert len(steam_apps) == 1
        assert steam_apps[0].name == "Test game"
        assert str(steam_apps[0].install_path).startswith(str(library_dir))

    def test_get_steam_apps_steamapps_case_warning(
            self, steam_root, steam_dir, caplog):
        """
        Ensure a warning is logged if both 'steamapps' and 'SteamApps'
        directories exist at one of the Steam library directories
        """
        get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )

        # No log was created yet
        assert len([
            record for record in caplog.records
            if record.levelname == "WARNING"
        ]) == 0

        (steam_dir / "SteamApps").mkdir()

        get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )

        # Warning was logged due to two Steam app directories
        log = next(
            record for record in caplog.records
            if record.levelname == "WARNING"
        )
        assert f"directories were found at {steam_dir}" in log.getMessage()

    def test_get_steam_apps_steamapps_case_insensitive_fs(
            self, monkeypatch, steam_root, steam_dir, caplog):
        """
        Ensure that the "'steamapps' and 'SteamApps' both exist" warning
        is not printed if a case-insensitive file system is in use

        Regression test for https://github.com/Matoking/protontricks/issues/112
        """
        def _mock_is_dir(self):
            return self.name in ("steamapps", "SteamApps", "steam")

        # Mock the "existence" of both 'steamapps' and 'SteamApps' by
        # monkeypatching pathlib
        monkeypatch.setattr("pathlib.Path.is_dir", _mock_is_dir)

        get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir]
        )

        # No warning is printed
        assert len([
            record for record in caplog.records
            if record.levelname == "WARNING"
        ]) == 0

    def test_get_steam_apps_missing_library_folder(
            self, steam_library_factory, steam_dir, steam_root, caplog):
        """
        Create multiple Steam library folders, delete one of them and ensure
        a warning is printed.

        This can happen if Protontricks is executed inside a Flatpak sandbox
        without the necessary filesystem permissions.
        """
        library_dir_a = steam_library_factory(name="LibraryA")
        library_dir_b = steam_library_factory(name="LibraryB")

        # Delete library B
        shutil.rmtree(str(library_dir_b))

        get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[library_dir_a, library_dir_b]
        )

        warnings = [
            record for record in caplog.records
            if record.levelname == "WARNING"
        ]
        assert len(warnings) == 2

        warning = warnings[-1]
        assert f"{library_dir_b} not found." in warning.message

    def test_get_custom_compat_tool_installed_outside_steam(
            self, custom_proton_factory, steam_dir, steam_root, tmpdir):
        """
        Retrieve custom compatibility tool that has an `install_path`
        with an absolute path and `compatibilitytool.vdf` that is located
        as a lone file under `compatibilitytools.d`.

        Regression test for #455
        """
        proton_app = custom_proton_factory(name="External Proton")

        new_install_path = tmpdir / "external_proton"
        new_vdf_path = (
            steam_dir.parent
            / "root" / "compatibilitytools.d" / "external_proton.vdf"
        )

        # Delete default `compatibilitytool.vdf`
        (proton_app.install_path / "compatibilitytool.vdf").unlink()

        # Move Proton to a different location
        proton_app.install_path.rename(new_install_path)

        # Make the `install_path` in the VDF absolute to indicate that it's
        # installed outside Steam
        new_vdf_path.write_text(
            vdf.dumps({
                "compatibilitytools": {
                    "compat_tools": {
                        "External Proton": {
                            "install_path": str(new_install_path),
                            "display_name": "External Proton",
                            "from_oslist": "windows",
                            "to_oslist": "linux"
                        }
                    }
                }
            })
        )

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[]
        )

        # Ensure that the installation path points to the external directory
        assert len(steam_apps) == 1
        found_app = steam_apps[0]

        assert found_app.name == "External Proton"
        assert found_app.install_path == new_install_path

    def test_get_steam_apps_remove_duplicate_installations(
            self, steam_library_factory, proton_factory, custom_proton_factory,
            steam_dir, steam_root, caplog):
        """
        Create three installations of the same Proton in three locations
        and ensure only the one with the most recent update date
        is returned
        """
        library_a = steam_library_factory("TestLibrary_A")
        library_b = steam_library_factory("TestLibrary_B")
        library_c = steam_library_factory("TestLibrary_C")

        # Create two compatibility tools without app IDs; these should be
        # ignored when performing deduplication
        custom_proton_factory(name="Custom Proton A")
        custom_proton_factory(name="Custom Proton B")

        # Installation B is the most recent one
        proton_factory(
            appid=100, name="Proton", compat_tool_name="custom_proton",
            library_dir=library_a, last_updated=100
        )
        proton_b = proton_factory(
            appid=100, name="Proton", compat_tool_name="custom_proton",
            library_dir=library_b, last_updated=500
        )
        proton_factory(
            appid=100, name="Proton", compat_tool_name="custom_proton",
            library_dir=library_c, last_updated=300
        )

        steam_apps = get_steam_apps(
            steam_root=steam_root, steam_path=steam_dir,
            steam_lib_paths=[library_a, library_b, library_c]
        )

        assert len(steam_apps) == 3

        # Only installation B remains
        assert any(
            app.install_path == proton_b.install_path for app in steam_apps
        )
        assert any(
            record for record in caplog.records
            if f"Ignoring duplicate app 100 in {library_a}"
        )
        assert any(
            record for record in caplog.records
            if f"Ignoring duplicate app 100 in {library_c}"
        )

        # Custom compatibility tools were ignored during deduplication
        assert any(app.name == "Custom Proton A" for app in steam_apps)
        assert any(app.name == "Custom Proton B" for app in steam_apps)


class TestGetWindowsShortcuts:
    def test_get_custom_windows_shortcuts_derive_appid(
            self, steam_dir, shortcut_factory):
        """
        Retrieve custom Windows shortcut. The app ID is derived from the
        executable name since it's not found in shortcuts.vdf.
        """
        shortcut_factory(install_dir="fake/path/", name="fakegame.exe")

        shortcut_apps = get_custom_windows_shortcuts(
            steam_dir, steam_lib_paths=[steam_dir]
        )

        assert len(shortcut_apps) == 1
        assert shortcut_apps[0].name == "Non-Steam shortcut: fakegame.exe"
        assert shortcut_apps[0].appid == 4149337689

    def test_get_custom_windows_shortcuts_read_vdf(
            self, steam_dir, shortcut_factory):
        """
        Retrieve custom Windows shortcut. The app ID is read and derived
        directly from the shortcuts.vdf, which is used on newer Steam versions.
        """
        shortcut_factory(
            install_dir="fake/path/", name="fakegame.exe",
            appid_in_vdf=True
        )

        shortcut_apps = get_custom_windows_shortcuts(
            steam_dir, steam_lib_paths=[steam_dir]
        )

        assert len(shortcut_apps) == 1
        assert shortcut_apps[0].name == "Non-Steam shortcut: fakegame.exe"
        assert shortcut_apps[0].appid == 4149337689

    def test_get_custom_windows_shortcuts_populate_icon_path(
            self, steam_dir, shortcut_factory):
        """
        Retrieve custom Windows shortcut. The 'icon_path' property is populated
        if the icon path is found in `shortcuts.vdf`.
        """
        shortcut_factory(
            install_dir="fake/path/", name="fakegame.exe",
            icon_path="/fake/icon/path.png"
        )

        shortcut_apps = get_custom_windows_shortcuts(
            steam_dir, steam_lib_paths=[steam_dir]
        )

        assert len(shortcut_apps) == 1
        assert shortcut_apps[0].name == "Non-Steam shortcut: fakegame.exe"
        assert shortcut_apps[0].appid == 4149337689
        assert shortcut_apps[0].icon_path == Path("/fake/icon/path.png")

    @pytest.mark.usefixtures("info_logging")
    def test_get_custom_windows_shortcuts_non_numeric_appid(
            self, steam_dir, shortcut_factory, caplog):
        """
        Retrieve custom Windows shortcuts when one of the contained shortcuts
        has a non-numeric app ID. This is usually the case for app IDs created
        with 3rd party applications such as Lutris.
        """
        # This won't be reported by Protontricks
        shortcut_factory(
            install_dir="/usr/bin", name="lutris",
            appid_in_vdf=True, appid="lutris-fake-game"
        )
        shortcut_factory(
            install_dir="fake/path/", name="fakegame.exe", appid_in_vdf=True
        )

        shortcut_apps = get_custom_windows_shortcuts(
            steam_dir, steam_lib_paths=[steam_dir]
        )

        assert len(shortcut_apps) == 1
        assert shortcut_apps[0].name == "Non-Steam shortcut: fakegame.exe"

        # The non-numeric app ID was logged
        record = next(
            record for record in caplog.records
            if "Skipping unrecognized" in record.message
        )

        assert record.levelname == "INFO"
        assert (
            "Skipping unrecognized non-Steam shortcut with "
            "app ID 'lutris-fake-game'" in record.message
        )

    @pytest.mark.usefixtures("info_logging")
    def test_get_custom_windows_shortcuts_no_prefix(
            self, steam_dir, shortcut_factory, caplog):
        """
        Retrieve list of Windows shortcuts and ensure shortcuts without
        prefixes are omitted and cause a log message
        """
        shortcut_factory(
            install_dir="fake/path/", name="fakegame.exe",
            appid_in_vdf=True
        )

        # Remove the prefix
        shutil.rmtree(steam_dir / "steamapps" / "compatdata" / "4149337689")

        shortcut_apps = get_custom_windows_shortcuts(
            steam_dir, steam_lib_paths=[steam_dir]
        )

        assert not shortcut_apps

        # The non-existent prefix was logged
        record = next(
            record for record in caplog.records
            if "does not have a prefix" in record.message
        )

        assert record.levelname == "INFO"
        assert (
            "Shortcut fakegame.exe (4149337689) does not have a prefix"
            in record.message
        )


def test_parse_appinfo_v41():
    """
    Test parsing an appinfo.vdf V41 file and retrieving the app sections
    correctly.

    Creating proper appinfo.vdf V41 files on demand for test fixtures
    involves plenty of work and is probably a rare use case for the library
    to support, so just use a hardcoded test file for the time being.
    """
    app_sections = list(
        iter_appinfo_sections(Path("./tests/data/appinfo_v41.vdf").resolve())
    )

    assert len(app_sections) == 2

    assert app_sections[0]["appinfo"]["appid"] == 5
    assert app_sections[1]["appinfo"]["appid"] == 10


def test_parse_appinfo_v42():
    """
    Test parsing a directory with multiple appinfo V42 files and
    retrieving the app sections correctly.

    The VDF library used by Protontricks does not support serializing
    binary VDF using key tables, so use two test files as test data.
    """
    # Test file set contains two simple appinfo.vdf files:
    # 'appinfo_00.vdf' containing apps with IDs 5 and 10
    # 'appinfo_01.vdf' containing apps with IDs 15 and 20
    app_sections = list(
        iter_appinfo_sections(Path("./tests/data/appinfo_v42").resolve())
    )

    app_sections = sorted(
        app_sections, key=lambda app_section: app_section["appinfo"]["appid"]
    )

    assert len(app_sections) == 4

    for i in range(0, 4):
        assert app_sections[i]["appinfo"]["appid"] == (i+1)*5


def test_get_steamapps_subdirs(steam_dir, steam_library_factory):
    """
    Retrieve Steam library directory containing multiple 'steamapps'
    directories. Ensure the one with the exact 'steamapps' case is picked
    first.
    """
    library = steam_library_factory("TestLibrary")

    (library / "SteamApps").mkdir()
    (library / "STEAMAPPS").mkdir()
    (library / "steamapps").mkdir()
    (library / "SteaMAppS").mkdir()

    steamapps_dirs = _get_steamapps_subdirs(library)

    assert len(steamapps_dirs) == 4
    assert steamapps_dirs[0].name == "steamapps"


def _deny_path_access(
        monkeypatch, denied_paths, deny_iterdir=True, deny_is_dir=False,
        deny_glob=False, deny_stat_children=False):
    """
    Simulate missing read/traverse permission for the given paths.

    Tests cannot rely on chmod because they may run as root, which bypasses
    permission checks. Monkeypatch pathlib instead so the same PermissionError
    is raised regardless of the current user.
    """
    denied_paths = {Path(path) for path in denied_paths}

    def _is_denied(path):
        path = Path(path)
        if path in denied_paths:
            return True
        if deny_stat_children:
            return any(denied in path.parents for denied in denied_paths)
        return False

    def _permission_error(path):
        return PermissionError(13, "Permission denied", str(path))

    if deny_iterdir:
        original_iterdir = Path.iterdir

        def _mock_iterdir(self):
            if _is_denied(self):
                raise _permission_error(self)
            return original_iterdir(self)

        monkeypatch.setattr(Path, "iterdir", _mock_iterdir)

    if deny_is_dir:
        original_is_dir = Path.is_dir

        def _mock_is_dir(self):
            if _is_denied(self):
                raise _permission_error(self)
            return original_is_dir(self)

        monkeypatch.setattr(Path, "is_dir", _mock_is_dir)

    if deny_glob:
        original_glob = Path.glob

        def _mock_glob(self, pattern):
            if _is_denied(self):
                raise _permission_error(self)
            return original_glob(self, pattern)

        monkeypatch.setattr(Path, "glob", _mock_glob)


def test_get_steamapps_subdirs_permission_denied(
        steam_library_factory, monkeypatch, caplog):
    """
    Ensure an unreadable Steam library folder is skipped instead of raising
    PermissionError.

    Regression test for #277
    """
    library = steam_library_factory("UnreadableLibrary")
    (library / "steamapps").mkdir()

    _deny_path_access(monkeypatch, [library])

    assert _get_steamapps_subdirs(library) == []
    assert any(
        record.levelname == "WARNING"
        and (
            f"Skipping Steam library folder {library} due to insufficient "
            "permissions"
        ) in record.getMessage()
        for record in caplog.records
    )


def test_get_steamapps_subdirs_missing_directory(tmp_path):
    """
    Ensure a missing Steam library folder still returns an empty list
    """
    assert _get_steamapps_subdirs(tmp_path / "missing") == []


class TestUnreadableSteamLibraryFolders:
    def test_find_steam_installations_permission_denied(
            self, steam_dir, steam_root, tmp_path, monkeypatch, caplog):
        """
        Ensure Steam installation discovery skips a STEAM_DIR that exists
        but cannot be accessed.

        Regression test for #277
        """
        custom_path = tmp_path / "custom_steam"
        custom_path.mkdir()
        (custom_path / "steamapps").mkdir()
        (custom_path / "ubuntu12_32").mkdir()

        monkeypatch.setenv("STEAM_DIR", str(custom_path))
        _deny_path_access(monkeypatch, [custom_path])

        assert find_steam_installations() == []
        assert any(
            record.levelname == "WARNING"
            and (
                f"Skipping Steam directory {custom_path} due to insufficient "
                "permissions"
            ) in record.getMessage()
            for record in caplog.records
        )

    def test_find_steam_installations_runtime_permission_denied(
            self, steam_dir, tmp_path, monkeypatch, caplog):
        """
        Ensure Steam installation discovery handles PermissionError when
        checking for the Steam Runtime directory
        """
        custom_path = tmp_path / "custom_steam"
        custom_path.mkdir()
        (custom_path / "steamapps").mkdir()
        (custom_path / "ubuntu12_32").mkdir()

        monkeypatch.setenv("STEAM_DIR", str(custom_path))
        _deny_path_access(
            monkeypatch, [custom_path / "ubuntu12_32"],
            deny_iterdir=False, deny_is_dir=True
        )

        assert find_steam_installations() == []
        assert any(
            record.levelname == "WARNING"
            and "Could not check Steam runtime directory"
            in record.getMessage()
            for record in caplog.records
        )

    def test_get_steam_lib_paths_unreadable_library(
            self, steam_dir, steam_library_factory, monkeypatch):
        """
        Ensure an unreadable Steam library folder listed in
        libraryfolders.vdf is still returned so later discovery can skip it
        with a warning, matching missing-directory behavior.

        Regression test for #277 and #336
        """
        library_dir = steam_library_factory("UnreadableLibrary")
        (library_dir / "steamapps").mkdir()

        _deny_path_access(monkeypatch, [library_dir])

        lib_paths = get_steam_lib_paths(steam_dir)

        assert steam_dir in lib_paths
        assert library_dir in lib_paths

    def test_get_steam_apps_unreadable_library_folder(
            self, steam_app_factory, steam_library_factory, steam_dir,
            steam_root, monkeypatch, caplog):
        """
        Ensure get_steam_apps skips a Steam library folder that exists but
        cannot be listed, while still returning apps from readable libraries.

        Regression test for #277
        """
        steam_app_factory(name="Readable game", appid=10)
        library_dir = steam_library_factory("UnreadableLibrary")
        (library_dir / "steamapps").mkdir()
        steam_app_factory(
            name="Hidden game", appid=20, library_dir=library_dir
        )

        _deny_path_access(monkeypatch, [library_dir])

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir, library_dir]
        )

        assert any(app.name == "Readable game" for app in steam_apps)
        assert not any(app.name == "Hidden game" for app in steam_apps)
        assert any(
            record.levelname == "WARNING"
            and "insufficient permissions" in record.getMessage()
            and str(library_dir) in record.getMessage()
            for record in caplog.records
        )

    def test_get_steam_apps_unreadable_library_parent(
            self, steam_app_factory, steam_library_factory, steam_dir,
            steam_root, monkeypatch, caplog):
        """
        Ensure get_steam_apps skips a library folder whose parent directory
        cannot be traversed, matching the existing PermissionError handling
        for Path.is_dir().

        Regression test for #336
        """
        steam_app_factory(name="Readable game", appid=10)
        library_dir = steam_library_factory("MountedLibrary")
        (library_dir / "steamapps").mkdir()

        _deny_path_access(
            monkeypatch, [library_dir], deny_iterdir=True, deny_is_dir=True
        )

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir, library_dir]
        )

        assert any(app.name == "Readable game" for app in steam_apps)
        assert any(
            record.levelname == "WARNING"
            and (
                f"Skipping library folder {library_dir} due to insufficient "
                "permissions"
            ) in record.getMessage()
            for record in caplog.records
        )

    def test_get_steam_apps_unreadable_steamapps_dir(
            self, steam_app_factory, steam_library_factory, steam_dir,
            steam_root, monkeypatch, caplog):
        """
        Ensure an unreadable 'steamapps' directory is skipped without
        crashing while apps in other libraries are still discovered.

        Regression test for #277
        """
        steam_app_factory(name="Readable game", appid=10)
        library_dir = steam_library_factory("UnreadableSteamApps")
        steamapps_dir = library_dir / "steamapps"
        steamapps_dir.mkdir()
        steam_app_factory(
            name="Hidden game", appid=20, library_dir=library_dir
        )

        _deny_path_access(
            monkeypatch, [steamapps_dir],
            deny_iterdir=True, deny_glob=True, deny_stat_children=True,
            deny_is_dir=True
        )

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir, library_dir]
        )

        assert any(app.name == "Readable game" for app in steam_apps)
        assert not any(app.name == "Hidden game" for app in steam_apps)
        assert any(
            record.levelname == "WARNING"
            and "insufficient permissions" in record.getMessage()
            for record in caplog.records
        )

    def test_find_appid_proton_prefix_unreadable_library(
            self, steam_app_factory, steam_library_factory, steam_dir,
            monkeypatch):
        """
        Ensure Proton prefix discovery skips an unreadable Steam library
        folder and still finds prefixes in readable libraries.

        Regression test for #277
        """
        library_dir = steam_library_factory("UnreadableLibrary")
        (library_dir / "steamapps").mkdir()
        steam_app_factory(name="Test game", appid=10)

        _deny_path_access(monkeypatch, [library_dir])

        path = find_appid_proton_prefix(
            appid=10, steam_lib_paths=[library_dir, steam_dir]
        )

        assert path == steam_dir / "steamapps" / "compatdata" / "10" / "pfx"

    def test_find_appid_proton_prefix_unreadable_steamapps(
            self, steam_app_factory, steam_library_factory, steam_dir,
            monkeypatch, caplog):
        """
        Ensure Proton prefix discovery skips a library whose 'steamapps'
        directory cannot be traversed.

        Regression test for #277
        """
        library_dir = steam_library_factory("UnreadableSteamApps")
        steamapps_dir = library_dir / "steamapps"
        steamapps_dir.mkdir()
        steam_app_factory(
            name="Library game", appid=10, library_dir=library_dir
        )
        steam_app_factory(name="Main game", appid=10)

        _deny_path_access(
            monkeypatch, [steamapps_dir],
            deny_iterdir=False, deny_is_dir=True, deny_stat_children=True
        )

        path = find_appid_proton_prefix(
            appid=10, steam_lib_paths=[library_dir, steam_dir]
        )

        assert path == steam_dir / "steamapps" / "compatdata" / "10" / "pfx"
        assert any(
            record.levelname == "WARNING"
            and (
                f"Skipping Steam library folder {library_dir} due to "
                "insufficient permissions"
            ) in record.getMessage()
            for record in caplog.records
        )

    def test_find_appid_proton_prefix_unreadable_compatdata(
            self, steam_app_factory, steam_library_factory, steam_dir,
            monkeypatch, caplog):
        """
        Ensure Proton prefix discovery skips a library when the prefix path
        itself cannot be accessed even though 'steamapps' is visible.

        Regression test for #277
        """
        library_dir = steam_library_factory("UnreadableCompatdata")
        steam_app_factory(
            name="Library game", appid=10, library_dir=library_dir
        )
        steam_app_factory(name="Main game", appid=10)

        prefix_path = (
            library_dir / "steamapps" / "compatdata" / "10" / "pfx"
        )
        _deny_path_access(
            monkeypatch, [prefix_path],
            deny_iterdir=False, deny_is_dir=True
        )

        path = find_appid_proton_prefix(
            appid=10, steam_lib_paths=[library_dir, steam_dir]
        )

        assert path == steam_dir / "steamapps" / "compatdata" / "10" / "pfx"
        assert any(
            record.levelname == "WARNING"
            and (
                f"Skipping Steam library folder {library_dir} due to "
                "insufficient permissions"
            ) in record.getMessage()
            for record in caplog.records
        )

    def test_get_steam_apps_unreadable_steamapps_glob(
            self, steam_app_factory, steam_library_factory, steam_dir,
            steam_root, monkeypatch, caplog):
        """
        Ensure get_steam_apps skips a library if globbing app manifests
        raises PermissionError.

        Regression test for #277
        """
        steam_app_factory(name="Readable game", appid=10)
        library_dir = steam_library_factory("UnreadableManifests")
        steam_app_factory(
            name="Hidden game", appid=20, library_dir=library_dir
        )

        _deny_path_access(
            monkeypatch, [library_dir / "steamapps"],
            deny_iterdir=False, deny_glob=True
        )

        steam_apps = get_steam_apps(
            steam_root=steam_root,
            steam_path=steam_dir,
            steam_lib_paths=[steam_dir, library_dir]
        )

        assert any(app.name == "Readable game" for app in steam_apps)
        assert not any(app.name == "Hidden game" for app in steam_apps)
        assert any(
            record.levelname == "WARNING"
            and (
                f"Skipping library folder {library_dir} due to insufficient "
                "permissions"
            ) in record.getMessage()
            for record in caplog.records
        )

    def test_get_custom_windows_shortcuts_unreadable_library(
            self, steam_dir, shortcut_factory, steam_library_factory,
            monkeypatch):
        """
        Ensure custom shortcut discovery does not crash when a configured
        Steam library folder cannot be accessed. This is the crash path
        reported when get_steam_apps continues on to shortcut discovery.

        Regression test for #277
        """
        shortcut_factory(install_dir="fake/path/", name="fakegame.exe")
        library_dir = steam_library_factory("UnreadableLibrary")
        (library_dir / "steamapps").mkdir()

        _deny_path_access(monkeypatch, [library_dir])

        shortcut_apps = get_custom_windows_shortcuts(
            steam_dir, steam_lib_paths=[library_dir, steam_dir]
        )

        assert len(shortcut_apps) == 1
        assert shortcut_apps[0].name == "Non-Steam shortcut: fakegame.exe"

    def test_steam_app_prefix_path_exists_permission_denied(
            self, steam_app_factory, monkeypatch, caplog):
        """
        Ensure SteamApp.prefix_path_exists returns False instead of raising
        when the prefix directory cannot be accessed
        """
        steam_app = steam_app_factory(name="Fake game", appid=10)

        _deny_path_access(
            monkeypatch, [steam_app.prefix_path],
            deny_iterdir=False, deny_is_dir=True
        )

        assert steam_app.prefix_path_exists is False
        assert any(
            record.levelname == "WARNING"
            and "Could not check Proton prefix" in record.getMessage()
            for record in caplog.records
        )
