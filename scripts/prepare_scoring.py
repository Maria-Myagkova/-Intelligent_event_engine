"""Assemble the compact scoring bundle and its synthetic replay data."""

import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "ml" / "compact-signals"
DATASET = ROOT / "ml" / "early-signals" / "PSB_early_signals.zip"
REPLAY_INPUTS = (
    "data/point_in_time_inputs.npz",
    "data/future_outcomes.npz",
    "data/news_stream.jsonl.gz",
)


def prepare_scoring(output):
    output = Path(output).resolve()
    if output == PACKAGE or output in PACKAGE.parents or PACKAGE in output.parents:
        raise ValueError("Choose a separate directory for the scoring bundle")
    if output.exists() and any(output.iterdir()) and not (output / "models" / "compact.joblib").is_file():
        raise ValueError("The destination is not an existing compact scoring bundle")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="psb-scoring-", dir=output.parent) as temp:
        staging = Path(temp) / "bundle"
        shutil.copytree(PACKAGE, staging, ignore=shutil.ignore_patterns("__pycache__", "manual_triggers.json*"))
        with ZipFile(DATASET) as archive:
            for name in REPLAY_INPUTS:
                with archive.open(name) as source, (staging / name).open("wb") as target:
                    shutil.copyfileobj(source, target)
        registry = output / "data" / "manual_triggers.json"
        if registry.is_file():
            shutil.copyfile(registry, staging / "data" / registry.name)

        old = Path(temp) / "previous"
        if output.exists():
            output.rename(old)
        try:
            staging.rename(output)
        except OSError:
            if old.exists():
                old.rename(output)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "compact-signals")
    prepare_scoring(parser.parse_args().out)
