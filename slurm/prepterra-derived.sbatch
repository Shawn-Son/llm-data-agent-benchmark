#!/bin/bash
#SBATCH --job-name=prepterra-derived
#SBATCH --account=cse584f26_class
#SBATCH --partition=standard
#SBATCH --cpus-per-task=4
#SBATCH --mem=48G
#SBATCH --time=08:00:00
#SBATCH --array=0-11
#SBATCH --output=/home/minhyeok/dab-final30/slurm/prepterra-derived-%A_%a.log
# DER (final30 Task 8): one array task per dataset of docs/final30_questions.json (the pilot datasets cve and krama are
# among them). $15 in all, split evenly: $1.25 per dataset, so one dataset cannot starve the others.
set -euo pipefail
module load python/3.12.1 singularity
cd /home/minhyeok/dab-final30
DATASETS=(DEPS_DEV_V1 GITHUB_REPOS PATENTS civic_unstructured crmarenapro cve imdb krama music_brainz_20k stockmarket usaspending yelp)
DS=${DATASETS[$SLURM_ARRAY_TASK_ID]}
strict/.venv/bin/python -u -m dabcheck.derived --out /scratch/cse584f26_class_root/cse584f26_class/minhyeok/dab-derived \
  --provider toolkit --model gpt-5.6-terra --budget 1.25 --dataset "$DS"
