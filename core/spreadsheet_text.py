"""Serialize user-provided CSV cells as literal spreadsheet text."""

import re


_FORMULA = re.compile(r"^[\s\ufeff]*[=+\-@]|^[\t\r\n]")


def spreadsheet_text(value):
    if isinstance(value, str) and _FORMULA.match(value):
        return "'" + value
    return value
