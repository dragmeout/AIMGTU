"""Restore the byte-identical lab4 prototype data from the lab3 copy."""

import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / 'lab3/data'


def blob_hash(content):
    header = f'blob {len(content)}\0'.encode('ascii')
    return hashlib.sha1(header + content).hexdigest()


def main():
    files = json.loads((HERE / 'historical_data.json').read_text(encoding='utf-8'))
    for relative, expected in files.items():
        source = SHARED / relative
        target = HERE / 'data' / relative
        data = source.read_bytes()
        if blob_hash(data) != expected:
            raise SystemExit(f'Shared snapshot differs from the original: {relative}')
        if target.exists():
            if target.read_bytes() != data:
                raise SystemExit(f'Local copy differs and was kept: {relative}')
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    print(f'Historical lab4 bundle is ready: {len(files)} verified files.')


if __name__ == '__main__':
    main()
