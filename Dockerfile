FROM python:3.15-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
# Mount storage that survives restarts at /data. Run exactly one instance.
ENV HOST=0.0.0.0 DATA_DIR=/data
EXPOSE 8000
CMD ["hevy-substitutes"]
