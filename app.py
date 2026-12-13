"""Start file for Streamlit Community Cloud. Installs the PDF browser, then runs the app."""
import runpy
import subprocess
import sys
from pathlib import Path

import streamlit as st


@st.cache_resource(show_spinner=False)
def install_browser() -> None:
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)


install_browser()
runpy.run_path(str(Path(__file__).parent / "ui" / "streamlit_app.py"), run_name="__main__")
