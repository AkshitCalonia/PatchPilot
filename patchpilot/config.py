import os
from pathlib import Path


DATABASE = os.getenv("PATCHPILOT_DATABASE", "postgresql://patchpilot:patchpilot@127.0.0.1:55432/patchpilot")
REPOS = Path(os.getenv("PATCHPILOT_REPOS", "fixtures/repos")).resolve()
BENCHMARK = Path(os.getenv("PATCHPILOT_BENCHMARK", "fixtures")).resolve()
IMAGE = os.getenv("PATCHPILOT_SANDBOX_IMAGE")
MODEL = os.getenv("PATCHPILOT_MODEL")
MODEL_URL = os.getenv("PATCHPILOT_MODEL_URL", "https://api.openai.com/v1").rstrip("/")
MODEL_KEY = os.getenv("PATCHPILOT_MODEL_KEY")
DEMO = os.getenv("PATCHPILOT_DEMO") == "1"
FAULTS = os.getenv("PATCHPILOT_FAULTS") == "1"
WORKERS = max(1, min(8, int(os.getenv("PATCHPILOT_WORKERS", "2"))))
