FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /app
# deploy.sh downloads Linux wheels through the approved package feed first, so the build needs no PyPI access.
COPY wheels/ /wheels/
COPY requirements.txt .
RUN pip install --no-cache-dir --no-index --find-links /wheels -r requirements.txt && rm -rf /wheels
COPY hotel_teams_relay/ hotel_teams_relay/
RUN useradd --uid 10001 --no-create-home relay
USER relay
EXPOSE 8080
CMD ["python", "-m", "hotel_teams_relay.app"]
