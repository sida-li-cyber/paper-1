"""Gym environment wrapping the packet-level DES (Academic P0-1, tasks 1.2-1.4).

``SatNetRoutingEnv`` turns ``PacketEngine`` into a standard reinforcement-
learning environment for *routing control*:

* **Observation** (task 1.1, see ``rl_obs.ObservationBuilder``): fixed-length
  normalized node / link / global feature matrices plus sim time.
* **Action** (task 1.2): a ``MultiDiscrete`` vector. Each slot controls one
  ``(forwarding node, destination)`` pair; its value indexes that node's
  canonical neighbour list and selects the next hop. Because the action is
  expressed as a *neighbour index*, every value in the action space maps to a
  real adjacent link -- illegal next-hops are unrepresentable (structural
  action masking). The action dimension is ``|controlled nodes| x |destinations|``,
  which is decoupled from the raw link count and stays small for the experiment
  topologies; a defensive fallback (+ penalty) still covers any out-of-range
  value so a malformed action can never crash an episode.
* **Reward** (task 1.3): ``-(w_lat*latency + w_loss*loss + w_jit*jitter)`` read
  from the windowed snapshot summary, with each component reported separately
  in ``info`` for ablation. An episode is a fixed simulation horizon.
* **Wrapper** (task 1.4): standard ``reset`` / ``step`` / ``render`` / ``close``.
  If ``gymnasium`` is installed the class subclasses ``gym.Env`` and exposes
  real ``spaces``; otherwise it falls back to ``object`` and a built-in
  ``env_check`` provides the equivalent self-validation, so the environment is
  usable and testable without the dependency.

Routing decisions are injected through ``PacketEngine.routing_policy`` via a
``TablePolicy`` rebuilt from the action each step; uncovered ``(node, dst)``
pairs defer to the engine's Dijkstra table and are counted as fallbacks.
"""
from __future__ import annotations

import numpy as np

import packet_sim as ps
import rl_obs as ro
from rl_routing import TablePolicy

try:                                   # gymnasium is optional
    import gymnasium as gym
    from gymnasium import spaces
    _GYM_BASE = gym.Env
    _HAVE_GYM = True
except Exception:                      # pragma: no cover - depends on env
    gym = None
    spaces = None
    _GYM_BASE = object
    _HAVE_GYM = False


class StaticScenario:
    """A fixed-topology experiment instance (no handovers).

    Keeps the RL benchmark fully reproducible: the same ``seed`` always yields
    the same Poisson traffic and therefore the same episode. Dynamic
    constellation scenarios can be added later behind the same interface.
    """

    def __init__(self, nodes, edges, flows, transit=None,
                 flow_rate=None, flow_prio=None, name="static"):
        self.nodes = list(nodes)
        self.edges = [tuple(e) for e in edges]
        self.flows = dict(flows)                 # source -> sink
        self.transit = set(transit) if transit is not None else None
        self.flow_rate = dict(flow_rate) if flow_rate else None
        self.flow_prio = dict(flow_prio) if flow_prio else None
        self.name = name

    def apply(self, engine):
        """Push topology + flows into a fresh engine (called at reset)."""
        engine.sync_topology(self.nodes, self.edges, transit=self.transit)
        engine.sync_flows(self.flows, flow_rate=self.flow_rate,
                          flow_prio=self.flow_prio)


def make_ring_scenario(num_sats=8, rate_pps=200.0, seed=0,
                       isl_prop_s=0.02, gsl_prop_s=0.005, isl_cap_bps=None):
    """Canonical small benchmark: an ISL ring + two ground stations.

    ``GS-A`` sources Poisson traffic to ``GS-B`` through the satellite ring,
    which offers two disjoint directions -- a genuine routing choice. Used by
    the tests and as a quick-start example.

    ``isl_cap_bps`` optionally constrains the per-direction ISL capacity. The
    engine default (1e10 bps) never congests, so all routing policies look
    identical; setting a tight capacity (e.g. 6e6 ~= 500 pps service rate at
    1500-byte packets) is what actually pressures the routing decision and
    separates Dijkstra / Q-learning / load-aware behaviour under load.
    """
    sats = ["Sat-%d" % i for i in range(num_sats)]
    nodes = sats + ["GS-A", "GS-B"]
    if isl_cap_bps is not None:
        edges = [(sats[i], sats[(i + 1) % num_sats], "isl", isl_prop_s,
                  isl_cap_bps, 0.0) for i in range(num_sats)]
    else:
        edges = [(sats[i], sats[(i + 1) % num_sats], "isl", isl_prop_s)
                 for i in range(num_sats)]
    edges.append(("GS-A", sats[0], "gsl", gsl_prop_s))
    edges.append(("GS-B", sats[num_sats // 2], "gsl", gsl_prop_s))
    flows = {"GS-A": "GS-B"}
    return StaticScenario(nodes, edges, flows, transit=set(sats),
                          flow_rate={"GS-A": rate_pps},
                          flow_prio={"GS-A": ps.PRIO_BEST_EFFORT},
                          name="ring%d" % num_sats)


class _CountingTablePolicy(TablePolicy):
    """TablePolicy that counts deferrals (used to report fallback rate)."""

    def __init__(self, table=None):
        super().__init__(table)
        self.misses = 0

    def decide(self, node, dst, t):
        nh = self.table.get(node, {}).get(dst)
        if nh is None:
            self.misses += 1
        return nh


class SatNetRoutingEnv(_GYM_BASE):
    """Gym environment for LEO satellite routing control."""

    metadata = {"render_modes": ["human"]}

    def __init__(self, scenario, *, seed=0, dt=0.2, episode_steps=50,
                 w_latency=1.0, w_loss=2.0, w_jitter=0.5,
                 max_latency_ms=500.0, max_jitter_ms=200.0,
                 invalid_action_penalty=0.05, config=None, control_nodes=None):
        super().__init__()
        self.scenario = scenario
        self.seed_value = seed
        self.dt = float(dt)
        self.episode_steps = int(episode_steps)
        self.w_latency = float(w_latency)
        self.w_loss = float(w_loss)
        self.w_jitter = float(w_jitter)
        self.max_latency_ms = float(max_latency_ms)
        self.max_jitter_ms = float(max_jitter_ms)
        self.invalid_action_penalty = float(invalid_action_penalty)
        self.config = dict(config) if config else None
        # Optional restriction on which nodes the agent controls (action slots).
        # None (default) controls every transit node; a set limits the action
        # space to those nodes while the engine still forwards through all
        # transit nodes (decouples "what the RL controls" from "what transits").
        self._control_filter = set(control_nodes) if control_nodes else None

        self.engine = None
        self.obs_builder = None
        self.policy = _CountingTablePolicy()
        self._step_idx = 0
        self._last_info = {}

        # Action layout is topology-derived and fixed for a static scenario.
        self._build_action_layout()

    # -- action space -----------------------------------------------------

    def _build_action_layout(self):
        """Derive controlled nodes, destinations and per-node neighbour lists.

        Controlled nodes = transit-capable nodes (or every node when transit is
        unspecified) that have at least one neighbour, excluding pure sinks.
        Destinations = the set of flow sinks. Neighbours are sorted by canonical
        node order so the neighbour index is deterministic.
        """
        order = ro.canonical_node_order(self.scenario.nodes)
        pos = {n: i for i, n in enumerate(order)}
        sinks = set(self.scenario.flows.values())

        neigh = {n: set() for n in self.scenario.nodes}
        for e in self.scenario.edges:
            a, b = e[0], e[1]
            neigh[a].add(b)
            neigh[b].add(a)

        if self.scenario.transit is not None:
            candidates = [n for n in order if n in self.scenario.transit]
        else:
            candidates = list(order)
        self.controlled_nodes = [n for n in candidates
                                 if neigh[n] and n not in sinks]
        if self._control_filter is not None:
            self.controlled_nodes = [n for n in self.controlled_nodes
                                     if n in self._control_filter]
        self.destinations = sorted(sinks, key=lambda n: pos[n])

        self.node_neighbors = {
            n: sorted(neigh[n], key=lambda m: pos[m])
            for n in self.controlled_nodes
        }
        # Flat slot layout: slot -> (node, dst); action[slot] -> neighbour idx.
        self.slots = [(n, d) for n in self.controlled_nodes
                      for d in self.destinations]
        nvec = [len(self.node_neighbors[n]) for n, _d in self.slots]
        self.action_nvec = np.array(nvec, dtype=np.int64) if nvec \
            else np.zeros((0,), dtype=np.int64)

        if _HAVE_GYM:
            self.action_space = spaces.MultiDiscrete(self.action_nvec) \
                if nvec else spaces.Discrete(1)

    def decode_action(self, action):
        """Map an action vector to a ``{node: {dst: next_hop}}`` routing table.

        Returns ``(table, invalid_count)``. Out-of-range neighbour indices are
        skipped (defer to Dijkstra) and counted as invalid.
        """
        table = {}
        invalid = 0
        for slot, (node, dst) in enumerate(self.slots):
            nbrs = self.node_neighbors[node]
            idx = int(action[slot]) if slot < len(action) else 0
            if 0 <= idx < len(nbrs):
                table.setdefault(node, {})[dst] = nbrs[idx]
            else:
                invalid += 1
        return table, invalid

    # -- observation space ------------------------------------------------

    def _build_obs_space(self):
        spec = self.obs_builder.space_spec()
        if not _HAVE_GYM:
            return spec
        box = {}
        for key in ("node_features", "link_features", "global_features"):
            s = spec[key]
            box[key] = spaces.Box(low=s["low"], high=s["high"],
                                  shape=s["shape"], dtype=s["dtype"])
        box["sim_time"] = spaces.Box(low=0.0, high=np.finfo(np.float32).max,
                                     shape=(1,), dtype=np.float32)
        return spaces.Dict(box)

    # -- lifecycle --------------------------------------------------------

    def reset(self, *, seed=None, options=None):
        if seed is not None:
            self.seed_value = seed
        self.engine = ps.PacketEngine(config=self.config, seed=self.seed_value)
        self.engine.routing_policy = self.policy
        self.scenario.apply(self.engine)
        self.obs_builder = ro.ObservationBuilder(
            self.scenario.nodes, self.scenario.edges,
            queue_capacity_pkts=self.engine.cfg["queue_capacity_pkts"],
            max_latency_ms=self.max_latency_ms,
            max_jitter_ms=self.max_jitter_ms)
        if _HAVE_GYM:
            self.observation_space = self._build_obs_space()
        self._step_idx = 0
        self.policy.table = {}
        self.policy.misses = 0
        obs = self.obs_builder(self.engine, self.engine.snapshot(0.0))
        info = self._info(obs, reward=0.0, reward_components={},
                          invalid_actions=0, conserved=True)
        return obs, info

    def step(self, action):
        action = np.asarray(action).reshape(-1)
        table, invalid = self.decode_action(action)
        self.policy.table = table
        self.policy.misses = 0

        self.engine.advance(self.engine.now + self.dt)
        snap = self.engine.snapshot(self.dt)
        obs = self.obs_builder(self.engine, snap)

        reward, comps = self._reward(snap)
        if invalid:
            reward -= self.invalid_action_penalty * invalid

        self._step_idx += 1
        terminated = self._step_idx >= self.episode_steps
        truncated = False

        conserved = self._conservation_holds()
        info = self._info(obs, reward=reward, reward_components=comps,
                          invalid_actions=invalid, conserved=conserved)
        return obs, reward, terminated, truncated, info

    def render(self):
        """One-line human-readable status (no external renderer needed)."""
        eng = self.engine
        if eng is None:
            return "SatNetRoutingEnv(not reset)"
        line = ("t=%.1f step=%d/%d delivered=%d dropped=%d in_flight=%d"
                % (eng.now, self._step_idx, self.episode_steps,
                   eng.total_delivered, eng.total_dropped, eng.in_flight))
        print(line)
        return line

    def close(self):
        self.engine = None

    # -- reward -----------------------------------------------------------

    def _reward(self, snap):
        s = snap.get("summary", {})
        lat_ms = s.get("avg_e2e_latency_ms", 0.0)
        jitter_ms = 0.0
        for nm in snap.get("nodes", {}).values():
            jitter_ms = max(jitter_ms, nm.get("jitter_ms", 0.0))
        delivered = s.get("pkts_delivered", 0)
        dropped = s.get("pkts_dropped", 0)
        in_flight = s.get("pkts_in_flight", 0)
        denom = float(delivered + dropped + in_flight)
        loss = (dropped / denom) if denom > 0 else 0.0

        lat_term = lat_ms / self.max_latency_ms
        jit_term = jitter_ms / self.max_jitter_ms
        comps = {"latency": lat_term, "loss": loss, "jitter": jit_term}
        reward = -(self.w_latency * lat_term
                   + self.w_loss * loss
                   + self.w_jitter * jit_term)
        return float(reward), comps

    # -- bookkeeping ------------------------------------------------------

    def _conservation_holds(self):
        eng = self.engine
        gen = sum(eng.n_generated.values())
        return gen == eng.total_delivered + eng.total_dropped + eng.in_flight

    def _info(self, obs, *, reward, reward_components, invalid_actions,
              conserved):
        eng = self.engine
        info = {
            "sim_time": float(eng.now) if eng is not None else 0.0,
            "step": self._step_idx,
            "reward_components": reward_components,
            "invalid_actions": invalid_actions,
            "fallback_decisions": self.policy.misses,
            "conserved": conserved,
            "pkts_delivered": eng.total_delivered if eng else 0,
            "pkts_dropped": eng.total_dropped if eng else 0,
            "pkts_in_flight": eng.in_flight if eng else 0,
        }
        self._last_info = info
        return info

    # -- self-validation (gym.utils.env_checker equivalent) ---------------

    def env_check(self):
        """Lightweight structural self-check (no gymnasium required).

        Verifies the reset/step contract, observation/action shapes, determinism
        under a fixed seed, and packet conservation. Raises ``AssertionError``
        on any violation; returns ``True`` on success.
        """
        obs, info = self.reset()
        spec = self.obs_builder.space_spec()
        assert obs["node_features"].shape == spec["node_features"]["shape"]
        assert obs["link_features"].shape == spec["link_features"]["shape"]
        assert obs["global_features"].shape == spec["global_features"]["shape"]
        assert len(self.action_nvec) == len(self.slots)

        rng = np.random.default_rng(self.seed_value)
        for _ in range(3):
            action = (rng.random(len(self.action_nvec)) * self.action_nvec) \
                .astype(np.int64) if len(self.action_nvec) else np.zeros(0)
            obs, reward, terminated, truncated, info = self.step(action)
            assert isinstance(reward, float)
            assert isinstance(terminated, bool) and isinstance(truncated, bool)
            assert info["conserved"], "packet conservation violated"
            assert info["invalid_actions"] == 0, "action space leaked invalid"

        # Determinism: two fresh resets + identical action sequence match.
        o1, _ = self.reset(seed=self.seed_value)
        seq = (rng.random((4, max(1, len(self.action_nvec)))) *
               np.maximum(self.action_nvec, 1)).astype(np.int64)
        last1 = o1
        for a in seq:
            last1, *_ = self.step(a)
        o2, _ = self.reset(seed=self.seed_value)
        last2 = o2
        for a in seq:
            last2, *_ = self.step(a)
        for key in ("node_features", "link_features", "global_features"):
            assert np.array_equal(last1[key], last2[key]), \
                "episode not reproducible under fixed seed (%s)" % key
        return True
