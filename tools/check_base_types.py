"""Compare Warp Studio's base type table with Civitai's current list of base models.

usage: python tools/check_base_types.py [--source FILE] [--write-snapshot]

Fetches Civitai's constants file (or reads --source) and reports

* missing: base models Civitai has that no type in ``comfy_updater/base_types.json``
  lists, each with the tag the tag rule would give its name (a suggestion; the
  type it joins, or the new type it starts, is a researched decision), and
* gone: base models the table lists that Civitai no longer has.

Exits 1 when anything is missing. ``--write-snapshot`` rewrites
``tests/updater/data/civitai_base_models.txt`` (one name per line, in Civitai's
order) so the tests pin the table to the list you just checked.

Standard library only; run it by hand when Civitai adds a base model.
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from comfy_updater import base_types  # noqa: E402

SOURCE_URL = (
    "https://raw.githubusercontent.com/civitai/civitai/main/"
    "packages/civitai-shared/src/basemodel.constants.ts"
)
SNAPSHOT = ROOT / "tests" / "updater" / "data" / "civitai_base_models.txt"

_STRING = r"'((?:[^'\\]|\\.)*)'"
_ECOSYSTEM = re.compile(r"\bid:\s*ECO\.(\w+)\s*,\s*key:\s*" + _STRING)
_RECORD = re.compile(
    r"\bname:\s*" + _STRING + r"\s*,(?:(?!\bname:)[\s\S])*?\becosystemId:\s*ECO\.(\w+)"
)


def _section(text: str, name: str) -> str:
    start = re.search(r"\bexport const " + name + r"\b[^=]*=\s*\[", text)
    if start is None:
        raise ValueError(f"no {name} array in the source")
    end = text.find("\n];", start.end())
    return text[start.end() : end if end != -1 else len(text)]


def _unescape(value: str) -> str:
    return re.sub(r"\\(.)", r"\1", value)


def parse_constants(text: str) -> dict[str, str]:
    """{base model name: ecosystem key} from ``baseModelRecords`` and ``ecosystems``, in file order."""
    keys = {ref: _unescape(key) for ref, key in _ECOSYSTEM.findall(_section(text, "ecosystems"))}
    result: dict[str, str] = {}
    for name, ref in _RECORD.findall(_section(text, "baseModelRecords")):
        result[_unescape(name)] = keys.get(ref, ref)
    if not result:
        raise ValueError("no base model records found in the source")
    return result


def compare(civitai: dict[str, str]) -> dict:
    """What Civitai has that the table lacks, and what the table has that Civitai dropped."""
    known = {base for base_type in base_types.all_types() for base in base_type.bases}
    missing = [
        {"name": name, "ecosystem": ecosystem, "suggestedTag": base_types.tag_for_label(name)}
        for name, ecosystem in civitai.items()
        if name not in known
    ]
    gone = sorted(known - set(civitai))
    return {"missing": missing, "gone": gone}


def fetch(url: str = SOURCE_URL) -> str:
    with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed https URL
        return response.read().decode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", help="read Civitai's constants from this file, not the network")
    parser.add_argument(
        "--write-snapshot",
        action="store_true",
        help="rewrite tests/updater/data/civitai_base_models.txt with Civitai's names",
    )
    parser.add_argument("--snapshot", default=str(SNAPSHOT), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.source:
        text = Path(args.source).read_text(encoding="utf-8")
    else:
        text = fetch()
    civitai = parse_constants(text)
    report = compare(civitai)

    print(f"Civitai lists {len(civitai)} base models; the table covers "
          f"{sum(len(t.bases) for t in base_types.all_types())} in "
          f"{len(base_types.all_types())} types.")
    if report["missing"]:
        print(f"\nMissing from the table ({len(report['missing'])}):")
        for item in report["missing"]:
            print(f"  {item['name']}  (ecosystem {item['ecosystem']}, suggested tag {item['suggestedTag']})")
    if report["gone"]:
        print(f"\nIn the table but not on Civitai any more ({len(report['gone'])}):")
        for name in report["gone"]:
            print(f"  {name}")
    if not report["missing"] and not report["gone"]:
        print("The table matches Civitai.")

    if args.write_snapshot:
        Path(args.snapshot).write_text("".join(f"{name}\n" for name in civitai), encoding="utf-8")
        print(f"\nWrote {args.snapshot}")
    return 1 if report["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
