#!/usr/bin/env python3
"""Catch incomplete v7 uploads before installing dependencies or ingesting data.

Checks source and test assets only; operational docs/data is not required.
Run from any directory, using the path to this script.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    '.github/workflows/ci.yml', '.github/workflows/update_aifs_2.yml',
    '.gitignore', 'requirements.txt', 'README.md',
    'scripts/verify_source.py', 'scripts/winter_physics.py',
    'scripts/fetch_aifs_pipeline_2.py', 'scripts/validate_data.py',
    'scripts/generate_demo_data.py',
    'docs/.nojekyll', 'docs/index.html', 'docs/js/frame-codec.js',
    'docs/js/frame-worker.js', 'docs/js/map-annotations.js', 'docs/vendor/leaflet.css',
    'docs/vendor/leaflet.js', 'docs/vendor/fflate.js', 'docs/vendor/topojson-client.js',
    *('docs/vendor/images/' + name for name in (
        'marker-icon.png', 'marker-icon-2x.png', 'marker-shadow.png',
        'layers.png', 'layers-2x.png')),
    *('docs/boundaries/' + name + '.json' for name in (
        'statesUs', 'admin1', 'borders', 'coast', 'counties', 'lakes', 'land')),
    'tests/test_physics.py', 'tests/test_latest_cycle.py', 'tests/viewer.test.cjs', 'tests/browser_smoke.py',
)


def check_source():
    errors = []
    for name in REQUIRED:
        p = ROOT / name
        if not p.is_file():
            errors.append(f'Missing file: {name}')
        elif name != 'docs/.nojekyll' and p.stat().st_size == 0:
            errors.append(f'Empty file: {name}')
    # A legacy file with the right filename is not a complete upgrade.
    markers = {
        'docs/index.html': ('6-Hour Precip Rate & Ending Type', 'js/frame-codec.js', 'js/map-annotations.js', 'map-info-dock', 'vendor/leaflet.js'),
        'scripts/fetch_aifs_pipeline_2.py': ('from winter_physics import', 'SCHEMA_VERSION = 7', 'def update_latest('),
        '.github/workflows/update_aifs_2.yml': ('--latest-only', 'Fetch only the newest uncached AIFS cycle'),
    }
    for name, tokens in markers.items():
        p = ROOT / name
        if p.is_file():
            content = p.read_text(encoding='utf-8')
            if any(token not in content for token in tokens):
                errors.append(f'Outdated or incompatible file: {name} (expected v7.3 source)')
    for fixture, count in [('tests/fixtures', 1), ('tests/fixtures/legacy', 2)]:
        path = ROOT / fixture / 'data/manifest.json'
        try:
            entries = json.loads(path.read_text(encoding='utf-8'))['cycles']
            if len(entries) != count:
                raise ValueError(f'expected {count} fixture cycles')
            for entry in entries:
                for step in entry['steps']:
                    file = ROOT / fixture / entry['files'][str(step)]
                    if not file.is_file() or not file.stat().st_size:
                        errors.append(f'Missing or empty fixture frame: {file.relative_to(ROOT)}')
        except (OSError, KeyError, ValueError, TypeError) as exc:
            errors.append(f'Invalid or missing fixture manifest: {path.relative_to(ROOT)} ({exc})')
    return errors


if __name__ == '__main__':
    errors = check_source()
    if errors:
        for error in errors:
            print(f'::error::{error}')
        print('Incomplete v7.3 checkout. Extract the complete v7.3 source ZIP into the repository root, '
              'preserve directories and hidden files, then commit and push all source files together.')
        raise SystemExit(1)
    print('Source preflight passed: v7 viewer, pipeline, local assets and all test fixtures present.')
