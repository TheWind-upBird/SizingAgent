# SizingAgent

SizingAgent sizes analog circuits with a language model and ngspice. It initializes device dimensions from operating targets and a gm/Id table, proposes updates from simulation feedback, and checks proposals against measured circuit responses.

## Setup

Use Python 3.10+ and the console version of ngspice. On Windows, put `ngspice_con.exe` on PATH or set `NGSPICE` to its full path. On Linux, install `ngspice`.

```sh
python -m pip install -r requirements.txt
python -m benchmark --list
python -m benchmark telescopic_ota
```

The [27-circuit benchmark](benchmark/README.md) runs locally without model credentials.

## Run

Set `OPENROUTER_API_KEY` in the environment for Gemini 2.5 Flash.

```sh
python run.py telescopic_ota --budget 50 --trace
```

For Amazon Bedrock, install `boto3` and configure the AWS credential chain. The default region is us-east-1.

```sh
python run.py telescopic_ota --provider bedrock --model us.anthropic.claude-haiku-4-5-20251001-v1:0
```

Use `all` for the entire suite. Each run has its own SPICE budget, including initialization, sensitivity measurements and verification probes. The default verifier is `resolution_confidence`. Use `--sv legacy` for the directional check or `--sv none` to disable verification.

Results in `results/` include the selected parameters, measurements, first successful simulation and model call count. Use `--out` for separate runs and `--trace` to save the trajectory.

## Compare methods

Run the genetic algorithm (GA) and Bayesian optimization (BO) locally without an API key.

```sh
python compare.py telescopic_ota --methods ga bo
```

To include SizingAgent, set `OPENROUTER_API_KEY`. The following command runs all three methods on 27 circuits with 15 runs each and up to 50 SPICE evaluations per run.

```sh
python compare.py all --runs 15
```

Each method uses the same [seed schedule](benchmark/seeds.csv). Seeds control local sampling. Model responses can vary between requests.

The runner saves one JSON file per run under `results/comparison/` and skips completed runs on restart. Use `--out` for a separate experiment. It prints Pass@1, mean SPICE evaluations and mean score per circuit, plus Pass@5 for five or more runs.

## License

[Apache 2.0](LICENSE). The bundled SKY130 model files retain their [original license](benchmark/pdk/sky130_fd_pr/LICENSE).
