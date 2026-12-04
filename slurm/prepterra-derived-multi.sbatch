#!/bin/bash
#SBATCH --job-name=prepterra-derived-multi
#SBATCH --account=cse584f26_class
#SBATCH --partition=standard
#SBATCH --cpus-per-task=16
#SBATCH --mem=160G
#SBATCH --time=08:00:00
#SBATCH --output=/home/minhyeok/dab-final30/slurm/prepterra-derived-multi-%j.log
# DER (final30 Task 8): the datasets given as arguments, built concurrently in one allocation (the account's job limit
# keeps only two array tasks of prepterra-derived.sbatch running at a time). $1.25 per dataset as in the array (env BUDGET overrides, e.g. for a rerun whose earlier calls are cached).
set -uo pipefail
module load python/3.12.1 singularity
cd /home/minhyeok/dab-final30
for DS in "$@"; do
  strict/.venv/bin/python -u -m dabcheck.derived --out /scratch/cse584f26_class_root/cse584f26_class/minhyeok/dab-derived \
    --provider toolkit --model gpt-5.6-terra --budget "${BUDGET:-1.25}" --dataset "$DS" > "slurm/prepterra-derived-$SLURM_JOB_ID-$DS.log" 2>&1 &
done
wait
echo ALL DONE
