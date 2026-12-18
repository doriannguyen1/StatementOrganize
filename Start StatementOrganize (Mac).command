#!/bin/bash
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python isn't installed. Get it from https://www.python.org/downloads/ and run this again."
    read -r -p "Press Return to close."
    exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "First-time setup: installing what the app needs. This takes a minute..."
    python3 -m venv .venv && \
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
