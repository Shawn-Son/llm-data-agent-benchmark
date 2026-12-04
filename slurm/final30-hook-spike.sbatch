#!/bin/bash
#SBATCH --job-name=final30-hook-spike
#SBATCH --account=cse584f26_class --partition=standard --cpus-per-task=6 --mem=32G --time=00:20:00
#SBATCH --output=/home/minhyeok/dab-final30/strict-status/final30-hook-spike-%j.log
# usage: sbatch slurm/final30-hook-spike.sbatch [--bypass-trust]
set -euo pipefail
module load python/3.12.1 singularity
cd /home/minhyeok/dab-final30
strict/.venv/bin/python -u experiments/codex_hook_spike.py --record strict-status/codex_hooks-$SLURM_JOB_ID.json "$@"
