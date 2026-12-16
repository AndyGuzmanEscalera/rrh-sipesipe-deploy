"""Compare every rendered page of two PDF files using Poppler and Pillow."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops


def compare(individual, bulk):
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        for path, label in [(individual, 'individual'), (bulk, 'masivo')]:
            subprocess.run(['pdftoppm', '-r', '144', '-png', str(path), str(directory / label)],
                           check=True)
        left = sorted(directory.glob('individual-*.png'))
        right = sorted(directory.glob('masivo-*.png'))
        if not left or len(left) != len(right):
            raise ValueError(f'Paginación diferente: {len(left)} y {len(right)}')
        different = False
        for page, (first, second) in enumerate(zip(left, right), 1):
            with Image.open(first) as a, Image.open(second) as b:
                if a.size != b.size:
                    raise ValueError(f'Dimensiones diferentes en página {page}')
                difference = ImageChops.difference(a.convert('RGB'), b.convert('RGB'))
                r, g, blue = difference.split()
                mask = ImageChops.lighter(ImageChops.lighter(r, g), blue)
                pixels = a.width * a.height - mask.histogram()[0]
                print(f'Página {page}, {a.width} × {a.height}: {pixels} píxeles distintos')
                different |= bool(pixels)
        return int(different)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('individual', type=Path)
    parser.add_argument('bulk', type=Path)
    args = parser.parse_args()
    raise SystemExit(compare(args.individual, args.bulk))
