"""Convenient development entry point."""

import os

from mini_shop.database import ensure_schema
from mini_shop.main import app


if __name__ == "__main__":
    os.makedirs("instance", exist_ok=True)
    ensure_schema()
    app.run(host="127.0.0.1", port=8000, debug=False)
