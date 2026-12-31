"""A fake acquirer you can run locally.

    python -m acquirer --port 8080

Then talk to it with the merchant keys in ``acquirer/config.py``:

    curl -s localhost:8080/v1/payments -H 'Authorization: Bearer acq_sim_key_centro' \\
      -d '{"amount": "149.90", "method": "credit", "brand": "visa", "installments": 3}'
"""

from __future__ import annotations

from . import api as api_module
from .store import Store

__all__ = ["Api", "Store", "serve"]


class Api(api_module.Api):
    """The router, exported under the package name."""


def serve(store: Store | None = None, port: int = 0):
    return api_module.serve(api_module.Api(store or Store()), port=port)


__version__ = "1.0.0"
