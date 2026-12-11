#!/usr/bin/env python3
"""A meglévő OpenAI-kulcs helyi beállítása a POC-hoz."""
import getpass
import os
from pathlib import Path
import re
import sys
import tempfile


def save_key(path, key):
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{16,}", key):
        raise ValueError("A beillesztett érték nem tűnik teljes OpenAI API-kulcsnak.")
    if path.is_symlink():
        raise ValueError("A .env.local szimbolikus hivatkozás. Válassz helyi fájlt.")
    previous = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = [line for line in previous.splitlines()
             if not re.match(r"^\s*(?:export\s+)?OPENAI_API_KEY\s*=", line)]
    lines.append("OPENAI_API_KEY=" + key)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".env.local.", delete=False) as handle:
        temp = Path(handle.name)
        try:
            os.fchmod(handle.fileno(), 0o600)
            handle.write("\n".join(lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temp, path)
        finally:
            if temp.exists():
                temp.unlink()


def main():
    if not sys.stdin.isatty():
        sys.exit("Indítsd el a szkriptet a saját terminálodban.")
    print("MKIK · OpenAI-kulcs beállítása")
    print("Illeszd be a kulcsot, majd nyomj Entert. A karakterek rejtve maradnak.")
    try:
        key = getpass.getpass("OpenAI API-kulcs: ").strip()
        save_key(Path(__file__).resolve().with_name(".env.local"), key)
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nMegszakítva.")
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
    print("A kulcs mentve. Frissítsd a POC oldalát: http://127.0.0.1:8501/")


if __name__ == "__main__":
    main()
