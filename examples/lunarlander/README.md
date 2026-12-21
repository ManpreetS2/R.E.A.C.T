# LunarLander example

Two small scripts that fly the Gymnasium LunarLander game with simple,
hand-written controllers and print how they score. Everything runs on your own
computer.

No model or provider is called, no API key is needed, and nothing here talks to
the internet while it runs.

## What the scripts do

- `run_baselines.py` flies two controllers on the first development seeds
  (default 8 flights each): the reference heuristic and a random policy. It
  prints a score summary, writes `baseline_results.json` and
  `controller_schema.json`, and by default records one reference video.
  Use `--episodes N` to change the flight count, `--output DIR` to change where
  files go, and `--no-video` to skip the video.
- `run_development_validation.py` scores the same two baselines on the next 30
  development seeds (seeds 8 to 37). It also records three demonstration videos
  (a random crash, a weak controller and a thrust-biased controller) and writes
  `development_validation.json`. The weak and thrust-biased controllers are
  written by hand. They are not language-model revisions. It never uses the
  held-out seeds. It accepts `--output DIR` and `--no-video`.

Output goes to `examples/lunarlander/output/` unless you pass `--output`.

## How to run

Install the example's own requirements, which are separate from the main
project's. Use the project virtualenv:

    pip install -r examples/lunarlander/requirements.txt

Then, from the repository root:

    PYTHONPATH=src python examples/lunarlander/run_baselines.py --episodes 8
    PYTHONPATH=src python examples/lunarlander/run_development_validation.py

For a quick check, try `--episodes 2 --no-video` on the first script.

## What the scores mean

Scores are the reward that Gymnasium itself returns for each flight. They are
only useful for comparing controllers inside this LunarLander example. They are
not results from the main R.E.A.C.T. study and say nothing about it.
A landing is only counted when the craft settles inside the viewport without
hull contact.

## Note

This README was written without running the scripts, because Gymnasium was not
installed in the environment where it was written. The options above come from
reading the scripts.
