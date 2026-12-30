"""A 404 on an endpoint that must answer with a body is an error, said at once.

``claim``, ``submit`` and ``stats`` used to return None on a 404, so ``Wallet``
crashed later with a TypeError on ``outcome["status"]``, far from the cause.

Author
------
Warith HARCHAOUI, https://linkedin.com/in/warith-harchaoui
"""

from __future__ import annotations

import pytest

from wallet_helper.remote import RemoteLedger


def _always_404(method: str, path: str, body: dict | None) -> dict | None:
    return None


@pytest.mark.parametrize(
    "call",
    [
        lambda r: r.claim("k"),
        lambda r: r.submit("k", 1),
        lambda r: r.stats(),
    ],
    ids=["claim", "submit", "stats"],
)
def test_a_404_on_a_required_answer_raises_and_names_the_route(call) -> None:
    remote = RemoteLedger("http://testserver", request=_always_404)
    with pytest.raises(RuntimeError, match="404"):
        call(remote)


def test_a_404_on_a_lookup_still_reads_as_not_stored() -> None:
    remote = RemoteLedger("http://testserver", request=_always_404)
    assert remote.get_record("k") is None
