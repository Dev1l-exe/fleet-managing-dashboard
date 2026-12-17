from app.utils import shell


def test_normalize_shell():
    assert shell.normalize_shell("cmd") == "cmd"
    assert shell.normalize_shell("POWERSHELL") == "powershell"
    assert shell.normalize_shell(None) == "powershell"
    assert shell.normalize_shell("bash") == "powershell"


def test_powershell_payload_has_utf8_preamble():
    payload = shell.build_payload("Write-Output 'hi'", "powershell")
    assert "OutputEncoding" in payload
    assert "Write-Output 'hi'" in payload


def test_cmd_payload_sets_codepage():
    payload = shell.build_payload("echo hi", "cmd")
    assert "chcp 65001" in payload
    assert "echo hi" in payload


def test_preamble_goes_after_a_param_block():
    script = "[CmdletBinding()]\nparam(\n    [int]$Count = 1\n)\nWrite-Output $Count"
    payload = shell.build_payload(script, "powershell")

    assert payload.index("param(") < payload.index("[Console]::OutputEncoding")
    assert payload.index("[Console]::OutputEncoding") < payload.index("Write-Output $Count")


def test_param_block_with_parens_and_quotes_in_defaults():
    script = (
        "param(\n"
        '    [string]$Text = "a ) b",\n'
        "    [string]$Other = 'x ( y',\n"
        "    [string]$Path = (Join-Path $env:ProgramData 'FleetDashboard')\n"
        ")\n"
        "Write-Output $Text\n"
    )
    payload = shell.build_payload(script, "powershell")

    preamble = payload.index("[Console]::OutputEncoding")
    assert payload.index("Join-Path") < preamble
    assert preamble < payload.index("Write-Output $Text")


def test_comments_before_param_still_place_preamble_after_block():
    script = "# header\n<# block #>\nparam([switch]$Check)\nWrite-Output 'ok'"
    payload = shell.build_payload(script, "powershell")

    assert payload.startswith("# header\n<# block #>\nparam(")
    assert payload.index("param(") < payload.index("[Console]::OutputEncoding")
    assert payload.index("[Console]::OutputEncoding") < payload.index("Write-Output 'ok'")


def test_remote_temp_path_extension():
    assert shell.remote_temp_path("powershell").endswith(".ps1")
    assert shell.remote_temp_path("cmd").endswith(".bat")
    assert shell.remote_temp_path("powershell").startswith("C:\\Windows\\Temp\\fleet-")


def test_build_command_powershell():
    cmd = shell.build_command("powershell", "C:\\Windows\\Temp\\x.ps1", "-NoProfile -ExecutionPolicy Bypass")
    assert cmd == 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\\Windows\\Temp\\x.ps1"'


def test_build_command_cmd():
    cmd = shell.build_command("cmd", "C:\\Windows\\Temp\\x.bat", "")
    assert cmd == 'cmd.exe /q /c "C:\\Windows\\Temp\\x.bat"'


def test_encode_powershell_roundtrip():
    import base64

    encoded = shell.encode_powershell("Write-Output 'x'")
    assert base64.b64decode(encoded).decode("utf-16-le") == "Write-Output 'x'"
