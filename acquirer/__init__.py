"""A fake acquirer you can run locally.

    python -m acquirer --port 8080

Then talk to it with the merchant keys in ``acquirer/config.py``:

    curl -s localhost:8080/v1/payments -H 'Authorization: Bearer acq_sim_key_centro' \
      -d '{"amount": "149.90", "method": "credit", "brand": "visa", "installments": 3}'
"""

from __future__ import annotations

from .api import Api, serve
from .store import Store

__all__ = ["Api", "Store", "serve"]
__version__ = "1.0.0"
