from __future__ import annotations

from common.active_topics import build_active_topic_snapshots, list_active_topics
from db.enums import ActiveTopicSnapshotStatus, SourceTier, SourceType, TopicStatus
from db.models import NewsCluster, RawItem, Source


def test_build_active_topics_counts_materials_and_sources(clean_db):
    sources = []
    for i in range(3):
        source = Source(
            name=f"src-{i}",
            url=f"https://example.com/{i}",
            type=SourceType.RSS,
            tier=SourceTier.TIER_1,
            language="en",
        )
        clean_db.add(source)
        sources.append(source)
    clean_db.commit()

    # Three clusters with near-identical *unit* embeddings → one merged topic.
    # (Production encode() L2-normalizes; raw [0.2]*N dots to 0.64 < merge threshold.)
    emb = [1.0] + [0.0] * 15
    for i, source in enumerate(sources):
        cluster = NewsCluster(
            trace_id=f"t{i}",
            priority_score=5.0,
            topic_status=TopicStatus.IN_TOPIC,
            embedding=emb,
        )
        clean_db.add(cluster)
        clean_db.commit()
        clean_db.add(
            RawItem(
                source_id=source.id,
                external_id=f"ext-{i}",
                url=f"https://example.com/a/{i}",
                title=f"Shared story angle {i}",
                body="x" * 400,
                language="en",
                trace_id=f"t{i}",
                cluster_id=cluster.id,
                embedding=emb,
                is_full_text=True,
            )
        )
        clean_db.commit()

    rows = build_active_topic_snapshots(clean_db)
    clean_db.commit()
    assert len(rows) >= 1
    top = rows[0]
    assert top.material_count >= 3
    assert top.source_count >= 3
    assert top.status == ActiveTopicSnapshotStatus.ACTIVE

    built_at, window, listed = list_active_topics(clean_db)
    assert built_at is not None
    assert window == 6
    assert listed
