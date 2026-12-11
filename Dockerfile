FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts/versenycsomag.py scripts/
RUN python scripts/versenycsomag.py
COPY poc poc
EXPOSE 8501
# Egy folyamat, több szál: a feldolgozott vázlatok a folyamat ideiglenes mappájában vannak.
CMD ["gunicorn", "--bind", "0.0.0.0:8501", "--workers", "1", "--threads", "8", "--timeout", "900", "poc.app:app"]
