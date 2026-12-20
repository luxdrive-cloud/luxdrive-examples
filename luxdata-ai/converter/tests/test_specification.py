"""The specification's class table and the converter's vocabulary must be the same table."""
import re
from pathlib import Path

from luxdata.validate import schema_dir
from luxdata.vocabulary import IFC_CLASSES, REVIT_CATEGORIES


def test_the_class_table_in_the_specification_matches_the_converter():
    text = (schema_dir().parent / "README.md").read_text(encoding="utf-8")
    section = text.split("### Classes", 1)[1].split("### Relations", 1)[0]
    rows = re.findall(r"^\| `(\w+)` \| (\w+) \| `(Ifc\w+)` \|$", section, flags=re.M)
    assert {ifc: (name, domain) for name, domain, ifc in rows} == IFC_CLASSES
    revit = re.findall(r"^\| `(OST_\w+)` \| `(\w+)` \|$", section, flags=re.M)
    assert dict(revit) == REVIT_CATEGORIES
    assert set(REVIT_CATEGORIES.values()) <= {name for name, _ in IFC_CLASSES.values()}


def test_every_schema_names_this_version():
    for path in Path(schema_dir()).glob("*.schema.json"):
        assert "/v0.4/" in path.read_text(encoding="utf-8")
