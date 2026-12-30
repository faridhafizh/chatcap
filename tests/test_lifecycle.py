"""Tests for the install lifecycle commands and helpers."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import zipfile

import pytest

from chatcap import __version__, cli
from chatcap.lifecycle import commands, extension_assets, paths, remote, runtime


def test_windows_helper_quotes_native_arguments(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(runtime, "update_log_path", lambda: tmp_path / "update.log")
    helper = runtime._write_windows_helper(
        [[r"C:\Program Files\uv.exe", "tool", "uninstall", "chatcap"]], wait_pid=123
    )
    script = helper.read_text(encoding="utf-8")
    assert "& 'C:\\Program Files\\uv.exe' 'tool' 'uninstall' 'chatcap'" in script
    assert "if ($LASTEXITCODE -ne 0)" in script


def test_uv_uninstall_interactive_capture_selection(tmp_path, monkeypatch):
    capture = tmp_path / "capture.json"
    capture.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(
        paths, "detect_method", lambda: (paths.METHOD_UV_TOOL, None, {})
    )
    monkeypatch.setattr(commands.sys.stdin, "isatty", lambda: True)
    answers = iter([True, False, True, True])
    monkeypatch.setattr(commands, "_confirm", lambda *a, **kw: next(answers))
    entries = iter([str(capture), ""])
    monkeypatch.setattr("builtins.input", lambda *a: next(entries))
    calls = []
    monkeypatch.setattr(
        commands,
        "_uninstall_uv_tool",
        lambda receipt, *, purge: calls.append(purge) or 0,
    )
    assert commands.uninstall_main([]) == 0
    assert calls == [False]
    assert not capture.exists()


def test_uv_uninstall_cancel_keeps_capture(tmp_path, monkeypatch):
    capture = tmp_path / "capture.json"
    capture.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(
        paths, "detect_method", lambda: (paths.METHOD_UV_TOOL, None, {})
    )
    monkeypatch.setattr(commands.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(commands, "_confirm", lambda *a, **kw: False)
    monkeypatch.setattr(
        commands,
        "_uninstall_uv_tool",
        lambda *a, **kw: pytest.fail("unexpected uninstall"),
    )
    assert commands.uninstall_main([]) == 0
    assert capture.exists()


# --------------------------------------------------------------------------- #
# Versions / remote helpers
# --------------------------------------------------------------------------- #
def test_parse_version_and_compare():
    assert remote.parse_version("v0.4.0") == (0, 4, 0)
    assert remote.parse_version("0.4") == (0, 4, 0)
    assert remote.parse_version("1.2.3-rc1") == (1, 2, 3)
    assert remote.is_newer("v0.4.0", "0.3.0")
    assert not remote.is_newer("v0.4.0", "0.4.0")
    assert not remote.is_newer("0.3.9", "0.4.0")
    with pytest.raises(ValueError):
        remote.parse_version("main")


def test_version_from_tag_and_asset_names():
    assert remote.version_from_tag("v0.4.0") == "0.4.0"
    assert remote.setup_asset_name("0.4.0") == "Chatcap-Setup-0.4.0.exe"
    assert remote.deb_asset_name("0.4.0") == "chatcap_0.4.0_amd64.deb"
    assert remote.extension_asset_name("0.4.0") == "chatcap-extension-0.4.0.zip"
    assert remote.archive_url("v0.4.0").endswith("/chatcap/archive/v0.4.0.tar.gz")
    assert remote.archive_url("main").endswith("/chatcap/archive/main.tar.gz")


def test_resolve_latest_tag_order(monkeypatch):
    monkeypatch.setattr(remote, "_latest_release_tag_via_redirect", lambda: "v1.2.3")
    assert remote.resolve_latest_tag() == "v1.2.3"

    monkeypatch.setattr(remote, "_latest_release_tag_via_redirect", lambda: None)
    monkeypatch.setattr(remote, "_latest_release_tag_via_api", lambda: "v2.0.0")
    assert remote.resolve_latest_tag() == "v2.0.0"

    monkeypatch.setattr(remote, "_latest_release_tag_via_api", lambda: None)
    monkeypatch.setattr(
        remote,
        "_latest_tag_via_tags_api",
        lambda: (_ for _ in ()).throw(remote.RemoteError("offline")),
    )
    assert remote.resolve_latest_tag() is None
    assert remote.resolve_latest_tag(allow_network=False) is None


def test_resolve_target_ref(monkeypatch):
    ref, channel, latest = remote.resolve_target_ref("0.4.0", ref="v0.3.5")
    assert (ref, channel, latest) == ("v0.3.5", "pinned", None)

    ref, channel, latest = remote.resolve_target_ref("0.4.0", edge=True)
    assert (ref, channel, latest) == ("main", "edge", None)

    monkeypatch.setattr(remote, "resolve_latest_tag", lambda **_: "v0.5.0")
    assert remote.resolve_target_ref("0.4.0") == ("v0.5.0", "stable", "v0.5.0")

    monkeypatch.setattr(remote, "resolve_latest_tag", lambda **_: None)
    assert remote.resolve_target_ref("0.4.0") == ("main", "edge", None)


def test_checksums_parse_and_verify(tmp_path):
    payload = b"chatcap-installer-payload"
    file_path = tmp_path / "Chatcap-Setup-0.4.0.exe"
    file_path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    text = f"{digest}  Chatcap-Setup-0.4.0.exe\n{'0' * 64}  other.bin\n"
    checksums = remote.parse_checksums(text)
    assert checksums["Chatcap-Setup-0.4.0.exe"] == digest
    assert remote.verify_checksum(file_path, digest)
    assert not remote.verify_checksum(file_path, "0" * 64)


# --------------------------------------------------------------------------- #
# Receipts and detection
# --------------------------------------------------------------------------- #
def test_receipt_roundtrip_and_reconcile(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path)
    assert paths.load_receipt() is None

    paths.save_receipt(
        {
            "method": "uv-tool",
            "channel": "stable",
            "requested_ref": "v0.4.0",
            "resolved_version": "0.0.1",
            "gui": True,
        }
    )
    loaded = paths.load_receipt()
    assert loaded is not None
    assert loaded["method"] == "uv-tool"
    assert loaded["schema"] == 1

    paths.reconcile_receipt()
    assert paths.load_receipt()["resolved_version"] == __version__


def test_classify_environment(tmp_path):
    uv_prefix = r"C:\Users\me\AppData\Roaming\uv\tools\chatcap"
    assert (
        paths.classify_environment(uv_prefix, uv_prefix + r"\Scripts\python.exe")
        == paths.METHOD_UV_TOOL
    )

    pipx_prefix = "/home/me/.local/pipx/venvs/chatcap"
    assert (
        paths.classify_environment(pipx_prefix, pipx_prefix + "/bin/python")
        == paths.METHOD_PIPX
    )

    # Source checkout: root has pyproject.toml and a chatcap/ package.
    checkout = tmp_path / "checkout"
    (checkout / "chatcap").mkdir(parents=True)
    (checkout / "pyproject.toml").write_text(
        "[project]\nname='chatcap'\n", encoding="utf-8"
    )
    assert (
        paths.classify_environment(
            "/usr/bin", "/usr/bin/python3", package_root_path=checkout
        )
        == paths.METHOD_SOURCE
    )

    # Native fat package receipt next to the runtime tree.
    native = tmp_path / "native"
    (native / "runtime").mkdir(parents=True)
    (native / "install-receipt.json").write_text(
        json.dumps({"method": "deb"}), encoding="utf-8"
    )
    assert (
        paths.classify_environment(
            str(native / "runtime"),
            str(native / "runtime/bin/python"),
            package_root_path=native,
        )
        == paths.METHOD_DEB
    )


def test_detect_method_uses_user_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path)
    paths.save_receipt({"method": "uv-tool", "resolved_version": __version__})
    method, detail, receipt = paths.detect_method()
    assert method == "uv-tool"
    assert receipt is not None and receipt["method"] == "uv-tool"
    assert detail == str(tmp_path / paths.USER_RECEIPT_NAME)


# --------------------------------------------------------------------------- #
# Command builders
# --------------------------------------------------------------------------- #
def test_tool_install_command_gui_toggle():
    with_gui = runtime.tool_install_command(
        "uv", "https://example/archive.tar.gz", gui=True
    )
    assert "--with" in with_gui
    assert remote.GUI_REQUIREMENT in with_gui
    assert with_gui[-1] == "https://example/archive.tar.gz"
    assert "--force" in with_gui

    no_gui = runtime.tool_install_command("uv", "source", gui=False, force=False)
    assert "--with" not in no_gui
    assert "--force" not in no_gui
    assert remote.GUI_REQUIREMENT not in no_gui

    uninstall = runtime.tool_uninstall_command("uv")
    assert uninstall == ["uv", "tool", "uninstall", "chatcap"]
    scraper = runtime.scraper_upgrade_command("uv", "python.exe")
    assert (
        "yt-dlp" in scraper
        and "yt-chat-downloader" in scraper
        and "--upgrade" in scraper
    )


# --------------------------------------------------------------------------- #
# update --check
# --------------------------------------------------------------------------- #
def test_update_check_reports_available(monkeypatch, capsys):
    monkeypatch.setattr(
        paths,
        "detect_method",
        lambda: (paths.METHOD_UV_TOOL, "x", {"method": "uv-tool"}),
    )
    monkeypatch.setattr(remote, "resolve_latest_tag", lambda **_: "v99.0.0")
    assert commands.update_main(["--check"]) == 2
    assert "Update available" in capsys.readouterr().out


def test_update_check_up_to_date(monkeypatch, capsys):
    monkeypatch.setattr(
        paths,
        "detect_method",
        lambda: (paths.METHOD_UV_TOOL, "x", {"method": "uv-tool"}),
    )
    monkeypatch.setattr(remote, "resolve_latest_tag", lambda **_: f"v{__version__}")
    assert commands.update_main(["--check"]) == 0
    assert "up to date" in capsys.readouterr().out


def test_update_check_edge(monkeypatch, capsys):
    monkeypatch.setattr(
        paths,
        "detect_method",
        lambda: (paths.METHOD_UV_TOOL, "x", {"method": "uv-tool"}),
    )
    assert commands.update_main(["--check", "--edge"]) == 0
    assert "main" in capsys.readouterr().out


def test_update_yt_dlp_only_uses_uv_for_tool(monkeypatch):
    calls = {}

    def fake_run(command):
        calls["command"] = command
        return 0

    monkeypatch.setattr(runtime, "run_inherited", fake_run)
    monkeypatch.setattr(runtime, "find_uv", lambda *a, **k: "uv")
    monkeypatch.setattr(
        paths,
        "detect_method",
        lambda: (paths.METHOD_UV_TOOL, "x", {"method": "uv-tool"}),
    )
    assert commands.update_main(["--yt-dlp-only"]) == 0
    cmd = calls["command"]
    assert cmd[:4] == ["uv", "pip", "install", "--python"]
    assert "yt-dlp" in cmd and "--upgrade" in cmd


# --------------------------------------------------------------------------- #
# Extension resolution / extraction
# --------------------------------------------------------------------------- #
def test_find_dev_extension(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "extension").mkdir(parents=True)
    (repo / "extension" / "manifest.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(extension_assets, "package_root", lambda: repo)
    assert extension_assets.find_dev_extension() == repo / "extension"


def test_extract_zip_holds_extension_subtree(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "chatcap-0.4.0/extension/manifest.json", '{"version": "0.4.0"}'
        )
        archive.writestr("chatcap-0.4.0/extension/src/app.js", "console.log('hi');")
        archive.writestr("chatcap-0.4.0/tests/test.js", "ignored")
    target = tmp_path / "ext"
    extension_assets._extract_zip(
        buffer.getvalue(), target, strip_extension_prefix=True
    )
    assert (target / "manifest.json").is_file()
    assert (target / "src" / "app.js").read_text(
        encoding="utf-8"
    ) == "console.log('hi');"
    assert not (target / "tests").exists()


def test_extract_tar_skips_traversal(tmp_path):
    def add(archive: tarfile.TarFile, name: str, data: bytes) -> None:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        add(archive, "chatcap-0.4.0/extension/manifest.json", b'{"version": "0.4.0"}')
        add(archive, "chatcap-0.4.0/extension/../../evil.txt", b"evil")
    target = tmp_path / "safe" / "ext"
    extension_assets._extract_tar_extension(buffer.getvalue(), target)
    assert (target / "manifest.json").is_file()
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path / "safe" / "evil.txt").exists()


def test_extension_main_path(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "ext"
    folder.mkdir()
    (folder / "manifest.json").write_text('{"version": "0.4.0"}', encoding="utf-8")
    monkeypatch.setattr(
        extension_assets, "ensure_extension", lambda update=False: (folder, "managed")
    )
    assert commands.extension_main(["--path"]) == 0
    assert capsys.readouterr().out.strip() == str(folder)


def test_extension_main_prints_steps(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "ext"
    folder.mkdir()
    (folder / "manifest.json").write_text('{"version": "0.4.0"}', encoding="utf-8")
    monkeypatch.setattr(
        extension_assets, "ensure_extension", lambda update=False: (folder, "managed")
    )
    assert commands.extension_main([]) == 0
    out = capsys.readouterr().out
    assert "Load unpacked" in out
    assert str(folder) in out


# --------------------------------------------------------------------------- #
# CLI wiring
# --------------------------------------------------------------------------- #
def test_cli_version_flag(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["chatcap", "--version"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"chatcap {__version__}"


def test_cli_version_subcommand(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["chatcap", "version"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"chatcap {__version__}"


def test_doctor_offline(capsys):
    assert commands.doctor_main(["--offline"]) in (0, 1)
    out = capsys.readouterr().out
    assert "Chatcap doctor" in out
    assert __version__ in out
