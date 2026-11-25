"""Owner-VM rating-model package: deterministic, single-threaded defaults."""
import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

RANDOM_STATE = 0
N_JOBS = 1
