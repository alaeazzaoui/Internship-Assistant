# Internship Application Assistant
Reads a CV, ranks internship offers, prepares application packs (letter + form data). A human approves every application.

## Setup
    pip install -r requirements.txt          # flask, pypdf, python-docx

The AI features use Google Gemini. Set the key before a real run (without it, use --mock or the web demo mode):

    $env:GEMINI_API_KEY = "your_key"         # Windows PowerShell
    export GEMINI_API_KEY=your_key           # macOS / Linux
Optional: MODEL (default gemini-2.5-flash), FALLBACK_MODEL (default gemini-2.5-flash-lite, empty to disable).
On a temporary error (429/5xx) each call is retried after 2, 5 and 10 s, then sent once to the fallback model.

## Command line
CVs are not stored in the repository: first create a my_cvs folder and put your CV(s) in it (.pdf, .docx or .txt).

    mkdir my_cvs                             # then copy your CV into it, e.g. my_cvs/my_cv.pdf
    python internship_assistant.py --cv my_cvs --offers real_offers.csv --mock --auto-approve   # offline test, no API call
    python internship_assistant.py --cv my_cvs/my_cv.pdf --offers real_offers.csv --city Casablanca --top 3
    python test_validations.py               # safety-net tests
Every run (command line or web) appends its processing time to output/timings.csv, step by step (CV, search,
filter, scores, letters; human review time excluded), next to an estimate of the same work done by hand
(MANUAL_MIN in internship_assistant.py: 0.5 min to glance at an offer, 5 min to read a shortlisted one,
30 min per letter; replace these assumptions with your own measure).
--cv takes a .pdf/.docx/.txt file or a folder of CVs. Packs are written to output/ (change with --out).
Other options: --strict (drop offers sharing no keyword with the CV), --today YYYY-MM-DD (testing).

## Searching real offers on the Internet (Google Jobs)
Job sites (LinkedIn, Indeed, ReKrute, Emploi.ma...) block bots. Google Jobs gathers their offers, and the
SerpApi API gives legal access to it. Free plan: 250 searches / month, one search = 10 offers.

1. Create a free account on https://serpapi.com, copy the key from https://serpapi.com/manage-api-key
2. Save it once for your Windows account (or set it in each terminal with $env:SERPAPI_KEY = "..."):

        [Environment]::SetEnvironmentVariable("SERPAPI_KEY", "your_key", "User")    # then open a new terminal
3. Web interface: tick "Rechercher les offres sur Internet". Keywords are optional, separated by commas
   (max 3 searches); left empty, they are built from the CV ("stage <first skill>", "stage <second skill>").
   The "Ville" field sets where to search (default: all of Morocco).
4. Command line:

        python fetch_offers.py --search "stage data" --search "PFE développeur" --location Casablanca --out offers.csv
        python internship_assistant.py --cv my_cvs --offers offers.csv
Results are cached in cache/ for the day: the same search the same day costs no credit.
Google Jobs gives no deadline: these offers have an empty deadline and are kept.
Other country: set SEARCH_COUNTRY (default Morocco) and SEARCH_GL (Google country code, default ma).

## Collecting offers from given pages (optional)
    # 1. put career/listing pages you may read in urls.txt
    python fetch_offers.py --urls urls.txt --out offers.csv --append
    # 2. then run the assistant on offers.csv as usual
The scraper checks robots.txt, waits 3 s between requests, reads schema.org JobPosting data, and keeps internships only.
It does not work on login-protected sites (LinkedIn) and finds nothing on pages that publish no JobPosting data.

## Web interface
    python web_app.py                        # open http://127.0.0.1:5000
Upload a CV, check the extracted profile, read the ranked offers, generate an application pack per offer,
edit it, then approve or reject it (approved packs download as a .zip). The chat panel answers questions about
the offers, missing skills and the letters; it keeps the profile, the offers and the last 10 exchanges as context.
Without GEMINI_API_KEY the app runs in demo mode (rule-based answers, no API call).
Offers come from Google Jobs when "Rechercher les offres sur Internet" is ticked (needs SERPAPI_KEY),
otherwise from OFFERS_CSV. Note: real_offers.csv holds 500 synthetic offers (example.com links) for tests and demos.
Environment: OFFERS_CSV (offers file, default real_offers.csv), PORT (default 5000), FLASK_SECRET.
