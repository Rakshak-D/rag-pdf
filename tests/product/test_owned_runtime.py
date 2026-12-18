import subprocess
from unittest.mock import Mock

import pytest

from backend.product.runtime import Runtime, RuntimeErrorState


def test_external_is_never_adopted():
    runtime = Runtime("http://127.0.0.1:11434", False)
    runtime.enabled = True
    assert runtime.status(True) == "external"
    with pytest.raises(RuntimeErrorState):
        runtime.stop()
    runtime.close()


def test_shutdown_waits_for_last_lease():
    runtime = Runtime("", False)
    child = Mock(spec=subprocess.Popen)
    child.poll.return_value = None
    runtime.child = child
    with runtime.using():
        with runtime.using():
            with pytest.raises(RuntimeErrorState):
                runtime.stop()
            runtime.close()
        child.terminate.assert_not_called()
    child.terminate.assert_called_once()
    runtime.close()
    child.terminate.assert_called_once()


def test_nonstandard_address_and_pairing_disabled():
    assert not Runtime("http://127.0.0.1:11434", True).enabled
    assert not Runtime("http://127.0.0.1:11435", False).enabled
