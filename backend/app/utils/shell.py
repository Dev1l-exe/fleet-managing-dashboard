from __future__ import annotations

import base64
import uuid

VALID_SHELLS = ("powershell", "cmd")

PS_PREAMBLE = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\r\n"
    "$OutputEncoding = [System.Text.Encoding]::UTF8\r\n"
    "$ProgressPreference = 'SilentlyContinue'\r\n"
)

CMD_PREAMBLE = "@echo off\r\nchcp 65001>nul\r\n"


def normalize_shell(shell: str | None) -> str:
    return shell if shell in VALID_SHELLS else "powershell"


def _find_param_open(script: str) -> int | None:
    """Index of the '(' that opens a leading ``param`` block, if there is one.

    PowerShell only accepts ``param(...)`` as the first statement, so the UTF-8
    preamble has to go *after* it. Anything other than comments, attributes or
    whitespace before ``param`` means the block would be invalid anyway.
    """
    index = 0
    length = len(script)
    while index < length:
        char = script[index]
        if char in " \t\r\n":
            index += 1
        elif char == "#":
            newline = script.find("\n", index)
            if newline < 0:
                return None
            index = newline + 1
        elif script.startswith("<#", index):
            end = script.find("#>", index + 2)
            if end < 0:
                return None
            index = end + 2
        elif char == "[":
            index = _skip_balanced(script, index, "[", "]")
            if index < 0:
                return None
        elif script[index : index + 5].lower() == "param":
            cursor = index + 5
            while cursor < length and script[cursor] in " \t\r\n":
                cursor += 1
            return cursor if cursor < length and script[cursor] == "(" else None
        else:
            return None
    return None


def _skip_balanced(script: str, index: int, opening: str, closing: str) -> int:
    """Return the index just past the matching closing character, or -1."""
    depth = 0
    while index < len(script):
        char = script[index]
        if char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return -1


def _find_param_close(script: str, open_index: int) -> int | None:
    """Index of the ')' that closes the param block, respecting quoted strings."""
    depth = 0
    index = open_index
    length = len(script)
    while index < length:
        char = script[index]
        if char == "'":
            index += 1
            while index < length:
                if script[index] == "'":
                    if index + 1 < length and script[index + 1] == "'":
                        index += 2
                        continue
                    break
                index += 1
        elif char == '"':
            index += 1
            while index < length:
                if script[index] == "`":
                    index += 2
                    continue
                if script[index] == '"':
                    if index + 1 < length and script[index + 1] == '"':
                        index += 2
                        continue
                    break
                index += 1
        elif char == "#":
            newline = script.find("\n", index)
            index = length if newline < 0 else newline
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _with_powershell_preamble(script: str) -> str:
    open_index = _find_param_open(script)
    if open_index is None:
        return PS_PREAMBLE + script
    close_index = _find_param_close(script, open_index)
    if close_index is None:
        return PS_PREAMBLE + script
    head = script[: close_index + 1]
    tail = script[close_index + 1 :].lstrip("\r\n")
    return head + "\r\n" + PS_PREAMBLE + tail


def build_payload(script: str, shell: str) -> str:
    shell = normalize_shell(shell)
    if shell == "powershell":
        body = script if script.endswith("\n") else script + "\r\n"
        return _with_powershell_preamble(body)
    body = script if script.endswith("\n") else script + "\r\n"
    return CMD_PREAMBLE + body


def remote_temp_path(shell: str) -> str:
    ext = ".ps1" if normalize_shell(shell) == "powershell" else ".bat"
    return f"C:\\Windows\\Temp\\fleet-{uuid.uuid4().hex}{ext}"


def build_command(shell: str, remote_path: str, exec_flags: str) -> str:
    if normalize_shell(shell) == "powershell":
        flags = (exec_flags or "").strip()
        return f'powershell.exe {flags} -File "{remote_path}"'.replace("  ", " ").strip()
    return f'cmd.exe /q /c "{remote_path}"'


def encode_powershell(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")
