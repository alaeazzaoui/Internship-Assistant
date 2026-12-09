# Internship Application Assistant
Reads a CV, ranks internship offers, prepares application packs (letter + form data). A human approves every application.

    pip install pypdf python-docx            # only for PDF/DOCX CVs
    python internship_assistant.py --cv sample_cv.txt --offers offers.csv --mock --auto-approve   # offline test
    export ANTHROPIC_API_KEY=...             # real run
    python internship_assistant.py --cv my_cv.pdf --offers offers.csv --city Casablanca --top 3
    python test_validations.py               # safety-net tests

Note: sample_cv.txt and offers.csv contain fictional data.

## Collecting offers automatically (optional)
    # 1. put career/listing pages you may read in urls.txt
    python fetch_offers.py --urls urls.txt --out offers.csv --append
    # 2. then run the assistant on offers.csv as usual
The scraper checks robots.txt, waits 3 s between requests, reads schema.org JobPosting data, and keeps internships only.
It does not work on login-protected sites (LinkedIn) and finds nothing on pages that publish no JobPosting data.
