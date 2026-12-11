FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts/versenycsomag.py scripts/
RUN python scripts/versenycsomag.py
COPY poc poc
EXPOSE 8501
CMD ["flask", "--app", "poc.app", "run", "--host=0.0.0.0", "--port=8501"]
