#!/usr/bin/env python3
"""Validate the tracked release.toml and emit image environment variables."""

import re
import sys
import tomllib
from pathlib import Path


KEYS = {"BACKEND_IMAGE_TAG", "AI_IMAGE_TAG", "WEB_IMAGE_TAG"}
SERVICES = ("backend", "ai", "web")
TAG = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-rc\.[1-9]\d*)?|sha-[0-9a-f]{40}")


def update_pin(path: Path, service: str, tag: str) -> bool:
    if path.suffix != ".toml":
        raise ValueError(f"Expected a .toml file: {path}")
    if service not in SERVICES:
        raise ValueError(f"Unknown service {service!r}; expected one of {', '.join(SERVICES)}")
    if not TAG.fullmatch(tag):
        raise ValueError(f"Invalid image tag {tag!r}")
    pins = read_pins(path)
    env_key = f"{service.upper()}_IMAGE_TAG"
    if pins[env_key] == tag:
        return False
    pattern = re.compile(rf'^(\s*{re.escape(service)}\s*=\s*)(["\'])([^"\']*)\2(\s*(?:#.*)?)$')
    lines = path.read_text().splitlines(keepends=True)
    replaced = 0
    for index, line in enumerate(lines):
        ending = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
        body = line[: len(line) - len(ending)] if ending else line
        match = pattern.match(body)
        if match:
            lines[index] = f"{match.group(1)}{match.group(2)}{tag}{match.group(2)}{match.group(4)}{ending}"
            replaced += 1
    if replaced != 1:
        raise ValueError(f"Expected exactly one {service} entry in {path}, found {replaced}")
    updated = "".join(lines)
    path.write_text(updated)
    if read_pins(path)[env_key] != tag:
        raise ValueError(f"Updated {path} did not validate for {service}={tag}")
    return True


def read_pins(path: Path) -> dict[str, str]:
    if path.suffix == ".toml":
        raw = tomllib.loads(path.read_text())
        values = raw.get("images", {})
        pins = {
            "BACKEND_IMAGE_TAG": values.get("backend"),
            "AI_IMAGE_TAG": values.get("ai"),
            "WEB_IMAGE_TAG": values.get("web"),
        }
        if any(value is not None and not isinstance(value, str) for value in pins.values()):
            raise ValueError(f"Image tags must be strings in {path}")
        pins = {key: value for key, value in pins.items() if value is not None}
    else:
        pins = {}
        lines = path.read_text().splitlines()
        for line_number, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, separator, value = line.partition("=")
            if separator != "=" or key not in KEYS or key in pins or not TAG.fullmatch(value):
                raise ValueError(f"Invalid image pin at {path}:{line_number}")
            pins[key] = value
    if pins.keys() != KEYS or any(not TAG.fullmatch(value) for value in pins.values()):
        raise ValueError(f"Missing image pins: {', '.join(sorted(KEYS - pins.keys()))}")
    return pins


if __name__ == "__main__":
    try:
        if len(sys.argv) == 5 and sys.argv[2] == "--set":
            changed = update_pin(Path(sys.argv[1]), sys.argv[3], sys.argv[4])
            print(f"changed={'true' if changed else 'false'}")
            sys.exit(0)
        if len(sys.argv) > 2:
            raise ValueError("Usage: release_images.py [release.toml] | release_images.py release.toml --set <service> <tag>")
        pins = read_pins(Path(sys.argv[1] if len(sys.argv) == 2 else "release.toml"))
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    for key in sorted(KEYS):
        print(f"{key}={pins[key]}")
