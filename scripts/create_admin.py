"""Create the first user from ADMIN_EMAIL and ADMIN_PASSWORD. Used by docker-compose; run.py does it itself."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import create_admin  # noqa: E402

create_admin()
