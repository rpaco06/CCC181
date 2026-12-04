# Week 6 Performance Benchmarks (`NFR-03`)

- **Issue:** #5
- **Migration:** `migrations/versions/42118e5b961d_add_queue_performance_indexes.py`
- **Database:** PostgreSQL (Docker `postgres:17`)

---

## 1. Benchmark Dataset

To evaluate query plans under realistic semester load rather than an empty development table, `tickets` was seeded with **15,028 rows** across **204** students, **4** sports gear categories (`services`), and **3** collateral types (`collateral_types`):

| Status | Row Count | Role in Workload |
| --- | ---: | --- |
| `served` | 9,001 | Historical completed loans (`called_at IS NOT NULL`) |
| `left` | 3,001 | Historical early departures |
| `no-show` | 3,000 | Historical missed calls |
| `waiting` | 24 | Active queue (`Q1`, `Q2`) |
| `called` | 2 | Active counter calls (`Q1`) |
| **Total** | **15,028** | |

---

## 2. Indexes Evaluated (`42118e5b961d`)

~~~sql
CREATE INDEX ix_tickets_active_service_order
ON tickets (service_id, created_at, id)
WHERE status IN ('waiting', 'called');

CREATE INDEX ix_tickets_waiting_order
ON tickets (created_at, id)
WHERE status = 'waiting';

CREATE INDEX ix_tickets_created_at
ON tickets (created_at);
~~~

---

## 3. Summary of Before vs. After Results

| Workload | Index Tested | Before Plan & Cost | After Plan & Cost | Shared Buffer Hits (Scan / Total) | Execution Time |
| --- | --- | --- | --- | --- | --- |
| **Q2: Student Live Position** (`ticket_id = 32230`) | `ix_tickets_waiting_order` | `Seq Scan` filtering 15,004 rows (`cost=320.92`) | `Index Scan` on 24 waiting rows (`cost=60.22`, **-81.2%**) | `123` -> `2` scan hits (**-98.4%**) | `0.912 ms` -> `0.150 ms` (**-83.6%**) |
| **Q1: Active Staff Queue** (`service_id = 1`) | `ix_tickets_active_service_order` | `Bitmap Index Scan` on `uq_tickets_one_active_per_user` + `Filter: service_id = 1` (`scan cost=72.85`, 20 rows filtered) | `Bitmap Index Scan` on `ix_tickets_active_service_order` (`scan cost=24.30`, **-66.6%**, 0 rows filtered) | `3` -> `2` scan hits (1 heap block vs. 2) | `2.810 ms` -> `3.168 ms` *(dominated by `InitPlan 1` historical `AVG`)* |
| **Daily Range Aggregation** (`created_at >= NOW() - '1 day'`) | `ix_tickets_created_at` | `Seq Scan` filtering 14,526 rows (`cost=388.55`) | `Index Scan` on 502 recent rows (`cost=40.90`, **-89.5%**) | `123` -> `24` total hits (**-80.5%**) | `2.612 ms` -> `0.168 ms` (**-93.6% / 15.5x faster**) |

---

## 4. `EXPLAIN (ANALYZE, BUFFERS)` Evidence

### A. Q2 — Student Live Position (`ix_tickets_waiting_order`)

**Before (unindexed baseline inside `BEGIN ... ROLLBACK`):**
~~~text
Nested Loop Left Join  (cost=311.89..320.92 rows=1 width=34) (actual time=0.868..0.883 rows=1 loops=1)
  Buffers: shared hit=126
  ->  Index Scan using tickets_pkey on tickets t  (cost=0.29..8.30 rows=1 width=10) (actual time=0.006..0.007 rows=1 loops=1)
        Index Cond: (id = 32230)
        Buffers: shared hit=3
  ->  Subquery Scan on w  (cost=311.61..312.60 rows=1 width=20) (actual time=0.860..0.873 rows=1 loops=1)
        Filter: (w.id = 32230)
        Rows Removed by Filter: 23
        Buffers: shared hit=123
        ->  WindowAgg  (cost=311.61..312.30 rows=24 width=32) (actual time=0.859..0.871 rows=24 loops=1)
              Buffers: shared hit=123
              ->  WindowAgg  (cost=311.42..311.94 rows=24 width=24) (actual time=0.853..0.861 rows=24 loops=1)
                    Buffers: shared hit=123
                    ->  Sort  (cost=311.40..311.46 rows=24 width=16) (actual time=0.850..0.851 rows=24 loops=1)
                          Sort Key: tickets.service_id, tickets.created_at, tickets.id
                          Sort Method: quicksort  Memory: 25kB
                          Buffers: shared hit=123
                          ->  Seq Scan on tickets  (cost=0.00..310.85 rows=24 width=16) (actual time=0.839..0.842 rows=24 loops=1)
                                Filter: ((status)::text = 'waiting'::text)
                                Rows Removed by Filter: 15004
                                Buffers: shared hit=123
Planning Time: 0.186 ms
Execution Time: 0.912 ms
~~~

**After (`ix_tickets_waiting_order` active):**
~~~text
Nested Loop Left Join  (cost=51.19..60.22 rows=1 width=34) (actual time=0.076..0.087 rows=1 loops=1)
  Buffers: shared hit=11
  ->  Index Scan using tickets_pkey on tickets t  (cost=0.29..8.30 rows=1 width=10) (actual time=0.022..0.022 rows=1 loops=1)
        Index Cond: (id = 32230)
        Buffers: shared hit=3
  ->  Subquery Scan on w  (cost=50.91..51.90 rows=1 width=20) (actual time=0.052..0.062 rows=1 loops=1)
        Filter: (w.id = 32230)
        Rows Removed by Filter: 23
        Buffers: shared hit=8
        ->  WindowAgg  (cost=50.91..51.60 rows=24 width=32) (actual time=0.052..0.061 rows=24 loops=1)
              Buffers: shared hit=8
              ->  WindowAgg  (cost=50.72..51.24 rows=24 width=24) (actual time=0.044..0.050 rows=24 loops=1)
                    Buffers: shared hit=8
                    ->  Sort  (cost=50.70..50.76 rows=24 width=16) (actual time=0.040..0.041 rows=24 loops=1)
                          Sort Key: tickets.service_id, tickets.created_at, tickets.id
                          Sort Method: quicksort  Memory: 25kB
                          Buffers: shared hit=8
                          ->  Index Scan using ix_tickets_waiting_order on tickets  (cost=0.14..50.15 rows=24 width=16) (actual time=0.007..0.010 rows=24 loops=1)
                                Buffers: shared hit=2
Planning Time: 0.519 ms
Execution Time: 0.150 ms
~~~

---

### B. Q1 — Active Staff Queue View (`ix_tickets_active_service_order`)

**Before (`ix_tickets_active_service_order` dropped inside `BEGIN ... ROLLBACK`):**
~~~text
->  Bitmap Heap Scan on tickets t  (cost=8.27..72.85 rows=6 width=39) (actual time=0.014..0.016 rows=6 loops=1)
      Recheck Cond: ((status)::text = ANY ('{waiting,called}'::text[]))
      Filter: (service_id = 1)
      Rows Removed by Filter: 20
      Heap Blocks: exact=2
      Buffers: shared hit=3
      ->  Bitmap Index Scan on uq_tickets_one_active_per_user  (cost=0.00..8.27 rows=26 width=0) (actual time=0.008..0.008 rows=26 loops=1)
            Buffers: shared hit=1
~~~

**After (`ix_tickets_active_service_order` active):**
~~~text
->  Bitmap Heap Scan on tickets t  (cost=4.18..24.30 rows=6 width=39) (actual time=0.016..0.017 rows=6 loops=1)
      Recheck Cond: ((service_id = 1) AND ((status)::text = ANY ('{waiting,called}'::text[])))
      Heap Blocks: exact=1
      Buffers: shared hit=2
      ->  Bitmap Index Scan on ix_tickets_active_service_order  (cost=0.00..4.18 rows=6 width=0) (actual time=0.006..0.006 rows=6 loops=1)
            Index Cond: (service_id = 1)
            Buffers: shared hit=1
~~~

**Observation:** Adding `service_id` as the leading column of the partial index `ix_tickets_active_service_order` eliminated post-index filtering (`Rows Removed by Filter: 20` -> `0`) and halved heap block reads (`2` -> `1`). Meanwhile, `EXPLAIN ANALYZE` revealed that **>90% of Q1's total runtime (`2.900 ms` of `3.168 ms`)** comes from `InitPlan 1` (`SELECT AVG(...) FROM tickets WHERE called_at IS NOT NULL`), which performs a `Seq Scan` over all 9,003 historical called rows (`123` buffer hits). If historical volume grows past 100k rows, caching that average or adding a partial covering index on `(created_at, called_at) WHERE called_at IS NOT NULL` will keep Q1 sub-millisecond.

---

### C. Daily Time-Window Aggregation (`ix_tickets_created_at`)

**Before (`ix_tickets_created_at` dropped inside `BEGIN ... ROLLBACK`):**
~~~text
HashAggregate  (cost=388.50..388.55 rows=4 width=12) (actual time=2.593..2.594 rows=4 loops=1)
  Group Key: service_id
  Batches: 1  Memory Usage: 24kB
  Buffers: shared hit=123
  ->  Seq Scan on tickets  (cost=0.00..385.99 rows=503 width=4) (actual time=0.007..2.538 rows=502 loops=1)
        Filter: (created_at >= (now() - '1 day'::interval))
        Rows Removed by Filter: 14526
        Buffers: shared hit=123
Planning Time: 0.098 ms
Execution Time: 2.612 ms
~~~

**After (`ix_tickets_created_at` active):**
~~~text
HashAggregate  (cost=40.86..40.90 rows=4 width=12) (actual time=0.119..0.120 rows=4 loops=1)
  Group Key: service_id
  Batches: 1  Memory Usage: 24kB
  Buffers: shared hit=24
  ->  Index Scan using ix_tickets_created_at on tickets  (cost=0.29..38.34 rows=503 width=4) (actual time=0.016..0.068 rows=502 loops=1)
        Index Cond: (created_at >= (now() - '1 day'::interval))
        Buffers: shared hit=24
Planning Time: 0.364 ms
Execution Time: 0.168 ms
~~~
