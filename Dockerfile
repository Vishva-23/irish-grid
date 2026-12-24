FROM eclipse-temurin:17-jre AS java
FROM apache/airflow:2.11.0-python3.11
COPY --from=java /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk
USER root
RUN mkdir -p /opt/grid/warehouse && chown -R airflow:root /opt/grid
USER airflow
WORKDIR /opt/grid
RUN python -m venv /opt/grid/runtime && runtime/bin/pip install --no-cache-dir \
    pyspark==3.5.5 dbt-postgres==1.9.0 dbt-core==1.9.4 psycopg2-binary==2.9.10 python-dateutil==2.9.0.post0
COPY --chown=airflow:root . /opt/grid/
RUN chmod +x /opt/grid/run.sh
