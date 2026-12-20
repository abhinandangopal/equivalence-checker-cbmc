@echo off
REM Start the equivalence checker in the browser.
cd /d "%~dp0"
python -m streamlit run app.py
