# The backend with its local models' libraries (PyTorch for the CPU). The models themselves
# are downloaded at the first start, into the volume at /models.

FROM python:3.11-slim-trixie AS packages
WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PIP_DISABLE_PIP_VERSION_CHECK=1
COPY pyproject.toml constraints.txt docker/requirements.py ./
# PyTorch from PyPI brings several GB of CUDA libraries; its own index has the CPU build, which
# pip prefers because "+cpu" sorts after the plain version.
RUN --mount=type=cache,target=/root/.cache/pip \
    python requirements.py pyproject.toml ml data > requirements.txt \
    && pip install -r requirements.txt -c constraints.txt \
        --extra-index-url https://download.pytorch.org/whl/cpu
COPY docker/check_ocr.py ./
RUN --network=none python check_ocr.py

FROM python:3.11-slim-trixie
RUN useradd --system --uid 10001 --create-home kbbot \
    && install -d -o kbbot -g kbbot /app/data /models
COPY --from=packages /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/backend/src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/models
# The app finds its data next to its own folder: /app/data.
WORKDIR /app/backend
COPY . .
USER kbbot
VOLUME ["/app/data", "/models"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s \
    CMD ["python", "docker/healthcheck.py"]
CMD ["sh", "docker/start.sh"]
