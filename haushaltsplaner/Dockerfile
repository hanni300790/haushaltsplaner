FROM python:3.13-alpine
RUN apk add --no-cache tzdata && pip install --no-cache-dir "PyJWT[crypto]==2.15.0"
WORKDIR /app
COPY server.py index.html CHANGELOG.md icon.png ./
CMD ["python", "-u", "server.py"]
