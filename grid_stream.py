"""Run with spark-submit. Demo and continuous ingestion use the same Kafka consumer."""
import argparse
import json
import tempfile
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import grid_events as events
import lakehouse

BROKER = "broker:9092"
STATE = Path("/state")
TOPIC = "grid.snapshots.v1"


def prepare_topics(topic):
    from kafka.admin import KafkaAdminClient, NewTopic
    from kafka.errors import TopicAlreadyExistsError
    with closing(KafkaAdminClient(bootstrap_servers=BROKER)) as client:
        for name in (topic, topic + ".rejects"):
            try:
                client.create_topics([NewTopic(name, num_partitions=1, replication_factor=1)])
            except TopicAlreadyExistsError:
                pass


def send(client, topic, key, payload):
    client.send(topic, key=key, value=payload).get(timeout=45)


def publish_captures(client):
    sent = {}
    while True:
        for day, digest, payload in events.capture_events(Path("/captures/Warehouse"), sent):
            send(client, TOPIC, day.encode(), payload)
            sent[day] = digest
            print(f"Published {day} {digest[:12]}", flush=True)
        time.sleep(30)


def consume(spark, producer, topic, directory, demo):
    table = directory / "intervals"
    audit = directory / "audit.db"

    def process(batch, batch_id):
        # At most 16 daily revisions per trigger, ordered by offset within their partition.
        records = sorted(batch.collect(), key=lambda row: (row.partition, row.offset))
        with closing(events.ledger(audit)) as db:
            for row in records:
                identity = f"{topic}:{row.partition}:{row.offset}"
                events.handle(db, identity, bytes(row.key or b""), bytes(row.value or b""),
                              lambda snapshot: lakehouse.load(table, [snapshot]),
                              lambda key, body: send(producer, topic + ".rejects", key.encode(), body))
            print(json.dumps({"batch": batch_id, "input": len(records),
                              "outcomes": events.totals(db)}), flush=True)

    source = (spark.readStream.format("kafka").option("kafka.bootstrap.servers", BROKER)
              .option("subscribe", topic).option("startingOffsets", "earliest")
              .option("failOnDataLoss", "true").option("maxOffsetsPerTrigger", 16)
              .load().select("key", "value", "partition", "offset"))
    writer = (source.writeStream.option("checkpointLocation", str(directory / "checkpoint"))
              .foreachBatch(process))
    if demo:
        query = writer.trigger(availableNow=True).start()
        if not query.awaitTermination(180):
            query.stop()
            raise TimeoutError("Kafka replay exceeded three minutes")
    else:
        writer.trigger(processingTime="15 seconds").start().awaitTermination()


def verify(spark, producer):
    from kafka.admin import KafkaAdminClient
    topic = "grid.demo." + uuid4().hex
    prepare_topics(topic)
    try:
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for key, body in events.replay():
                send(producer, topic, key, body)
            consume(spark, producer, topic, folder, True)
            first, rows = lakehouse.read_version(folder / "intervals")
            # Restart on the same checkpoint and send one new offset for an existing day.
            send(producer, topic, *next(events.replay()))
            consume(spark, producer, topic, folder, True)
            version, final = lakehouse.read_version(folder / "intervals")
            expected = [r for s in lakehouse.snapshots() for r in lakehouse.validated_rows(s)]
            with closing(events.ledger(folder / "audit.db")) as db:
                counts = events.totals(db)
            rejects = (spark.read.format("kafka").option("kafka.bootstrap.servers", BROKER)
                       .option("subscribe", topic + ".rejects").load().select("key", "value").collect())
            if (first != version or rows != expected or final != expected
                    or counts != {"applied": 3, "duplicate": 2, "stale": 1, "invalid": 1}
                    or len(rejects) != 1 or bytes(rejects[0].key) != (topic + ":0:5").encode()
                    or json.loads(bytes(rejects[0].value))["outcome"] != "invalid"):
                raise RuntimeError(f"Replay failed: {counts}, rejects={len(rejects)}, version={version}")
            result = {"status": "VERIFIED", "outcomes": counts, "delta_version": version,
                      "restart_verified": True, "dead_letters": len(rejects), **lakehouse.summary(rows)}
    finally:
        with closing(KafkaAdminClient(bootstrap_servers=BROKER)) as client:
            client.delete_topics([topic, topic + ".rejects"])
    print("GRID_RESULT " + json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["demo", "publish", "consume", "status"])
    mode = parser.parse_args().mode
    if mode == "status":
        if not (STATE / "audit.db").exists():
            raise SystemExit("Waiting for the first batch")
        with closing(events.ledger(STATE / "audit.db")) as db:
            report = {"outcomes": events.totals(db),
                      "cutoffs": dict(db.execute("SELECT day,cutoff FROM applied ORDER BY day"))}
        if (STATE / "intervals").exists():
            version, rows = lakehouse.read_version(STATE / "intervals")
            report.update(delta_version=version, **lakehouse.summary(rows))
        print(json.dumps(report, indent=2))
        return
    from kafka import KafkaProducer
    with closing(KafkaProducer(bootstrap_servers=BROKER, acks="all", retries=5,
                               max_in_flight_requests_per_connection=1)) as producer:
        if mode != "demo":
            prepare_topics(TOPIC)
        if mode == "publish":
            publish_captures(producer)
            return
        from pyspark.sql import SparkSession
        spark = SparkSession.builder.appName("IrishGrid").getOrCreate()
        spark.sparkContext.setLogLevel("WARN")
        try:
            if mode == "demo":
                verify(spark, producer)
            else:
                consume(spark, producer, TOPIC, STATE, False)
        finally:
            spark.stop()


if __name__ == "__main__":
    main()
