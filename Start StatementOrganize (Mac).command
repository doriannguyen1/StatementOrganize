#!/bin/bash
cd "$(dirname "$0")" || exit 1

# Use the newest installed Python; newer versions start faster.
PY=""
for candidate in python3.15 python3.14 python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PY="$candidate"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "Python isn't installed. Get the latest version from https://www.python.org/downloads/ and run this again."
    read -r -p "Press Return to close."
    exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "First-time setup: installing what the app needs. This takes a minute..."
    "$PY" -m venv .venv && \
    .venv/bin/python -m pip install --quiet --upgrade pip && \
    .venv/bin/python -m pip install --quiet -r requirements.txt || {
        echo "Setup failed. Delete the .venv folder and try again."
        read -r -p "Press Return to close."
        exit 1
    }
fi

# Skip Streamlit's one-time "enter your email" question
if [ ! -f "$HOME/.streamlit/credentials.toml" ]; then
    mkdir -p "$HOME/.streamlit"
    printf '[general]\nemail = ""\n' > "$HOME/.streamlit/credentials.toml"
fi

echo "Starting StatementOrganize. It will open in your browser."
echo "Keep this window open while you use the app. Close it when you're done."
.venv/bin/python -m streamlit run app.py
