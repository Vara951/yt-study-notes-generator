# Study Notes Generator

Paste a YouTube lecture link (English or Hindi) and get study notes as a PDF, in English.

## Keys

| Name | Needed |
|---|---|
| `GEMINI_API_KEY` | yes |
| `TRANSCRIPT_API_KEY` or `YOUTUBE_TRANSCRIPT_IO_TOKEN` | one of the two |
| `GROQ_API_KEY` | optional backup |

## Deploy (Streamlit Community Cloud)

Main file: `app.py`. Python: 3.12. Add the keys under Advanced settings, Secrets.

## Run locally

Copy `.env.example` to `.env`, add your keys, then:

    pip install -r requirements.txt
    streamlit run app.py
