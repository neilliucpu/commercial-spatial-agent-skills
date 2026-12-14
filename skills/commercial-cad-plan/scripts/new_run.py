"""Reserve a fresh project run directory without touching any previous revision."""
from pathlib import Path
import sys

if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('new-run <new_output_dir>')
    folder = Path(sys.argv[1]).absolute()
    try:
        folder.mkdir(exist_ok=False)
    except FileExistsError:
        raise SystemExit('Target directory or file already exists; specify a new revision directory. CAD was not launched.')
    print(folder.resolve())
