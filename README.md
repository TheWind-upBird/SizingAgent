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
