"""Execute the notebook in an independent Jupyter kernel."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

import nbformat
from nbclient import NotebookClient

def execute(notebook, output):
    notebook = notebook.resolve()
    nb = nbformat.read(notebook, as_version=4)
    with tempfile.TemporaryDirectory(prefix="psb-notebook-kernel-") as directory:
        sandbox = Path(directory)
        spec = sandbox / "kernels" / "psb-python"
        spec.mkdir(parents=True)
        (spec / "kernel.json").write_text(json.dumps({
            "argv": [sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
            "display_name": "Python · PSB Radar",
            "language": "python",
        }),encoding="utf-8")
        env = os.environ.copy()
        env["JUPYTER_PATH"] = os.pathsep.join([str(sandbox)] + (
            [env["JUPYTER_PATH"]] if env.get("JUPYTER_PATH") else []
        ))
        env["JUPYTER_RUNTIME_DIR"] = str(sandbox / "runtime")
        env["IPYTHONDIR"] = str(sandbox / "ipython")
        env.setdefault("PYDEVD_DISABLE_FILE_VALIDATION", "1")
        env.setdefault("MPLCONFIGDIR", str(sandbox / "matplotlib"))
        fontconf = Path("/etc/fonts/fonts.conf")
        if fontconf.is_file() and "FONTCONFIG_FILE" not in env:
            cache = sandbox / "fontcache"
            cache.mkdir()
            config = sandbox / "fonts.conf"
            config.write_text(
                f'<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">'
                f'<fontconfig><include>{fontconf}</include><cachedir>{cache}</cachedir></fontconfig>',
                encoding="utf-8",
            )
            env["FONTCONFIG_FILE"] = str(config)
        for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            env[var] = "2"
        former = os.environ.get("JUPYTER_PATH")
        os.environ["JUPYTER_PATH"] = env["JUPYTER_PATH"]
        try:
            NotebookClient(nb, timeout=420, kernel_name="psb-python",
                           resources={"metadata":{"path":str(notebook.parent)}}).execute(env=env)
        finally:
            if former is not None:
                os.environ["JUPYTER_PATH"] = former
            else:
                os.environ.pop("JUPYTER_PATH", None)
    nbformat.validate(nb)
    nbformat.write(nb, output)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notebook", type=Path, default=Path(__file__).with_name("psb_radar_ml.ipynb"))
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("psb_radar_ml.executed.ipynb"))
    args = parser.parse_args()
    execute(args.notebook, args.output)
    print(f"Готово — {args.output}")
