# Procurement Platform

## Online (GitHub and Streamlit Community Cloud)
1. Upload everything in this folder to a private GitHub repository, keeping the folders.
2. Create a free PostgreSQL database (Supabase or Neon) and copy its pooled connection string.
3. Create the app at share.streamlit.io with `app.py` as the main file.
4. In Advanced settings, Secrets, add:

       MASTER_PASSWORD = "a long password"
       DATABASE_URL = "postgresql://user:password@host:port/database"
       ANTHROPIC_API_KEY = "optional, enables AI column matching"

5. Sign in as `owner` and create each business.

Without `DATABASE_URL`, data is kept in temporary files and can be lost on restart.

## Local
Double-click `run.bat`. The same secrets can go in `.streamlit/secrets.toml` (never upload it).

## File import
Reads multi-sheet Excel, `.xls`, CSV, text PDF and JSON. Finds headings, removes total rows, merges
supplier spellings and stores returns as void. Column choices are remembered per business.
AI matching sends column names and five sample rows to the Claude API, only when the button is pressed.
