"""Command-line version: processes every CSV in input/ into output/.

Run from the project folder:  python -m cli.organize

For the friendlier app, run:  streamlit run app.py  (or the Start script).
"""

import os

from statements.reader import Reader
from statements.settings import load_settings


def main():
    reader = Reader(load_settings())
    for filename in os.listdir("input"):
        if filename.lower().endswith(".csv"):
            print(f"Processing file: {filename}")
            reader.read(filename)


if __name__ == "__main__":
    main()
