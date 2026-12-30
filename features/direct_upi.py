"""Offer only the explicitly approved company receiver already enabled in production."""
import base64
import hashlib
import io
import os
from urllib.parse import quote
from functools import lru_cache

import qrcode

from features.company_payment_verification import configured_company_upi_ids

_NAME_DIGEST = "95da14d68b7a88481cd8302567bd266858007ded95836eb66e422138feb59882"
_APPROVED = "30e75c62255aff321c1dd85523d8e83b0dc869bd9cb08b563fce2b328e876c7f"


@lru_cache(maxsize=1)
def _option(handle, name):
    uri = f"upi://pay?pa={handle}&pn={quote(name, safe='')}&mc=0000&mode=02&purpose=00"
    buf = io.BytesIO()
    qrcode.make(uri).save(buf, format="PNG")
    return {"id": handle, "name": name, "uri": uri,
            "qr": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")}


def payment_option():
    names = (" ".join(part.upper().split()) for part in os.getenv("COMPANY_PAYMENT_RECEIVER_NAMES", "").split(","))
    name = next((n for n in names if hashlib.sha256(n.encode()).hexdigest() == _NAME_DIGEST), None)
    if not name:
        return {}
    for handle in configured_company_upi_ids():
        if hashlib.sha256(handle.encode()).hexdigest() == _APPROVED:
            return _option(handle, name)
    return {}
