#!/usr/bin/env python3
"""Catch incomplete schema-8 uploads before installing dependencies or ingesting data.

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
    'scripts/generate_demo_data.py', 'scripts/make_basemap.py', 'scripts/aigfs_source.py', 'scripts/terrain_0p25.bin',
    *('docs/' + name for name in (
        '.nojekyll', 'index.html', 'style.css', 'app.js', 'basemap.js', 'basemap.json', 'frame-codec.js', 'frame-worker.js',
        'map-annotations.js', 'leaflet.js', 'leaflet.css', 'fflate.js', 'THIRD_PARTY_NOTICES.md')),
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
        'docs/index.html': ('6-Hour Precip Rate &amp; Ending Type', 'basemap.js', 'frame-codec.js', 'map-annotations.js', 'app.js', 'style.css'),
        'docs/frame-codec.js': ('const CURRENT = 8',),
        'docs/app.js': ('BM.init(map)', 'ISOBAR_MB = 4'),
        'scripts/fetch_aifs_pipeline_2.py': ('from winter_physics import', 'SCHEMA_VERSION = 8', 'def interval_products('),
        'scripts/winter_physics.py': ('def melt_efficiency(', 'liquid_share'),
        '.github/workflows/update_aifs_2.yml': ('--latest-only', 'Fetch only the newest uncached AIFS cycle'),
    }
    for name, tokens in markers.items():
        p = ROOT / name
        if p.is_file():
            content = p.read_text(encoding='utf-8')
            if any(token not in content for token in tokens):
                errors.append(f'Outdated or incompatible file: {name} (expected schema-8 source)')
    for fixture, count in [('tests/fixtures', 1), ('tests/fixtures/legacy', 2)]:
        path = ROOT / fixture / 'data/manifest.json'
        try:
            entries = json.loads(path.read_text(encoding='utf-8'))['cycles']
            if len(entries) != count:
                raise ValueError(f'expected {count} fixture cycles')
            if fixture == 'tests/fixtures' and entries[0].get('schema_version') != 8:
                raise ValueError(f"schema {entries[0].get('schema_version')} sample; upload the schema-8 test fixture "
                                 '(tests/fixtures/data/manifest.json and tests/fixtures/data/f006.bin.zip)')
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
        print('Incomplete schema-8 checkout. Upload every file from the update ZIP into the repository root, '
              'preserve directories and hidden files, then commit and push all source files together.')
        raise SystemExit(1)
    print('Source preflight passed: schema-8 viewer, pipeline, local assets and all test fixtures present.')
