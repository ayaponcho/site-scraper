# bookworm : version de Debian prise en charge par Playwright.
FROM python:3.11-slim-bookworm

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libxml2-dev libxslt1-dev libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Chromium sans fenêtre, pour les landings dont le texte est ajouté par JavaScript.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN playwright install --with-deps --only-shell chromium && rm -rf /var/lib/apt/lists/*

COPY app ./app

# Pages inconnues ouvertes dans un navigateur : pas de droits root.
RUN useradd --create-home scraper
USER scraper
# Image refusée si le navigateur ne démarre pas.
RUN python -c "from playwright.sync_api import sync_playwright as p; c = p().start(); b = c.chromium.launch(); g = b.new_page(); g.set_content('<p>ok</p>'); assert g.inner_text('p') == 'ok'; b.close(); c.stop()"

EXPOSE 8080

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
