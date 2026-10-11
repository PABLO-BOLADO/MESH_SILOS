"""The arithmetic must be seed-independent, not merely rounded on output.

CPython randomises ``str.__hash__`` per process, so a ``set`` of strings
iterates in a different order in every run. ``DistributionWorker`` and
``TemporalWorker`` accumulated their Jensen-Shannon divergence over such a
set, and float addition is not associative -- so the same terms summed in
a different sequence differed in the last bit. That is enough to make
``artefacts.sha256`` differ between two runs of identical input.

``silos_mesh/core.py`` rounds floats at serialisation as a second line of
defence. These tests cover the FIRST line: ``sorted(vocab)``, which makes
the summation order defined and the result bit-identical.

Every assertion runs in a subprocess with ``PYTHONHASHSEED`` set,
because a seed is fixed for the lifetime of an interpreter — testing
hash-order independence inside one process would prove nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

SEEDS = ["0", "1", "2", "3", "5", "7", "11", "101", "997", "12345", "65535", "random"]

SNIPPET = """
import json, os
from collections import Counter

from silos_mesh.matching.workers.distribution_worker import _jensen_shannon as dist_jsd
from silos_mesh.matching.workers.temporal_worker import _jensen_shannon as temp_jsd

left, right = Counter(), Counter()
for i, ch in enumerate("abcdefghijklmnopqrstuvwxyz"):
    left[ch] = (i * 7) % 11 + 1
    right[ch] = (i * 13) % 9 + 2

print(json.dumps({{
    "dist": dist_jsd(left, right),
    "temp": temp_jsd(left, right),
}}))
"""

#: The pre-fix summation order, kept so the test can prove it diverged.
UNSORTED_SNIPPET = """
import json, math
from collections import Counter

def _jsd(p, q):
    vocab = set(p) | set(q)
    sp, sq = sum(p.values()), sum(q.values())
    if sp == 0 or sq == 0:
        return 1.0
    out = 0.0
    for v in vocab:
        pa, pb = p.get(v, 0) / sp, q.get(v, 0) / sq
        if pa and pb:
            m = 0.5 * (pa + pb)
            out += 0.5 * (pa * math.log2(pa / m) + pb * math.log2(pb / m))
    return out

left, right = Counter(), Counter()
for i, ch in enumerate("abcdefghijklmnopqrstuvwxyz"):
    left[ch] = (i * 7) % 11 + 1
    right[ch] = (i * 13) % 9 + 2
print(json.dumps({"value": _jsd(left, right)}))
"""


def _run(snippet: str, seed: str, *, templated: bool) -> dict:
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = seed
    env["PYTHONPATH"] = str(REPO)
    source = snippet.format() if templated else snippet
    proc = subprocess.run(
        [sys.executable, "-c", source],
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
    )
    if proc.returncode != 0:
        raise AssertionError(f"seed {seed} failed: {proc.stderr[-400:]}")
    return json.loads(proc.stdout)


class TestJensenShannonIsHashSeedIndependent(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.results = [_run(SNIPPET, s, templated=True) for s in SEEDS]

    def test_distribution_jsd_is_identical_across_hash_seeds(self):
        values = {r["dist"] for r in self.results}
        self.assertEqual(
            len(values), 1, msg=f"the value moved with the hash seed: {sorted(values)}"
        )

    def test_temporal_jsd_is_identical_across_hash_seeds(self):
        values = {r["temp"] for r in self.results}
        self.assertEqual(
            len(values), 1, msg=f"the value moved with the hash seed: {sorted(values)}"
        )

    def test_the_unsorted_version_really_did_diverge(self):
        """Without this, the two tests above could pass for the wrong reason.

        If the pre-fix summation order happened to agree across these
        seeds, they would be guarding nothing. Measured, it produced two
        distinct values in the last bit.
        """
        values = {_run(UNSORTED_SNIPPET, s, templated=False)["value"] for s in SEEDS}
        self.assertGreater(
            len(values),
            1,
            msg=(
                "the unsorted reference now agrees across seeds, so these tests no "
                "longer demonstrate anything: CPython's string hashing may have "
                "changed, and the regression they guard could return unnoticed"
            ),
        )


if __name__ == "__main__":
    unittest.main()