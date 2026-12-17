"""Discover the supported Windows KiCad installation without user-specific paths."""
import os
from pathlib import Path
import shutil


def kicad_cli():
    override = os.environ.get('KICAD_CLI')
    if override:
        path = Path(override).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f'KICAD_CLI does not exist: {path}')
        return str(path.resolve())
    found = shutil.which('kicad-cli')
    if found:
        return found
    roots = [Path(os.environ.get('ProgramFiles', 'C:/Program Files'))]
    if local_app_data := os.environ.get('LOCALAPPDATA'):
        roots.append(Path(local_app_data) / 'Programs')
    for root in roots:
        path = root / 'KiCad/10.0/bin/kicad-cli.exe'
        if path.is_file():
            return str(path)
    raise FileNotFoundError('Install KiCad 10.0.4/10.0.5 or set KICAD_CLI to kicad-cli.exe')


def footprint_directory(cli):
    override = os.environ.get('KICAD_FOOTPRINT_DIR')
    path = Path(override).expanduser() if override else Path(cli).resolve().parent.parent / 'share/kicad/footprints'
    if not path.is_dir():
        raise FileNotFoundError(f'KiCad footprint directory missing: {path}; set KICAD_FOOTPRINT_DIR')
    return path
