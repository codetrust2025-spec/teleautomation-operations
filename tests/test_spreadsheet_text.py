import csv
import io

from features.candidate_store import roster_csv_rows


def test_candidate_roster_csv_uses_literal_text_for_formula_prefixes():
    output = roster_csv_rows([{"name": " =1+1", "technology": "@Example"}])
    rows = list(csv.reader(io.StringIO(output)))
    # The first three columns keep their old places; the classification follows.
    assert rows[0][:3] == ["#", "Name", "Technology"]
    assert rows[0][3:] == ["Designation", "Technology stack", "Secondary skills", "Classification status"]
    assert rows[1][:3] == ["1", "'=1+1", "'@Example"]
