"""Convenience wrapper: python scripts/verify_live.py [options] == python -m logic_studio_mcp.verify [options]."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from logic_studio_mcp.verify.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
