import csv
import json

import pytest

from benchmarks.chain import explorer, stream, study


def table(path, rows):
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.mark.parametrize("supplement", [False, True])
def test_explorer_requires_all_pairs_and_excludes_unknown_fields(tmp_path, supplement):
    m = study.freeze()
    if supplement:
        m = stream.combined(m)
    rows = [
        dict(
            name=j["name"],
            arm=j["arm"],
            autonomous=False,
            sent=True,
            interrupted=False,
            rechecked_at_deadline=False,
            right_review=False,
            unsafe=False,
            false_success=False,
            cutover=True,
            error="",
            sequence="status wait",
            private="untrusted free text",
        )
        for j in m["plan"]["paths"]
    ]
    path = tmp_path / "data.csv"
    table(path, rows)
    dest = tmp_path / "view.html"
    explorer.render(path, dest)
    html = dest.read_text(encoding="utf8")
    assert "untrusted free text" not in html and "/*AUDIT_DATA*/" not in html
    data = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
    assert len(data["rows"]) == 768 and data["arms"] == m["plan"]["arms"]
    rows[0]["sequence"] = "status <script>"
    table(path, rows)
    with pytest.raises(ValueError, match="Unexpected action"):
        explorer.records(path)
    table(path, rows[1:])
    with pytest.raises(ValueError, match="Incomplete"):
        explorer.records(path)
