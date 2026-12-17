#!/usr/bin/env python3
"""Render the deployment settings supplied by GitHub into a validated env file.

The workflow exposes each repository/environment variable as an environment
variable of this process. Only the names listed in ``deploy/settings.list`` are
read, each value is checked against its expression, and the result is written as
plain ``NAME=value`` lines. Error messages name the setting, never its value.

The instance repeats the same validation (``deploy/remote/lib.sh``) before it
trusts the file, so the two implementations must share ``settings.list``.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SCHEMA = Path(__file__).with_name("settings.list")
_FORBIDDEN = re.compile(r"['\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Setting:
    name: str
    required: bool
    pattern: re.Pattern
    default: str | None


def load_schema(path: Path = DEFAULT_SCHEMA) -> list[Setting]:
    settings = []
    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) != 3 or parts[1] not in {"required", "optional"}:
            raise ValueError(f"{path}:{number}: línea de ajustes inválida")
        expression, separator, default = parts[2].rpartition(" => ")
        if not separator:
            expression, default = parts[2], None
        settings.append(Setting(parts[0], parts[1] == "required", re.compile(expression), default))
    names = [setting.name for setting in settings]
    if len(names) != len(set(names)):
        raise ValueError(f"{path}: nombres de ajuste duplicados")
    return settings


def public_ipv4_problem(value: str) -> str | None:
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        return "debe ser una IPv4 en notación decimal canónica"
    if str(address) != value:
        return "debe ser una IPv4 en notación decimal canónica"
    if not address.is_global:
        return "debe ser una IPv4 pública enrutable (Let's Encrypt no emite certificados para direcciones privadas)"
    return None


def render(environ, schema: list[Setting] | None = None) -> tuple[str, list[str]]:
    """Return the file text and the list of problems (empty when valid)."""
    schema = load_schema() if schema is None else schema
    lines, problems = [], []
    for setting in schema:
        value = environ.get(setting.name, "").strip()
        if not value:
            if setting.required:
                problems.append(f"{setting.name}: falta la variable de GitHub")
                continue
            if setting.default is None:
                continue
            value = setting.default
        if _FORBIDDEN.search(value):
            problems.append(f"{setting.name}: contiene comillas simples o caracteres de control")
            continue
        if not setting.pattern.fullmatch(value):
            problems.append(f"{setting.name}: el valor no cumple el formato esperado (ver deploy/settings.list)")
            continue
        if setting.name == "DATA_LENS_PUBLIC_IPV4" and (problem := public_ipv4_problem(value)):
            problems.append(f"{setting.name}: {problem}")
            continue
        lines.append(f"{setting.name}={value}")
    return ("\n".join(lines) + "\n" if lines else ""), problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    text, problems = render(os.environ, load_schema(args.schema))
    if problems:
        for problem in problems:
            print(f"::error::{problem}", file=sys.stderr)
        return 1
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
