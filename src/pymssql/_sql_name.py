"""Split SQL Server multipart names for bulk-copy catalog lookup."""

from __future__ import annotations


def bulk_copy_column_source(table_name: str) -> tuple[str, str]:
    """
    Return ``(columns_view, lookup_name)`` for a bulk-copy target.

    Object IDs are database-local, so ``sys.columns`` must come from the
    database where ``OBJECT_ID`` resolves the name. Temporary tables live
    in local tempdb even when a schema or quotes hide the leading ``#``.
    """
    parts = _split_multipart_name(table_name)
    database = _unquote_identifier(parts[0].strip()) if len(parts) == 3 else ""
    if database.lower() == "tempdb":
        return "tempdb.sys.columns", table_name
    if _unquote_identifier(parts[-1]).startswith("#"):
        schema = parts[-2] if len(parts) > 1 else ""
        return "tempdb.sys.columns", f"tempdb.{schema}.{parts[-1]}"
    if database:
        # This identifier goes into the FROM clause, not a query parameter.
        quoted_database = "[" + database.replace("]", "]]") + "]"
        return f"{quoted_database}.sys.columns", table_name
    return "sys.columns", table_name


def _split_multipart_name(name: str) -> list[str]:
    """Split on dots that are outside ``[]`` and ``""`` delimiters."""
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(name)
    while i < n:
        ch = name[i]
        if ch == ".":
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        if ch in ("[", '"'):
            closer = "]" if ch == "[" else '"'
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(name[i])
                if name[i] == closer:
                    if i + 1 < n and name[i + 1] == closer:
                        buf.append(name[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _unquote_identifier(part: str) -> str:
    if len(part) >= 2 and part[0] == "[" and part[-1] == "]":
        return part[1:-1].replace("]]", "]")
    if len(part) >= 2 and part[0] == '"' and part[-1] == '"':
        return part[1:-1].replace('""', '"')
    return part
