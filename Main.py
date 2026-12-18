"""Command-line version: processes every CSV in input/ into output/.

For the friendlier app, run:  streamlit run app.py  (or the Start script).
"""

import os

from utils.Reader import Reader
from utils.settings import load_settings


def main():
    reader = Reader(load_settings())
    for filename in os.listdir("input"):
        if filename.lower().endswith(".csv"):
            print(f"Processing file: {filename}")
            reader.read(filename)


if __name__ == "__main__":
    main()
