"""python -m fpmk.parity_cli <module.py> <transactions> <events> <out_dir>"""
import sys
from pathlib import Path

from fpmk import parity
from fpmk.check_one import load

if __name__ == "__main__":
    path, tx_path, n, out_dir = sys.argv[1:5]
    parity.run(load(path, "final_features"), Path(tx_path), int(n), Path(out_dir))
