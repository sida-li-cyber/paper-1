"""Routing policies for the RL environment (Academic P0-1, task 1.5).

A ``RoutingPolicy`` plugs into ``PacketEngine.routing_policy`` and is consulted
on every forwarding decision (see ``PacketEngine._next_hop``). Returning
``None`` defers to the engine's built-in reverse-Dijkstra route table.

Three concrete policies ship here:

* ``DijkstraPolicy``  -- shortest-propagation-delay routing. It simply defers
  to the engine's own reverse-Dijkstra table, so it is byte-identical to the
  default behaviour and serves as the reference baseline.
* ``LoadAwarePolicy`` -- congestion-aware heuristic. Runs Dijkstra towards the
  destination on the live graph with an edge cost that mixes propagation delay
  and current queue fill, so it steers around building queues. Recomputed at
  most once per ``recompute_interval`` seconds to stay cheap. This is the
  engineered baseline an RL agent must beat.
* ``TablePolicy``     -- explicit ``{node: {dst: next_hop}}`` table, written by
  the gym environment from the agent's action each step.
"""
from __future__ import annotations

import heapq


class RoutingPolicy:
    """Interface. Subclass and override :meth:`decide`."""

    def decide(self, node, dst, t):
        """Return the next-hop node id for a packet at ``node`` bound for
        ``dst`` at time ``t``, or ``None`` to defer to default routing."""
        raise NotImplementedError


class DijkstraPolicy(RoutingPolicy):
    """Shortest-propagation-delay routing (defers to the engine's table).

    The engine already maintains reverse-Dijkstra routes keyed by propagation
    delay; returning ``None`` lets that table decide. Named so experiment
    configs can select the baseline explicitly.
    """

    def decide(self, node, dst, t):
        return None


class TablePolicy(RoutingPolicy):
    """Route from an explicit ``{node: {dst: next_hop}}`` table.

    The gym environment rebuilds this table from the agent's action vector each
    step. A missing entry returns ``None`` (defer to Dijkstra), which the env
    treats as a fallback rather than an error.
    """

    def __init__(self, table=None):
        self.table = table or {}

    def decide(self, node, dst, t):
        return self.table.get(node, {}).get(dst)


_INF = float("inf")


class LoadAwarePolicy(RoutingPolicy):
    """Congestion-aware Dijkstra: edge cost = prop_s + ``beta`` * queue_fill.

    ``queue_fill`` is the directed port's queued packets divided by the queue
    capacity (0 when empty). With ``beta == 0`` this collapses to pure
    shortest-delay routing; larger ``beta`` trades path length for avoiding
    congested ports. Routes are recomputed at most once per
    ``recompute_interval`` seconds and cached per destination, so the per-packet
    cost is a dict lookup even at scale.

    Forwarding respects the engine's ``transit`` set: nodes outside it (ground
    stations, UAVs, ships) are never relaxed *through*, matching the default
    routing semantics (they may still originate / terminate traffic).
    """

    def __init__(self, engine, beta=0.05, recompute_interval=1.0):
        self.engine = engine
        self.beta = float(beta)
        self.recompute_interval = float(recompute_interval)
        self._next_hop_cache = {}      # node -> {dst: next_hop}
        self._last_recompute = -_INF

    def _edge_cost(self, u, v):
        port = self.engine.ports.get((u, v))
        fill = 0.0
        if port is not None:
            cap = self.engine.cfg["queue_capacity_pkts"]
            fill = port.queued / cap if cap else 0.0
        # adj stores (neighbour, prop_s) pairs.
        prop = 0.0
        for nb, w in self.engine.adj.get(u, ()):
            if nb == v:
                prop = w
                break
        return prop + self.beta * fill

    def _recompute(self, t):
        eng = self.engine
        # Forward adjacency over the current directed graph.
        fwd = {}
        for u in eng.adj:
            fwd[u] = [v for v, _w in eng.adj[u]]
        transit = eng.transit

        # Sinks = background-flow sinks plus active file-transfer destinations
        # (mirrors PacketEngine._refresh_routes).
        sinks = set(eng.sinks)
        for ft in eng.files.values():
            sinks.add(ft.dst)

        # Reverse adjacency for reverse-Dijkstra from each sink, weighted by the
        # live edge cost (cost is per directed edge u->v; in the reverse sweep we
        # relax predecessor u via the forward edge u->x).
        radj = {}
        for u, vs in fwd.items():
            for v in vs:
                radj.setdefault(v, []).append(u)

        next_hop = {}
        for sink in sinks:
            dist = {sink: 0.0}
            nh = {}
            heap = [(0.0, sink)]
            while heap:
                d, x = heapq.heappop(heap)
                if d > dist.get(x, _INF):
                    continue
                if transit is not None and x != sink and x not in transit:
                    continue
                for u in radj.get(x, ()):
                    nd = d + self._edge_cost(u, x)
                    if nd < dist.get(u, _INF):
                        dist[u] = nd
                        nh[u] = x
                        heapq.heappush(heap, (nd, u))
            next_hop[sink] = nh

        # Flatten to node -> {dst: next_hop} for O(1) decide().
        table = {}
        for sink, nh in next_hop.items():
            for u, hop in nh.items():
                table.setdefault(u, {})[sink] = hop
        self._next_hop_cache = table
        self._last_recompute = t

    def decide(self, node, dst, t):
        if t - self._last_recompute > self.recompute_interval:
            self._recompute(t)
        return self._next_hop_cache.get(node, {}).get(dst)
