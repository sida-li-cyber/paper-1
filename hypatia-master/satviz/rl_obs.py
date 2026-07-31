"""Observation space for the RL routing environment (Academic P0-1, task 1.1).

This module turns the packet-level DES (`packet_sim.PacketEngine`) state plus
one `snapshot()` into a *fixed-length*, *normalized* observation suitable for
reinforcement-learning agents. It is the first building block of the gym
wrapper (tasks 1.2-1.4 build the action space, reward and `gym.Env` on top of
it); it deliberately has **no** gym/gymnasium dependency so it can be unit
tested anywhere numpy is available.

Design
------
The constellation topology churns over time (ISL handovers, RF link budget
gating), so a naive "dict of whatever links exist now" would have a varying
shape. To obtain a constant-shape observation we **freeze a canonical index at
construction time** (i.e. at environment reset):

* ``node_index``  -- every node id, sorted by (type-rank, id);
* ``edge_index``  -- every undirected link as a canonical ``(lo, hi)`` pair
  (``lo < hi`` under the same ordering), sorted lexicographically.

At every step the live `snapshot()` metrics are scattered into two fixed-size
matrices keyed by those frozen indices. Links that are idle (omitted from the
snapshot by the Phase-7 optimisation) or that have since handed over simply
read as zeros; nodes with no windowed activity read as zeros. The shape never
changes within an episode, which is exactly what a `gym.spaces.Box` /
`gym.spaces.Dict` needs.

Normalization
-------------
Every feature is scaled so that nominal values fall in ``[0, 1]``:

* ratios (utilization, loss, delivery/drop share) are already in ``[0, 1]``;
* queue depth is divided by the per-link queue capacity;
* latencies / jitter are divided by configurable reference maxima;
* packet counters are divided by a reference count;
* throughput is divided by a reference aggregate rate.

Long / heavily loaded episodes can push counters above the reference, so the
count features are *nominally* bounded rather than hard-clipped; the reference
constants are exposed in `space_spec()` and can be tuned per experiment.

Determinism
-----------
Given an identical scenario (nodes, edges, flows) and the same engine seed,
`PacketEngine` reproduces its Poisson event stream exactly, so two fresh
engages driven identically yield byte-identical observations. This is asserted
by ``tests/test_rl_obs.py``.
"""
from __future__ import annotations

import numpy as np

# ---------------------------------------------------------------------------
# Feature layout (column order is part of the public contract)
# ---------------------------------------------------------------------------

#: Per-node feature columns, in order.
NODE_FEATURES = (
    "pkts_sent",        # cumulative packets generated at this node
    "pkts_recv",        # cumulative packets delivered to this node
    "pkts_fwd",         # cumulative packets forwarded (transit)
    "pkts_dropped",     # cumulative packets dropped here
    "e2e_latency_ms",   # windowed mean end-to-end latency (ms)
    "jitter_ms",        # windowed e2e latency stddev (ms)
)

#: Per-link feature columns, in order.
LINK_FEATURES = (
    "utilization",      # peak directed tx rate / capacity over the window
    "queue_depth",      # queued packets (both directions) / queue capacity
    "latency_ms",       # windowed per-hop latency (ms)
    "loss_rate",        # windowed drops / enqueue attempts
)

#: Global summary columns, in order.
GLOBAL_FEATURES = (
    "in_flight",        # packets currently in the network / reference count
    "delivered_ratio",  # delivered / (delivered + dropped + in flight)
    "drop_ratio",       # dropped / (delivered + dropped + in flight)
    "avg_e2e_ms",       # windowed global mean e2e latency (ms)
    "throughput",       # aggregate throughput (bps) / reference rate
)

NUM_NODE_FEATURES = len(NODE_FEATURES)
NUM_LINK_FEATURES = len(LINK_FEATURES)
NUM_GLOBAL_FEATURES = len(GLOBAL_FEATURES)

# Node-type ranking for the canonical ordering. Satellites come first (they
# are the forwarding mesh and dominate the count), then the fixed ground
# infrastructure, then the mobile terminals. Within a rank, ids sort
# lexicographically. Unknown prefixes fall to the end.
_TYPE_RANK = (
    ("Sat-", 0),
    ("GS-", 1),
    ("UAV-", 2),
    ("Ship-", 3),
)


def _type_rank(node_id: str) -> int:
    for prefix, rank in _TYPE_RANK:
        if node_id.startswith(prefix):
            return rank
    return len(_TYPE_RANK)


def canonical_node_order(nodes) -> list:
    """Deterministic node ordering: sort by (type-rank, id)."""
    return sorted(nodes, key=lambda n: (_type_rank(n), n))


def canonical_edge_key(a: str, b: str, node_index: dict) -> tuple:
    """Undirected edge as a canonical ``(lo, hi)`` pair under ``node_index``.

    Ordering by index (rather than by string) keeps the edge ordering
    consistent with the node ordering used everywhere else in the observation.
    """
    ia, ib = node_index[a], node_index[b]
    return (a, b) if ia <= ib else (b, a)


def canonical_edge_order(edges, node_index: dict) -> list:
    """Deterministic undirected-edge ordering from an iterable of (a, b, ...)."""
    seen = set()
    for e in edges:
        a, b = e[0], e[1]
        seen.add(canonical_edge_key(a, b, node_index))
    return sorted(seen, key=lambda kv: (node_index[kv[0]], node_index[kv[1]]))


class ObservationBuilder:
    """Maps engine state + one snapshot onto fixed-length numpy arrays.

    Construct once per episode (at reset) from the initial topology; then call
    the instance with the live engine and a fresh `snapshot()` each step.
    """

    def __init__(self, nodes, edges, *,
                 queue_capacity_pkts: int = 200,
                 max_latency_ms: float = 500.0,
                 max_jitter_ms: float = 200.0,
                 max_count: float = 1e6,
                 max_throughput_bps: float = 1e11,
                 dtype=np.float32):
        self.dtype = dtype
        # Normalization references (exposed via space_spec for tuning).
        self.queue_capacity_pkts = float(queue_capacity_pkts)
        self.max_latency_ms = float(max_latency_ms)
        self.max_jitter_ms = float(max_jitter_ms)
        self.max_count = float(max_count)
        self.max_throughput_bps = float(max_throughput_bps)

        # Frozen canonical indices.
        self.nodes = list(canonical_node_order(nodes))
        self.node_index = {n: i for i, n in enumerate(self.nodes)}
        self.edges = list(canonical_edge_order(edges, self.node_index))
        self.edge_index = {e: i for i, e in enumerate(self.edges)}

        self.num_nodes = len(self.nodes)
        self.num_edges = len(self.edges)

    # -- shape / space description ---------------------------------------

    def space_spec(self) -> dict:
        """Gym-agnostic description of the observation space.

        Returns a dict keyed by component, each with ``shape``, ``dtype`` and
        nominal ``low``/``high`` bounds. Task 1.4 converts this directly into
        ``gym.spaces.Dict`` of ``gym.spaces.Box``.
        """
        f = np.float32
        return {
            "node_features": {
                "shape": (self.num_nodes, NUM_NODE_FEATURES),
                "dtype": f, "low": 0.0, "high": 1.0,
            },
            "link_features": {
                "shape": (self.num_edges, NUM_LINK_FEATURES),
                "dtype": f, "low": 0.0, "high": 1.0,
            },
            "global_features": {
                "shape": (NUM_GLOBAL_FEATURES,),
                "dtype": f, "low": 0.0, "high": 1.0,
            },
            "sim_time": {"shape": (), "dtype": f,
                         "low": 0.0, "high": np.inf},
        }

    # -- observation ------------------------------------------------------

    def build(self, engine, snap: dict) -> dict:
        """Assemble the observation from the engine and one `snapshot()`.

        ``snap`` is the dict returned by `PacketEngine.snapshot(dt)` with keys
        ``links`` (frozenset->{tx_bps, capacity_bps, utilization, queue_depth,
        queue_capacity, propagation_ms, latency_ms, loss_rate}), ``nodes``
        (id->{pkts_sent, pkts_recv, pkts_fwd, pkts_dropped, e2e_latency_ms,
        jitter_ms}) and ``summary``.
        """
        nf = np.zeros((self.num_nodes, NUM_NODE_FEATURES), dtype=self.dtype)
        nodes_snap = snap.get("nodes", {})
        max_count = self.max_count
        max_lat = self.max_latency_ms
        max_jit = self.max_jitter_ms
        for node, i in self.node_index.items():
            m = nodes_snap.get(node)
            if not m:
                continue
            nf[i, 0] = m["pkts_sent"] / max_count
            nf[i, 1] = m["pkts_recv"] / max_count
            nf[i, 2] = m["pkts_fwd"] / max_count
            nf[i, 3] = m["pkts_dropped"] / max_count
            nf[i, 4] = m["e2e_latency_ms"] / max_lat
            nf[i, 5] = m["jitter_ms"] / max_jit

        lf = np.zeros((self.num_edges, NUM_LINK_FEATURES), dtype=self.dtype)
        links_snap = snap.get("links", {})
        qcap = self.queue_capacity_pkts
        for (a, b), j in self.edge_index.items():
            m = links_snap.get(frozenset((a, b)))
            if not m:
                continue          # idle or handed-over link -> stays zero
            lf[j, 0] = m["utilization"]
            lf[j, 1] = m["queue_depth"] / qcap
            lf[j, 2] = m["latency_ms"] / max_lat
            lf[j, 3] = m["loss_rate"]

        s = snap.get("summary", {})
        delivered = s.get("pkts_delivered", 0)
        dropped = s.get("pkts_dropped", 0)
        in_flight = s.get("pkts_in_flight", 0)
        denom = float(delivered + dropped + in_flight)
        gf = np.zeros((NUM_GLOBAL_FEATURES,), dtype=self.dtype)
        gf[0] = in_flight / max_count
        gf[1] = (delivered / denom) if denom > 0 else 0.0
        gf[2] = (dropped / denom) if denom > 0 else 0.0
        gf[3] = s.get("avg_e2e_latency_ms", 0.0) / max_lat
        gf[4] = s.get("aggregate_throughput_bps", 0.0) / self.max_throughput_bps

        return {
            "node_features": nf,
            "link_features": lf,
            "global_features": gf,
            "sim_time": np.asarray(engine.now, dtype=self.dtype),
        }

    def __call__(self, engine, snap: dict) -> dict:
        return self.build(engine, snap)

    # -- convenience lookups ---------------------------------------------

    def node_pos(self, node_id: str) -> int:
        return self.node_index[node_id]

    def edge_pos(self, a: str, b: str) -> int:
        return self.edge_index[canonical_edge_key(a, b, self.node_index)]
