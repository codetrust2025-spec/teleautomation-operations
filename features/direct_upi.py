"""Offer only the explicitly approved company receiver already enabled in production."""
import base64
import hashlib
import io
from functools import lru_cache

import qrcode

from features.company_payment_verification import configured_company_upi_ids

_APPROVED = "30e75c62255aff321c1dd85523d8e83b0dc869bd9cb08b563fce2b328e876c7f"


@lru_cache(maxsize=1)
def _option(handle):
    uri = f"upi://pay?pa={handle}&pn=J%20RAVINDER&mc=0000&mode=02&purpose=00"
    buf = io.BytesIO()
    qrcode.make(uri).save(buf, format="PNG")
    return {"id": handle, "name": "J RAVINDER", "uri": uri,
            "qr": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")}


def payment_option():
    for handle in configured_company_upi_ids():
        if hashlib.sha256(handle.encode()).hexdigest() == _APPROVED:
            return _option(handle)
    return {}
