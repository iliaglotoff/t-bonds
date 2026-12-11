FROM api
USER root
ARG APP_UID=1000
ARG APP_GID=1000
RUN python -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch>=2.6,<3' \
    && python -m pip install transformers==4.57.6 catboost==1.2.10 sentencepiece sacremoses beautifulsoup4
COPY radar /app/radar
USER ${APP_UID}:${APP_GID}
HEALTHCHECK --interval=5m --timeout=5s --start-period=5m \
  CMD python -c "import os,time; assert time.time()-os.stat('/app/radar-state/latest.json').st_mtime < 21600"
CMD ["python", "-m", "radar.run"]
