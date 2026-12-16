FROM mcr.microsoft.com/devcontainers/python:3.13-bookworm
WORKDIR /app
# Wheels are resolved beforehand through the approved package feed, so the image build stays offline.
COPY wheels/ /wheels/
COPY teams-bot/requirements.txt constraints.txt ./
RUN pip install --no-cache-dir --no-index --find-links /wheels -r requirements.txt -c constraints.txt && rm -rf /wheels
COPY teams-bot/ .
EXPOSE 8000
USER vscode
CMD ["python3", "app.py"]
