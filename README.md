# LEO Constellation Real-Time Simulation & Digital-Twin Platform

**Paper companion repository.** This repo contains the code, validation datasets,
and reproduction scripts supporting the manuscript. It is a cleaned snapshot of the
development project: only what is needed to read, run, and reproduce the paper's
results is included (upstream framework blobs, caches, and administrative documents
have been removed).

Built on [Hypatia](https://github.com/snkas/hypatia). The platform adds a
**packet-level discrete-event simulation (DES)** engine, a real-time
FastAPI/WebSocket backend, and a CesiumJS 3D front end. Link utilization, latency,
and packet loss all *emerge* from real packet forwarding rather than being prescribed.

## Capabilities

- **Packet-level simulation** — a Python DES (`packet_sim.py`); metrics emerge from
  real packets; packet-conservation invariants hold exactly.
- **Thousand-satellite scale** — multi-shell Walker-δ constellations; 1584 satellites
  run stably (~34 core ticks/s, ~48 FPS in browser).
- **Orbital fidelity** — Circular / SGP4 dual ephemeris providers (synthetic + real
  TLE); GSL/SUL/SSL RF link budget (FSPL + ITU-R rain attenuation + Doppler →
  DVB-S2 MODCOD capacity + BER).
- **DRL routing interface** — a Gymnasium-compatible environment (`rl_env.py`) with
  DQN/PPO baselines and a structural action mask.
- **Digital twin** — `--mode twin` wall-clock-driven real-time mode.

## Repository structure

```
├── hypatia-master/satviz/   Simulation core + front end
│   ├── demo_sim_core.py       DES engine entry point (5 Hz push)
│   ├── packet_sim.py          packet-level discrete-event engine
│   ├── ephemeris.py           Circular / SGP4 orbit propagation
│   ├── link_budget.py         RF link budget (FSPL + ITU-R + Doppler → DVB-S2)
│   ├── rl_env.py / rl_obs.py / rl_routing.py   Gymnasium DRL routing interface
│   ├── nodes_config.py / tle_source.py / ais.py  real-data ingestion
│   ├── js/ + static_html/     CesiumJS 3D front end
│   └── data/                  node config (nodes.yaml) + samples
├── realtime_backend/        FastAPI + WebSocket transparent-forwarding backend
├── tools/                   Reproduction & validation CLI (see below)
├── tests/                   Test suite (fixed-seed, single-command)
├── data/                    Validation datasets (see "Data" below)
├── results/                 Precomputed experiment results (JSON)
├── docs/                    Validation reports + paper figures (docs/figures/)
├── tools/reproduce_all.py   One-command reproduction driver
├── Dockerfile               Reproducible environment
├── CITATION.cff             Citation metadata
└── zenodo-metadata.json     Zenodo archive metadata
```

> **Path note:** the simulation core lives at `hypatia-master/satviz/`. All tools and
> tests import it from that relative path, so please keep the directory layout intact.

## Quick start

```bash
# 1. Install dependencies (Python >= 3.10)
pip install -r requirements.txt
pip install torch --index-url https://download.pytorch.org/whl/cpu   # for DRL only

# 2. Run the test suite (fixed seed, deterministic)
python tests/test_phase7.py --fast

# 3. Reproduce all paper figures/results
python tools/reproduce_all.py            # full
python tools/reproduce_all.py --quick    # fast smoke run
```

### Docker (one-command reproduction)

```bash
docker build -t leo-sim .
docker run --rm leo-sim python tools/reproduce_all.py --quick
```

## Reproduction map

| Paper artifact | Command | Output |
|---|---|---|
| Starlink throughput/latency validation | `python tools/starlink_validation.py` | `docs/figures/validation.pdf` |
| Capacity-model sensitivity | `python tools/validation_sensitivity.py` | `docs/figures/sensitivity.pdf` |
| Real-TLE geometry cross-check | `python tools/real_geometry.py` | `docs/geometry-validation.md` |
| Rain-attenuation reconciliation | `python tools/rain_validation.py` | `docs/figures/rain_validation.pdf` |
| DRL routing (Dijkstra/DQN/PPO) | `python tools/drl_agents.py` | `docs/figures/drl_comparison_scale{8,16}.pdf` |
| Scalability benchmark | `python tools/benchmark.py` | `docs/figures/benchmark.pdf` |

`python tools/reproduce_all.py` runs all of the above in sequence with fixed seeds.

## Data

Validation datasets are included under `data/` (see [`data/DATA_LICENSE.md`](data/DATA_LICENSE.md)
for per-file provenance and licensing; datasets are CC BY-SA 4.0, code is MIT):

- `data/starlink_measurements/` — 15,237 real Starlink iperf/ping samples + reconciliation results.
- `data/tle_archive/produkt_zehn_min_rr_*.txt` — DWD station 03987 (Osnabrück) 10-min
  precipitation (© Deutscher Wetterdienst, open data).
- `data/tle_archive/results_*.json` — geometry / rain reconciliation outputs.

**Historical TLE not redistributed.** The Space-Track historical TLE archive
(`starlink_2024-01_2024-03.tle`, 5501 satellites × 5 epochs) is *not* included due to
Space-Track redistribution terms. To regenerate it, register a free account at
<https://www.space-track.org> and run:

```bash
python tools/fetch_historical_tle.py   # prompts for credentials, writes data/tle_archive/
```

The geometry cross-check then reproduces identically with
`python tools/starlink_validation.py --geometry real`.

## Validation summary

- **Throughput/latency** vs 15,237 real measurements: physical capacity model
  absolute-median error 18.2%, within-20% = 53% (held-out ≈ 20%).
- **Orbital geometry**: Space-Track historical TLE vs synthetic Walker-δ — zero
  geometric bias; error is dominated by the capacity model, not the orbits.
- **Rain attenuation**: reconciled against DWD observations; observed rain rates
  (≤ 5.5 mm/h) are below the MODCOD downgrade threshold, so zero modeled attenuation
  is physically correct.

See `docs/` for full reports and `docs/threats-to-validity.md` for limitations.

## Citation

```bibtex
@software{li2026leosim,
  author    = {Li, Sida},
  title     = {LEO Constellation Real-Time Interactive Simulation \& Digital-Twin Platform},
  year      = {2026},
  version   = {1.0.0},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.21712536},
  note      = {ORCID: 0009-0003-6345-8588 (Li)}
}
```

The DOI above is a **Concept DOI** that always resolves to the latest version.
For reproducibility, cite the specific version DOI shown on the Zenodo record
(see `docs/zenodo-upload-guide.md`).

## License

Code: [MIT](LICENSE). Validation datasets: CC BY-SA 4.0 (see `data/DATA_LICENSE.md`).
Upstream Hypatia retains its own license; only its `satviz` component is bundled here.
