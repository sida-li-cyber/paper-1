"""One-command reproducibility driver (Academic P0, task 4.3).

Regenerates every main figure / result table of the academic tool paper from a
clean checkout, with fixed seeds, by invoking each experiment tool in turn as a
subprocess. Designed so a reviewer can run a single command and obtain all
paper artifacts:

    python tools/reproduce_all.py            # full reproduction
    python tools/reproduce_all.py --quick    # fast smoke (reduced episodes/scales)
    python tools/reproduce_all.py --only benchmark,qlearning

Steps (in order):
  validation  -- Starlink measurement validation (docs/figures/validation.pdf)
  benchmark   -- scalability + correctness (docs/figures/benchmark.pdf)
  qlearning   -- DRL pre-experiment (docs/figures/qlearning_preexperiment.pdf)
  drl         -- Stage-4 DRL maturation, Dijkstra/DQN/PPO with CI
                 (docs/figures/drl_comparison_scale{8,16}.pdf)
  sweep       -- algorithm sweep curves (docs/figures/sweep_*.pdf)

Each step is isolated: a failure is reported but does not abort the rest, so a
partial reproduction still yields the figures that did succeed. All randomness
is seeded inside the individual tools; this driver only orchestrates.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PY = sys.executable

STEPS = ["validation", "benchmark", "qlearning", "drl", "sweep"]


def run(cmd, label):
    """Run a subprocess, streaming output; return (ok, elapsed_s)."""
    print("\n" + "=" * 70)
    print("[%s] %s" % (label, " ".join(cmd)))
    print("=" * 70, flush=True)
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=ROOT)
    elapsed = time.perf_counter() - t0
    ok = proc.returncode == 0
    print("[%s] %s in %.1fs" % (label, "OK" if ok else "FAILED", elapsed),
          flush=True)
    return ok, elapsed


def step_validation(quick):
    json_path = os.path.join("results", "validation", "validation.json")
    os.makedirs(os.path.join(ROOT, "results", "validation"), exist_ok=True)
    cmd = [PY, "tools/starlink_validation.py", "--json", json_path]
    if quick:
        cmd += ["--max-samples", "200"]
    ok1, _ = run(cmd, "validation:simulate")
    ok2, _ = run([PY, "tools/plot_validation.py"], "validation:plot")
    return ok1 and ok2


def step_benchmark(quick):
    cmd = [PY, "tools/benchmark.py"]
    if quick:
        cmd += ["--skip-large", "--ticks", "100"]
    ok, _ = run(cmd, "benchmark")
    return ok


def step_qlearning(quick):
    cmd = [PY, "tools/qlearning_preexperiment.py"]
    if quick:
        cmd += ["--quick"]
    ok, _ = run(cmd, "qlearning")
    return ok


def step_drl(quick):
    """Stage-4 DRL maturation (Dijkstra/DQN/PPO, structural action reduction).

    Requires torch; drl_agents.py exits with an install hint if it is missing,
    which is reported as an isolated failure by the driver.
    """
    if quick:
        json_path = os.path.join("results", "drl", "quick.json")
        run_cmd = [PY, "tools/drl_agents.py", "--algo", "all", "--scale", "8",
                   "--rate", "600", "--seeds", "1", "--train-steps", "1000",
                   "--ppo-iterations", "10", "--eval-episodes", "2",
                   "--json", json_path]
        ok1, _ = run(run_cmd, "drl:run")
        ok2, _ = run([PY, "tools/drl_plot.py", "--json", json_path,
                      "--scale", "8",
                      "--out", os.path.join("docs", "figures",
                                            "drl_comparison_quick.png")],
                     "drl:plot")
        return ok1 and ok2

    json_path = os.path.join("results", "drl", "stage4.json")
    run_cmd = [PY, "tools/drl_agents.py", "--sweep", "--algo", "all",
               "--seeds", "5", "--train-steps", "10000",
               "--ppo-iterations", "80", "--eval-episodes", "5",
               "--json", json_path]
    ok1, _ = run(run_cmd, "drl:run")
    ok2 = True
    for scale in (8, 16):
        ok, _ = run([PY, "tools/drl_plot.py", "--json", json_path,
                     "--scale", str(scale),
                     "--out", os.path.join(
                         "docs", "figures",
                         "drl_comparison_scale%d.pdf" % scale)],
                    "drl:plot:scale%d" % scale)
        ok2 = ok2 and ok
    return ok1 and ok2


def step_sweep(quick):
    cfg = os.path.join("tools", "sweep_mini.yaml" if quick else "sweep_example.yaml")
    out_dir = os.path.join("results", "sweep")
    ok1, _ = run([PY, "tools/experiment_sweep.py", cfg,
                  "--output-dir", out_dir], "sweep:run")
    ok2, _ = run([PY, "tools/plot_results.py", out_dir], "sweep:plot")
    return ok1 and ok2


STEP_FNS = {
    "validation": step_validation,
    "benchmark": step_benchmark,
    "qlearning": step_qlearning,
    "drl": step_drl,
    "sweep": step_sweep,
}


def main():
    parser = argparse.ArgumentParser(
        description="Reproduce all academic paper figures/results")
    parser.add_argument("--quick", action="store_true",
                        help="Reduced-scale smoke reproduction")
    parser.add_argument("--only", default=None,
                        help="Comma-separated subset of: %s" % ",".join(STEPS))
    args = parser.parse_args()

    steps = STEPS
    if args.only:
        steps = [s.strip() for s in args.only.split(",") if s.strip()]
        for s in steps:
            if s not in STEP_FNS:
                print("Unknown step: %s (choose from %s)" % (s, STEPS))
                sys.exit(2)

    print("Reproducing: %s  (quick=%s)" % (steps, args.quick))
    print("Project root: %s" % ROOT)
    t_all = time.perf_counter()
    outcomes = {}
    for s in steps:
        try:
            outcomes[s] = STEP_FNS[s](args.quick)
        except Exception as exc:  # isolate failures
            print("[%s] EXCEPTION: %s" % (s, exc))
            outcomes[s] = False

    total = time.perf_counter() - t_all
    print("\n" + "=" * 70)
    print("REPRODUCTION SUMMARY  (%.1fs total)" % total)
    print("=" * 70)
    for s in steps:
        print("  %-12s %s" % (s, "OK" if outcomes.get(s) else "FAILED"))
    print("\nFigures: docs/figures/")
    sys.exit(0 if all(outcomes.values()) else 1)


if __name__ == "__main__":
    main()
