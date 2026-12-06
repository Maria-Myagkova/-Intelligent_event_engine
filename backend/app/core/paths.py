"""Resource paths independent of the process working directory."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
APP = ROOT / 'backend' / 'app'
FIXTURES = APP / 'data' / 'fixtures'
ML_PACKAGE = ROOT / 'ml' / 'final'
