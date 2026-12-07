import csv
import io

from features.candidate_store import roster_csv_rows


def test_candidate_roster_csv_uses_literal_text_for_formula_prefixes():
    output = roster_csv_rows([{"name": " =1+1", "technology": "@Example"}])
    rows = list(csv.reader(io.StringIO(output)))
    assert rows == [["#", "Name", "Technology"], ["1", "'=1+1", "'@Example"]]
