#!/usr/bin/env python3
"""Several GitHub reads at once, for a report that would not finish its job's
time limit one read after another (the proof list and the merge evidence
audit, 2026-12-01 to 2026-12-28)."""
from concurrent.futures import ThreadPoolExecutor


def read_all(reads, workers):
    """The results of `reads` (callables), in order, `workers` threads at a
    time. The first failed read, in order, is raised and the ones not yet
    started are dropped, so a list is whole or it is a failure. For reads
    only: a change of directory or environment is seen by every thread.

    Keep `workers` small: GitHub refuses past 100 requests at once or 900
    reads a minute."""
    pool = ThreadPoolExecutor(workers)
    try:
        return [f.result() for f in [pool.submit(read) for read in reads]]
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
