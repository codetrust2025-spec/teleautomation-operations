"""An invitation or offer alone is never evidence of a booking."""
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from core.recruitment_mail_export import records_to_json_payload, records_to_xlsx


def test_booking_results_preserve_empty_and_explicit_status():
    rows = [{"candidate_status": "Interview Confirmed"},
            {"candidate_status": "Offer Received", "booking_status": None},
            {"candidate_status": "Interview Confirmed", "booking_status": "Auto Booked"},
            {"candidate_status": "Automatic Booking Blocked", "booking_status": "Blocked"}]
    payload = records_to_json_payload(rows, {})["records"]
    with ZipFile(BytesIO(records_to_xlsx(rows))) as workbook:
        xml = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
    sheet = [{cell.get("r").rstrip("0123456789"): "".join(cell.itertext())
              for cell in row} for row in xml.findall(".//{*}row")]
    header, *data = sheet
    for title, field in (("Detected Status", "detected_status"), ("Booking Result", "booking_result")):
        col = next(k for k, v in header.items() if v == title)
        assert [r.get(col, "") for r in data] == [r[field] for r in payload]
